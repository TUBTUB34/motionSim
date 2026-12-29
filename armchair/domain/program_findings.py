"""Program check results in report form: severity, location, fix, observations and a score.

Only checks the source can decide ('Review recommended') become findings; checks that need runtime evidence or a
specification become observations to verify. Severity is fixed per category (``SEVERITY_RULE``), the score follows
``SCORE_RULE``; both are printed in the report. IDs follow the report order, so Robot Status can cite them.
"""
from dataclasses import dataclass
import re

from armchair.domain.program_checks import (ACCELERATION, BLEND_OVERLAP, CATEGORIES, CONTINUATION, DIAGNOSTICS,
                                            DISTANCE, MANUAL, PAYLOAD, PAYLOAD_CHANGES, PROCESS, REVIEW, TCP,
                                            TCP_CHANGES, TRANSITION, VELOCITY)

ESTIMATE = re.compile(r'Source-definition estimate using (.*?)\. '
                      r'Initialization order, runtime changes and execution are not proven\.', re.S)
# Shared qualifications appear once in the interpretation section. Numeric values, comparisons and specific caveats
# stay intact in each result.
SHARED_TEXT = (
    'This is not a safety limit or measured acceleration.',
    'Configured source value only; runtime motion is not certified.',
    'Source geometry does not prove a skipped waypoint; controller planning and execution require verification.',
    'First source occurrence; execution order and physical correctness are not proven.',
    'Additional source occurrence; execution order and physical correctness are not proven.',
    'Confirm tool plus workpiece mass, centre of gravity and inertia against the real tool; update payload when the '
    'workpiece changes.',
    'Confirm the configured TCP against the actual tool and each tool change.',
)
SEVERITIES = ('Critical', 'High', 'Medium', 'Low', 'Info')
PENALTY = {'Critical': 25, 'High': 10, 'Medium': 5, 'Low': 1, 'Info': 0}
SCORE_RULE = ('Program health score: 100 minus 25 per Critical, 10 per High, 5 per Medium and 1 per Low finding '
              '(never below 0). It ranks programs for review; it is not a pass mark or a safety rating.')
SEVERITY_RULE = ('Severity: invalid payload or TCP settings are High (a mismatched load model is a leading cause of '
                 'protective stops and joint wear); motion values outside UR guidance or the entered specification, '
                 'blend overlaps and payload transitions are Medium; move-distance and efficiency items are Low.')
UR_DOCUMENTED = 'UR documented recommendation'
INFERENCE = 'Engineering best practice / inference'

# category: (severity, why it matters)
CATEGORY_RULES = {
    PAYLOAD: ('High', 'The payload mass and centre of gravity tell the controller what it carries. A mismatch is a '
                      'leading cause of protective stops and adds wear to every joint.'),
    PAYLOAD_CHANGES: ('High', 'The payload must change when a part is picked or placed; otherwise the controller works '
                              'with the wrong load for part of the cycle.'),
    TCP: ('High', 'A wrong TCP moves every linear path, blend and speed limit to the wrong point on the tool.'),
    TCP_CHANGES: ('High', 'The active TCP must change with the tool; a stale TCP shifts every following linear move.'),
    ACCELERATION: ('Medium', 'Acceleration above the UR starting value raises joint torque and current, which causes '
                             'protective stops and wear, most of all with a heavy payload at long reach.'),
    BLEND_OVERLAP: ('Medium', 'Overlapping or oversized blends make the controller shrink or skip blends, so the '
                              'executed path differs from the taught one.'),
    CONTINUATION: ('Medium', 'A blend interrupted by a wait or branch becomes a stop-start, adding cycle time and '
                             'torque peaks.'),
    VELOCITY: ('Medium', 'Speeds above the applicable specification can trigger safety-limit stops.'),
    DISTANCE: ('Low', 'Very short or zero-length moves cause unnecessary stop-start motion.'),
    TRANSITION: ('Medium', 'An instantaneous payload change on a heavy or vacuum-held part gives the controller a '
                           'sudden load step.'),
    PROCESS: ('Medium', 'Waits and blocking calls inside blended process motion interrupt the path.'),
    DIAGNOSTICS: ('Low', 'Busy loops and repeated connections load the controller and can cause "runtime too much '
                         'behind" stops.'),
}
LIMIT = re.compile(r'Exceeds (UR suggested starting value|user-supplied specification) ≤([0-9.eE+-]+) ([^.]+)\.')


def line_ranges(lines):
    """Compress consecutive lines without concealing gaps."""
    runs = []
    for number in sorted(set(lines)):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ', '.join(str(first) if first == last else f'{first}–{last}' for first, last in runs)


def script_location(lines):
    if not lines:
        return 'Whole program'
    return ('Script line ' if len(lines) == 1 else 'Script lines ') + line_ranges(lines)


@dataclass(frozen=True)
class FindingGroup:
    category: str
    status: str
    detail: str
    estimated: bool
    assumptions: tuple
    findings: tuple

    @property
    def lines(self):
        return tuple(sorted({finding.line for finding in self.findings if finding.line}))

    @property
    def references(self):
        """1-based numbers in REFERENCES, as printed."""
        return tuple(sorted({finding.reference + 1 for finding in self.findings}))


def assumptions_in(finding):
    """The initial values behind an estimate, each text once."""
    return tuple(dict.fromkeys(' '.join(match.group(1).split()) for match in ESTIMATE.finditer(finding.detail)))


def group_findings(findings):
    """Combine equal results, keeping every line, evidence and assumption.

    Values, units, limits, status and literal/estimate basis are part of identity. No numeric rounding or fuzzy text
    matching is used, so different values are never combined.
    """
    grouped = {}
    for finding in findings:
        assumptions = assumptions_in(finding)
        detail = ESTIMATE.sub('', finding.detail)
        for phrase in SHARED_TEXT:
            detail = detail.replace(phrase, '')
        detail = ' '.join(detail.split())
        category = 'Source files' if detail.startswith('No matching generated .script file.') else finding.category
        key = (category, finding.status, detail, bool(assumptions), bool(finding.line))
        members, notes = grouped.setdefault(key, ({}, {}))
        members.setdefault((finding.line, finding.evidence, finding.detail, finding.reference), finding)
        notes.update(dict.fromkeys(assumptions))
    return [FindingGroup(category, status, detail, estimated, tuple(notes), tuple(members.values()))
            for (category, status, detail, estimated, _), (members, notes) in grouped.items()]


def fix_for(category, detail):
    """A specific correction, with the target value when the check states one."""
    limit = LIMIT.search(detail)
    if limit and category in (ACCELERATION, VELOCITY):
        basis, value, unit = limit.groups()
        change = f'Lower {"a" if category == ACCELERATION else "v"} to {float(value):g} {unit} or less'
        if basis.startswith('UR'):
            return (f'{change} (UR suggested starting value), or validate the higher value on the robot with the real '
                    'payload before production.')
        return f'{change}, or update the specification if it is out of date.'
    if 'Non-positive' in detail:
        return 'Correct the non-positive value in the move command.'
    if 'OptiMove fraction' in detail:
        return 'Use an OptiMove fraction between 0 and 1.'
    if category == BLEND_OVERLAP:
        return ('Reduce the blend radius to less than half of each neighbouring move distance shown, or move the '
                'waypoints apart; use r=0 at pick and place points that must be reached exactly.')
    if category in (PAYLOAD, PAYLOAD_CHANGES):
        return ('Correct the payload call: measured mass in kg, centre of gravity in m from the flange, and inertia '
                'where needed (set_target_payload).')
    if category in (TCP, TCP_CHANGES):
        return ('Correct the TCP from the measured tool (x, y, z in m; rotation vector in rad) and switch it with '
                'set_tcp at tool changes.')
    return 'Correct the value on the listed line and re-run Program Check.'


@dataclass(frozen=True)
class ProgramFinding:
    id: str
    severity: str
    category: str
    lines: tuple
    issue: str
    fix: str
    why: str
    evidence: str
    basis: str
    references: tuple = ()

    @property
    def location(self):
        return script_location(self.lines)


@dataclass(frozen=True)
class Observation:
    category: str
    items: list
    lines: tuple

    @property
    def location(self):
        if len(self.lines) > 12:
            return f'{len(self.lines)} script lines, from {self.lines[0]} to {self.lines[-1]}'
        return script_location(self.lines)


@dataclass(frozen=True)
class ProgramReport:
    findings: list
    observations: list
    values: list  # FindingGroups that are source values or within guidance
    score: int

    def counts(self):
        return [(name, sum(finding.severity == name for finding in self.findings)) for name in SEVERITIES]

    def actions(self):
        """Fixes in priority order, one per distinct fix, citing the findings they close."""
        steps = {}
        for finding in self.findings:
            steps.setdefault((finding.severity, finding.fix), []).append(finding.id)
        ordered = sorted(steps.items(), key=lambda step: SEVERITIES.index(step[0][0]))
        return [f'{fix} [{", ".join(ids)}]' for (_severity, fix), ids in ordered]


def program_report(review):
    """Findings, observations and score of one ProgramReview (deterministic order)."""
    groups = group_findings(review.findings)
    issues = sorted((group for group in groups if group.status == REVIEW),
                    key=lambda group: (SEVERITIES.index(CATEGORY_RULES[group.category][0]),
                                       CATEGORIES.index(group.category), group.lines))
    findings = [_program_finding(number, group) for number, group in enumerate(issues, 1)]
    return ProgramReport(findings, _observations(groups),
                         [group for group in groups if group.status not in (REVIEW, MANUAL)],
                         max(0, 100 - sum(PENALTY[finding.severity] for finding in findings)))


def _program_finding(number, group):
    severity, why = CATEGORY_RULES[group.category]
    example = next((finding for finding in group.findings if finding.evidence), None)
    evidence = ''
    if example:
        evidence = f'Line {example.line}: {example.evidence[:240]}' + '…' * (len(example.evidence) > 240)
    documented = group.category == ACCELERATION or any(finding.reference for finding in group.findings)
    return ProgramFinding(f'P-{number:02d}', severity, group.category, group.lines, group.detail,
                          fix_for(group.category, group.detail),
                          why, evidence, UR_DOCUMENTED if documented else INFERENCE, group.references)


def _observations(groups):
    """What the source cannot decide, one entry per category; 'Source files' comes last."""
    manual = {}
    for group in groups:
        if group.status == MANUAL:
            items, lines = manual.setdefault(group.category, ({}, set()))
            items[group.detail] = None
            lines.update(group.lines)
    return [Observation(category, list(manual[category][0]), tuple(sorted(manual[category][1])))
            for category in (*CATEGORIES, 'Source files') if category in manual]
