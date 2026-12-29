"""The client Robot Status PDF. Technical incident evidence is an appendix that must be asked for."""
from datetime import datetime

from matplotlib.backends.backend_pdf import PdfPages
import numpy as np

from armchair import APP_NAME
from armchair.adapters.files import atomic_file
from armchair.adapters.pdf.document import INK, LEFT, MUTED, PAGE_HEIGHT, PAGE_WIDTH, RIGHT, Chip, ReportDocument
from armchair.adapters.pdf.follow_up import deployment_follow_up
from armchair.adapters.pdf.status_evidence import evidence_appendix, paragraphs
from armchair.domain.arm_health import UNINTERPRETED
from armchair.domain.event_classes import METHOD
from armchair.domain.incidents import unique
from armchair.domain.program_areas import NOT_IDENTIFIED
from armchair.domain.program_findings import line_ranges

NOTE = ('Local evidence-based review; hypotheses require verification. Controller detections do not alone prove '
        'physical contact or component failure. Not a safety validation.')
CLASS_COLORS = ('#2a78d6', '#eb6834', '#1baf7a', '#eda100')  # the four most frequent classes keep their own colour
OTHER_COLOR = '#8a9aa0'
MAX_GAPS = 6


class ClientDocument(ReportDocument):
    """Hides the operator's folder in every text: a client document must not show local paths."""

    def __init__(self, pdf, label, folder):
        # Errors on Windows quote a path with doubled backslashes.
        self._folders = [folder.replace('\\', '\\\\'), folder] if folder else []
        super().__init__(pdf, label, subtitle='ROBOT STATUS REPORT', note=NOTE)

    def lines(self, text, width, size=9.5, weight='normal'):
        text = str(text)
        for folder in self._folders:
            text = text.replace(folder, 'Evidence folder')
        return super().lines(text, width, size, weight)


def export_status_pdf(status, destination, job, *, metadata=None, include_evidence=False):
    """``metadata`` may name the client, robot_label and prepared_by."""
    metadata = {key: value.strip() for key, value in (metadata or {}).items()}
    properties = {'Title': 'Robot Status Report', 'Author': metadata.get('prepared_by') or APP_NAME,
                  'Subject': 'Arm health: joint condition, findings and program areas to review'}
    with atomic_file(destination, check=job.check) as stream, PdfPages(stream, metadata=properties) as pdf:
        document = ClientDocument(pdf, metadata.get('robot_label') or metadata.get('client') or '', status.source)
        _summary(document, status, metadata)
        for section in (_joint_health, _findings, _finding_details, _timeline, _recommendations, _coverage):
            job.check()
            section(document, status)
        deployment_follow_up(document)
        if include_evidence:
            evidence_appendix(document, status.diagnostic_report, job)
        document.close(job.check)
    return destination


def _summary(document, status, metadata):
    health, report, details = status.health, status.diagnostic_report, dict(status.robot_details)
    document.new_page('Robot Status Report')
    robot = [details[key] for key in ('Robot model', 'Robot serial') if details.get(key)
             and not details[key].startswith('Not ')]
    document.paragraph(' · '.join(['Arm health review', *robot, *([health.period] if health.start else [])]), size=10.5,
                       color=MUTED)
    document.y += 10
    context = [(label, metadata[key]) for label, key in (('Client', 'client'), ('Robot / asset', 'robot_label'),
                                                         ('Prepared by', 'prepared_by'))
               if metadata.get(key)]
    context += [(label, value) for label, value in status.robot_details if label != 'Incident dates']
    if health.start:
        context.append(('Period analysed', health.period))
    context.append(('Evidence', f'{report.log_source_count} controller log set(s), {report.recording_count} flight '
                                f'recording(s)'
                                + (f', {health.bursts} logged events' if health.bursts else '')))
    document.rows('Review details', context)
    document.banner(status.overall_status, 'Overall arm health: ' + status.overall_status,
                    ' '.join(unique(status.assessment)[:2]))
    if health.findings:
        serious = sum(count for name, count in health.counts() if name in ('Critical', 'High'))
        document.tiles([(f'{health.bursts:,}', 'logged events analysed'),
                        (f'{len(health.concerns)} of 6', 'joints needing attention'),
                        (str(serious), 'critical or high findings'),
                        (f'{health.matched_recordings} of {report.recording_count}', 'recordings matched to events')])
        document.heading('Top risks', 11)
        document.table(('ID', 'Severity', 'Finding', 'Events', 'Trend'),
                       [(f.id, Chip(f.severity), f.title, str(f.count), f.trend) for f in health.findings[:3]],
                       (.09, .16, .5, .11, .14))
        document.paragraph('Findings by severity: ' + ' · '.join(f'{name} {count}' for name, count in health.counts()),
                           size=8.5, color=MUTED)
    document.y += 6
    document.paragraph('This assessment describes the available records. It is not an inspection of the robot’s '
                       'present mechanical '
                       'condition, a prediction of remaining joint life or a safety approval.', size=8.5, color=MUTED)


# Joints -------------------------------------------------------------------------------------
def _joint_health(document, status):
    document.new_page('Joint health')
    document.paragraph('Status follows each joint\'s most severe finding (see Data coverage and method). Key metrics '
                       'are the largest values in the '
                       'matched flight recordings: tracking is actual − target position, Current Δ is actual − target '
                       'current.', size=9, color=MUTED)
    document.y += 8
    rows = [(row.joint, Chip(row.status), '\n'.join(row.metrics) or 'No recording', str(row.events), row.trend,
             row.notes)
            for row in status.health.joints]
    if not rows:  # evidence from several robots is not rated
        rows = [(joint.joint, Chip(joint.status), 'No recording', '–', '–', joint.summary) for joint in status.joints]
    document.table(('Joint', 'Status', 'Key metrics', 'Events', 'Trend', 'Notes'), rows, (.11, .18, .21, .08, .1, .32),
                   size=7.5, bold_first=True)
    _monthly_chart(document, status.health.monthly)


def _monthly_chart(document, monthly):
    """Classified events per month, stacked by class."""
    months = sorted(month for month in monthly if month != 'Unknown')
    totals = {}
    for month in months:
        for name, count in monthly[month].items():
            if name != 'Uninterpreted':
                totals[name] = totals.get(name, 0) + count
    if len(months) < 2 or not totals:
        return
    order = sorted(totals, key=lambda name: (-totals[name], name))
    shown, other = order[:len(CLASS_COLORS)], order[len(CLASS_COLORS):]
    series = [(name, color, [monthly[month][name] for month in months]) for name, color in zip(shown, CLASS_COLORS)]
    if other:
        series.append(('Other classified', OTHER_COLOR, [sum(monthly[month][name] for name in other)
                                                         for month in months]))
    height = 130
    document.ensure(height + 60)
    document.paragraph('Classified events per month', size=10, weight='bold')
    document.paragraph('Uninterpreted controller codes are left out; one event can carry more than one class.', size=8,
                       color=MUTED)
    top = document.y + 26
    axes = document.figure.add_axes(((LEFT + 28) / PAGE_WIDTH, 1 - (top + height) / PAGE_HEIGHT,
                                     (RIGHT - LEFT - 28) / PAGE_WIDTH, height / PAGE_HEIGHT))
    positions, base = np.arange(len(months)), np.zeros(len(months))
    for name, color, values in series:
        axes.bar(positions, values, .55, bottom=base, color=color, label=name, edgecolor='white', linewidth=1)
        base += values
    for position, total in zip(positions, base):
        axes.text(position, total, f'{int(total)}', ha='center', va='bottom', fontsize=7, color=INK)
    axes.set_xticks(positions, [datetime.strptime(month, '%Y-%m').strftime('%b %Y') for month in months])
    axes.tick_params(labelsize=7.5, colors=MUTED, length=0)
    axes.grid(True, axis='y', color='#e3e9ea', linewidth=.5)
    axes.set_axisbelow(True)
    axes.set_ylim(0, max(base) * 1.15)
    for name, spine in axes.spines.items():
        spine.set_visible(name == 'bottom')
        spine.set_color('#b9c5c8')
    axes.legend(loc='lower left', bbox_to_anchor=(0, 1.02), ncol=len(series), fontsize=7, frameon=False,
                labelcolor=INK, handlelength=1, handleheight=1, columnspacing=1.2, borderaxespad=0)
    document.y = top + height + 26


# Findings -------------------------------------------------------------------------------------
def _findings(document, status):
    health = status.health
    document.start_section('Findings')
    if health.findings:
        document.paragraph('One finding per event class and joint; the fixes are under Finding details and '
                           'Recommendations.', size=9, color=MUTED)
        document.y += 6
        document.table(('ID', 'Severity', 'Category', 'Joint', 'Events', 'Trend', 'Program location'),
                       [(f.id, Chip(f.severity), f.category, f.joint or '–', str(f.count), f.trend, f.where)
                        for f in health.findings],
                       (.07, .13, .21, .12, .08, .1, .29), size=8)
    else:
        document.paragraph('No classified controller warnings were found in the supplied records.')
    document.heading('Where the program struggles')
    if health.hot_spots:
        _hot_spots(document, health)
        return
    identified = [area for area in status.program_areas if area.program != NOT_IDENTIFIED]
    for area in identified:  # without rated findings, show what the recordings suggest reviewing
        lines = f' · recorded script lines {line_ranges(area.script_lines)}' if area.script_lines else ''
        document.bullet(f'{area.program} · {area.area}{lines}. {area.summary}', size=8.5)
    if not identified:
        document.paragraph('The records do not place the events in a program location. A flight recording at the time '
                           'of an event is needed to do so.')


def _hot_spots(document, health):
    document.table(('Rank', 'Program location', 'Events', 'Event types', 'Likely cause', 'Findings', 'Program Check'),
                   [(str(h.rank), h.where, str(h.count), h.types, h.cause, ', '.join(h.findings),
                     ', '.join(h.program_refs) or '–')
                    for h in health.hot_spots], (.06, .19, .08, .21, .23, .09, .14), size=7.5)
    for check in health.program_checks:
        document.heading(f'Program Check of {check["program"]} · score {check["score"]} / 100', 11)
        document.paragraph(f'The program saved in {check["recording"]}, the program that was running at that stop. '
                           'P-IDs match a Program Check report of the same program.', size=8.5, color=MUTED)
        document.y += 4
        if check['findings']:
            document.table(('ID', 'Severity', 'Category', 'Location', 'Issue'),
                           [(f['id'], Chip(f['severity']), f['category'], f['location'], f['issue'])
                            for f in check['findings']],
                           (.08, .13, .22, .15, .42), size=7.5)
        else:
            document.paragraph('No source value departs from UR guidance.', size=8.5)
    checked = {check['program'] for check in health.program_checks}
    unchecked = [program for program in health.programs if program not in checked]
    if unchecked:
        document.paragraph('Cross-check: run Program Check on ' + ', '.join(unchecked) +
                           ' and compare its payload, blend and motion findings with these locations.',
                           size=8.5, color=MUTED)
    document.paragraph('“Not identified”: no flight recording exists at those times, so the program location is '
                       'unknown.', size=8, color=MUTED)


def _finding_details(document, status):
    """One block per event class: cause, impact and fix once, then its findings by joint."""
    classes = {}
    for finding in status.health.findings:  # most severe first, and so are the classes
        if finding.info:
            classes.setdefault(finding.category, []).append(finding)
    if not classes:
        return
    document.start_section('Finding details')
    document.paragraph('Grouped by event class: cause, impact and fix are stated once, then each joint\'s finding. '
                       'Trend gives the events in the first → second half of the period.', size=9, color=MUTED)
    for name, group in classes.items():
        info = group[0].info
        document.ensure(150)
        document.heading(f'{name} · {", ".join(f.id for f in group)}', 11.5)
        facts = (('Likely cause', info.cause), ('Why it matters', info.impact), ('Recommended fix', info.fix),
                 ('Basis', f'{"; ".join(unique(f.basis for f in group))}. Reference: {info.reference}.'))
        document.table(('', ''), [((label, MUTED, 'bold'), text) for label, text in facts], (.18, .82), size=8.5,
                       header=False)
        document.y -= 6
        document.table(('ID', 'Severity', 'Joint', 'Events', 'Period', 'Trend', 'Codes', 'Where'),
                       [(f.id, Chip(f.severity), f.joint or '–', str(f.count), f.period, f.trend_text,
                         ', '.join(f.codes), f.where) for f in group],
                       (.07, .12, .11, .07, .19, .13, .11, .2), size=7.5)
        recorded = unique(recording for f in group for recording in f.recordings)
        if recorded:
            document.paragraph('Flight recordings at these events: ' + ', '.join(recorded) + '.', size=8, color=MUTED)
            document.y += 4
    for finding in status.health.findings:
        if finding.category == UNINTERPRETED:
            document.heading('Not classified', 11.5)
            document.paragraph(f'{finding.id} · {finding.what} Their meaning is not interpreted here; look them up in '
                               f'the UR error-code directory for this software version.', size=8.5)


def _timeline(document, status):
    if status.health.timeline:
        document.start_section('Event timeline')
        document.paragraph('Recorded flight reports, and the first and latest occurrence of each critical or high '
                           'finding.', size=9, color=MUTED)
        document.y += 6
        document.table(('Time', 'Event', 'Codes · joint · program', 'Finding'), status.health.timeline,
                       (.2, .3, .38, .12), size=8)


# Advice and scope ---------------------------------------------------------------------------------
def _recommendations(document, status):
    document.start_section('Recommendations')
    for heading, texts in status.health.recommendations or [('Recommended next steps', status.actions)]:
        paragraphs(document, heading, texts, numbered=True)
        document.y += 4
    document.paragraph('Change motion or payload settings only after checking the real tool, part and cell. Keep the '
                       'original records for follow-up.', size=8.5, color=MUTED)


def _coverage(document, status):
    document.start_section('Data coverage and method')
    paragraphs(document, 'Coverage', status.coverage)
    gaps = status.diagnostic_report.gaps
    paragraphs(document, 'Gaps in the data', gaps[:MAX_GAPS])
    if len(gaps) > MAX_GAPS:
        document.paragraph(f'{len(gaps) - MAX_GAPS} further source notes are listed in the app\'s Coverage & sources '
                           f'view.', size=8.5, color=MUTED)
    paragraphs(document, 'How findings are rated', METHOD)
    paragraphs(document, 'Limits', status.limitations + [
        'This review does not replace a risk assessment (ISO 10218 / ISO/TS 15066) or a physical inspection.'])
    references = {finding.info.url: finding.info.reference for finding in status.health.findings if finding.info}
    for url in status.diagnostic_report.references:
        references.setdefault(url, _reference_title(url))
    if references:
        document.heading('References')
        for url, title in references.items():
            document.link(title, url)


def _reference_title(url):
    page = url.rstrip('/').rsplit('/', 1)[-1].replace('.html', '')
    return 'UR ' + page.replace('CODE_', 'error code C').replace('-', ' ')
