"""The Program Check PDF: score, rated findings, observations, actions, source values, hashes and references."""
from pathlib import Path

from matplotlib.backends.backend_pdf import PdfPages

from armchair import APP_NAME
from armchair.adapters.files import atomic_file
from armchair.adapters.pdf.document import INK, MUTED, Chip, ReportDocument
from armchair.adapters.pdf.follow_up import deployment_follow_up
from armchair.domain.program_checks import CATEGORIES, OBSERVED, REFERENCES, WITHIN
from armchair.domain.program_findings import (SCORE_RULE, SEVERITY_RULE, assumptions_in, group_findings, line_ranges,
                                              program_report, script_location)

NOTE = ('Independent source review. Not a UR certification or safety validation. '
        'Validate runtime behavior and physical setup on the robot.')
STATUS = {OBSERVED: 'Source value', WITHIN: 'Within guideline'}
MOTIONS = ('movej', 'movel', 'movep', 'movec', 'optimovej', 'optimovel', 'speedj', 'speedl', 'servoj')


def export_program_pdf(review, destination, job):
    report = program_report(review)
    groups = group_findings(review.findings)
    estimates = _Estimates(groups)
    metadata = {'Title': f'Program Check — {review.name}', 'Author': APP_NAME}
    with atomic_file(destination, check=job.check) as stream, PdfPages(stream, metadata=metadata) as pdf:
        page = ReportDocument(pdf, review.name, 'PROGRAM CHECK REPORT', NOTE)
        _summary(page, review, report)
        if report.findings:
            _findings(page, report)
            job.check()
        if report.observations:
            _observations(page, report)
        _actions(page, report)
        job.check()
        _source_values(page, report, estimates)
        deployment_follow_up(page)
        job.check()
        _notes(page, review, groups, estimates)
        page.close(job.check)
    return destination


class _Estimates:
    """Numbers the saved initial values behind estimated results, so each is printed once: D1, D2, ..."""

    def __init__(self, groups):
        self.labels = {note: f'D{number}' for number, note in
                       enumerate(dict.fromkeys(note for group in groups for note in group.assumptions), 1)}
        self.lines = {note: set() for note in self.labels}
        for finding in (finding for group in groups for finding in group.findings if finding.line):
            for note in assumptions_in(finding):
                self.lines[note].add(finding.line)

    def basis(self, group):
        """What a result rests on: initial values, when it is an estimate, and the UR references."""
        references = ('Reference ' if len(group.references) == 1 else 'References ') + _citations(group.references)
        if not group.estimated:
            return references
        labels = ', '.join(self.labels[note] for note in group.assumptions)
        return f'Source estimate using {labels} · {references}'


def _citations(references):
    return ', '.join(f'[{number}]' for number in references)


# Sections --------------------------------------------------------------------------------
def _summary(page, review, report):
    metadata, counts = review.program.metadata, dict(report.counts())
    installation = review.program.installation_source or 'Unavailable — installation settings omitted'
    page.new_page('Program Check Report')
    page.paragraph(metadata.get('name', review.name) + ' · source review against UR guidance', size=10.5, color=MUTED)
    page.y += 10
    page.rows('Program at a glance', [
        ('Saved software', metadata.get('lastSavedIn', 'Unavailable')),
        ('Guidance', review.profile),
        ('Installation', installation.replace('\\', '/').rsplit('/', 1)[-1]),
        ('Source coverage', f'{review.script_lines:,} script lines; ' + ', '.join(
            f'{count} {name}' for name, count in review.counts.items() if name in MOTIONS))], label_width=118)
    status = next((severity for severity in ('Critical', 'High') if counts[severity]),
                  'Medium' if report.findings else 'Good')
    lines = {line for finding in report.findings for line in finding.lines}
    page.banner(status, f'Program health score: {report.score} / 100',
                f'{len(report.findings)} finding(s) in {len(lines)} source line(s); {len(report.observations)} '
                f'topic(s) need verification on the robot.'
                if report.findings else 'No source value departs from UR guidance or the entered specification. '
                'This does not establish compliance: verify the observations listed later.')
    page.tiles([(str(report.score), 'program health score'),
                (str(counts['Critical'] + counts['High']), 'critical or high findings'),
                (str(counts['Medium']), 'medium findings'), (str(len(report.observations)), 'topics to verify')])
    if report.findings:
        page.heading('Top risks', 11)
        page.table(('ID', 'Severity', 'Category', 'Location'),
                   [(finding.id, Chip(finding.severity), finding.category, finding.location)
                    for finding in report.findings[:3]],
                   (.1, .18, .4, .32), size=8)
    page.paragraph('Findings by severity: ' + ' · '.join(f'{name} {count}' for name, count in counts.items()), size=8.5,
                   color=MUTED)
    page.y += 4
    page.paragraph('This review does not replace a risk assessment (ISO 10218 / ISO/TS 15066). Values that depend on '
                   'variables use their saved initial value; the value at run time is not proven. UR acceleration '
                   'recommendations are starting points, not safety limits.',
                   size=8.5, color=MUTED)


def _findings(page, report):
    page.start_section('Findings')
    page.table(('ID', 'Severity', 'Category', 'Location', 'Issue', 'Recommended fix'),
               [(finding.id, Chip(finding.severity), finding.category, finding.location, finding.issue, finding.fix)
                for finding in report.findings], (.07, .12, .17, .12, .26, .26), size=7.5)
    page.start_section('Finding details')
    for category in dict.fromkeys(finding.category for finding in report.findings):
        findings = [finding for finding in report.findings if finding.category == category]
        references = sorted({number for finding in findings for number in finding.references})
        page.ensure(140)
        page.heading(f'{category} · {", ".join(finding.id for finding in findings)}', 11.5)
        page.table(('', ''), [(('Why it matters', MUTED, 'bold'), findings[0].why),
                              (('Basis', MUTED, 'bold'),
                               '; '.join(dict.fromkeys(finding.basis for finding in findings)) +
                               f'. References {_citations(references)}.')], (.18, .82), size=8.5, header=False)
        page.y -= 6
        page.table(('ID', 'Source evidence'), [(finding.id, finding.evidence or finding.location)
                                               for finding in findings],
                   (.08, .92), size=7.5)


def _observations(page, report):
    page.start_section('Observations / needs verification')
    page.paragraph('The source alone cannot decide these. They are not findings; check them on the robot or enter the '
                   'missing specification.', size=9, color=MUTED)
    page.y += 6
    rows = []
    for observation in report.observations:
        shown, more = observation.items[:2], len(observation.items) - 2
        rows.append((observation.category, '\n'.join(shown + [f'{more} more items of this kind.'] * (more > 0)),
                     observation.location))
    page.table(('Topic', 'What needs verifying', 'Where'), rows, (.2, .58, .22), size=7.5, bold_first=True)


def _actions(page, report):
    page.start_section('Prioritised action list')
    actions = report.actions() + [f'Verify on the robot: {observation.category.lower()} (see Observations).'
                                  for observation in report.observations]
    for number, action in enumerate(actions or ['No source corrections are needed; keep this report as the baseline '
                                                'for the next change.'], 1):
        page.bullet(action, f'{number}.', size=9, indent=22)


def _source_values(page, report, estimates):
    page.new_page('Checks and source values')
    page.paragraph('The values the review read from the program, grouped by topic. Findings and observations above are '
                   'not repeated here.')
    page.y += 6
    page.bullet('Source value: what is saved in the program or installation, not proof that it is physically correct.',
                size=9)
    page.bullet('Within guideline: the saved value is inside the selected guidance; this is not a safety approval.',
                size=9)
    page.y += 10
    for category in CATEGORIES:
        groups = sorted((group for group in report.values if group.category == category),
                        key=lambda group: group.status != OBSERVED)
        page.rows(category, [(STATUS[group.status], [(group.detail, INK, 'normal'),
                                                     (f'{script_location(group.lines)} · {estimates.basis(group)}',
                                                      MUTED, 'normal')])
                             for group in groups], label_width=120)


def _notes(page, review, groups, estimates):
    page.new_page('Source notes')
    page.heading('How findings are rated')
    for rule in (SEVERITY_RULE, SCORE_RULE):
        page.paragraph(rule, size=9)
        page.y += 4
    page.paragraph('Each finding is marked “UR documented recommendation” when a UR reference supports the check, '
                   'otherwise “Engineering best practice / inference”.', size=9)
    page.heading('How to interpret the review')
    for note in ('This is a static review of the saved program; no URScript is executed.',
                 'Counts include definitions and branches, not how often a statement runs.',
                 'Source values do not establish measured speeds or accelerations.',
                 'Blends depend on controller planning; a geometric warning does not prove a skipped waypoint.',
                 'Validate the physical payload, centre of gravity, inertia and TCP on the robot, including each '
                 'workpiece or tool change.'):
        page.bullet(note)
    if estimates.labels:
        _initial_values(page, estimates)
    page.heading('Reviewed source files')
    if review.program.installation_note:
        page.paragraph(review.program.installation_note, size=9)
        page.y += 8
    for identity, digest in review.program.hashes.items():
        # File or archive name only: the operator's local folder is not published.
        path, separator, member = identity.partition(' :: ')
        page.paragraph(Path(path).name + separator + member, size=9)
        page.paragraph('SHA-256: ' + digest, size=8, color=MUTED)
        page.y += 8
    page.heading('UR references')
    for number in sorted({number for group in groups for number in group.references}):
        title, url = REFERENCES[number - 1]
        page.ensure(50)
        page.paragraph(f'[{number}] {title}', size=9, weight='bold')
        page.paragraph(url, size=8, color=MUTED)
        page.y += 8


def _initial_values(page, estimates):
    page.y += 6
    page.paragraph('Results labelled “Source estimate using D…” were calculated from the saved initial values listed '
                   'here. They are conditional estimates, not proof that those values were set or unchanged when a '
                   'move ran.')
    page.y += 10
    rows = []
    for note, label in estimates.labels.items():
        lines = estimates.lines[note]
        parts = [(note, INK, 'normal')]
        if lines:
            parts.append((f'Used at script line{"" if len(lines) == 1 else "s"} {line_ranges(lines)}', MUTED, 'normal'))
        rows.append((label, parts))
    page.rows('Saved initial values used for estimates', rows, label_width=42)
