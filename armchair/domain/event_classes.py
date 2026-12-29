"""Documented classes of controller events, and the fixed rules that rate them. ``METHOD`` is printed in every report.

Only codes with a documented meaning have a class; every other code stays unclassified and is never given a meaning.
"""
import re
from typing import NamedTuple

from armchair.domain.guidance import ERROR_BASE, ERROR_DIRECTORY, PROTECTIVE_STOP

SEVERITIES = ('Critical', 'High', 'Medium', 'Low', 'Info')
STATUS_BY_SEVERITY = {'Critical': 'Critical', 'High': 'Attention required', 'Medium': 'Monitor', 'Low': 'Good',
                      'Info': 'Good'}


class EventClass(NamedTuple):
    severity: str
    recurring_severity: str
    cause: str
    impact: str
    program: str      # program change
    hardware: str     # maintenance action
    application: str  # check in the cell
    reference: str
    url: str

    @property
    def fix(self):
        return ' '.join(text for text in (self.program, self.application, self.hardware) if text)


CLASSES = {
    'Collision detection': EventClass(
        'Medium', 'High',
        'Contact, a payload or centre of gravity that differs from the real tool and part, or a demanding move.',
        'Each detection is a protective stop: the cycle is interrupted, and a load model that is wrong '
        'makes the joints work harder than the controller expects.',
        'Check Set Payload at every pick and place against the real tool and part, and review acceleration '
        'and blends on the moves leading into the stop.',
        '',
        'Inspect the cell where the stops occur for contact with fixtures, parts or the robot\'s own cables.',
        'UR: Understanding protective stops', PROTECTIVE_STOP),
    'Position deviation': EventClass(
        'Medium', 'High',
        'The joint could not follow the planned path: contact, an inaccurate load model or more motion demand than '
        'the joint can deliver.',
        'Path-following stops interrupt the cycle; repeated deviations on one joint point at load or motion demand on '
        'that joint.',
        'Reduce acceleration on the affected moves and confirm the active payload and TCP where the stops occur.',
        '',
        'Check the path for contact and for hoses or cables that drag on the arm.',
        'UR error code C153', ERROR_BASE + 'CODE_153.html'),
    'Payload / load model': EventClass(
        'Medium', 'High',
        'The configured payload (mass or centre of gravity) does not match what the robot is carrying.',
        'An incorrect load model is a leading cause of protective stops and adds wear to every joint.',
        'Set the payload explicitly at pick and place (Set Payload / set_payload) using measured tool and part values.',
        '',
        'Weigh the tool and the heaviest part, and measure the centre of gravity, before changing the program.',
        'UR error code C162', ERROR_BASE + 'CODE_162.html'),
    'Repeated protective stops': EventClass(
        'Critical', 'Critical',
        'An application problem that is not resolved by resetting, or a joint fault.',
        'UR asks for the cause of repeated protective stops to be resolved before routine operation continues.',
        'Find the program stage where the stops repeat and correct its load or motion settings.',
        'If the application checks do not explain the stops, send the support files to qualified UR service.',
        'Verify contact, payload and centre of gravity at the stopping stage.',
        'UR: Understanding protective stops', PROTECTIVE_STOP),
    'Torque demand': EventClass(
        'Medium', 'High',
        'An abrupt change of commanded torque, usually a hard transition between moves or a sudden load change.',
        'Torque jumps load the gearbox and can end in protective stops.',
        'Smooth the transition into the affected move: lower acceleration, review blends and remove unnecessary stops.',
        '',
        'Check for sudden load changes at that stage (part release, contact).',
        'UR error code C174', ERROR_BASE + 'CODE_174.html'),
    'Blend / waypoint': EventClass(
        'Low', 'Medium',
        'Blend radii that overlap or are too small for the waypoint spacing, so the controller skips or shortens a '
        'blend.',
        'Skipped waypoints change the executed path from the one that was taught.',
        'Reduce blend radii to less than half the distance to neighbouring waypoints, or space the waypoints further '
        'apart.',
        '',
        '',
        'UR error code C171', ERROR_BASE + 'CODE_171.html'),
    'Safety limit proximity': EventClass(
        'Medium', 'Medium',
        'The path runs close to a configured joint, tool-orientation or safety-plane limit.',
        'Little margin to a safety limit causes stops when the path varies slightly.',
        'Move the affected waypoints to keep margin from the configured limits; do not widen limits set by the risk '
        'assessment.',
        '',
        '',
        'UR error codes C150–C152', ERROR_DIRECTORY),
    'Brake': EventClass(
        'Critical', 'Critical',
        'A brake that does not release, engage or hold as expected.',
        'Brake faults are a safety concern and can damage the joint.',
        '',
        'Have the joint\'s brake checked by qualified service before further production use.',
        '',
        'UR error codes (brake)', ERROR_DIRECTORY),
    'Gear torsion': EventClass(
        'Critical', 'Critical',
        'Excessive twist between the motor and joint output.',
        'Excessive gear torsion indicates overload or damage in the drive train.',
        '',
        'Have the joint inspected by qualified service; send the support files.',
        'Check for collisions or overloads around the time of the warning.',
        'UR error code C361', ERROR_DIRECTORY),
    'Encoder': EventClass(
        'High', 'High',
        'Encoder signal, calibration or mounting problems.',
        'Encoder errors stop the robot and can indicate a hardware fault in the joint.',
        '',
        'Have the joint encoder checked by qualified service if the warning recurs.',
        '',
        'UR error codes (encoder)', ERROR_DIRECTORY),
    'Temperature': EventClass(
        'High', 'High',
        'Joint temperature above the controller\'s limit.',
        'Sustained high temperature shortens joint life.',
        'Reduce duty on the affected joint (acceleration, dwell under load) if the cell runs hot.',
        'Check ventilation and joint condition with qualified service if it recurs.',
        'Check ambient temperature and air flow around the arm.',
        'UR error codes (thermal)', ERROR_DIRECTORY),
    'Motor current': EventClass(
        'High', 'High',
        'Motor current above the controller limit.',
        'Overcurrent stops indicate overload or a drive problem.',
        'Review payload and acceleration on the affected moves.',
        'If it recurs with correct payload and motion, have the joint checked by qualified service.',
        '',
        'UR error code C306', ERROR_DIRECTORY),
}

METHOD = [
    'Events are fault bursts: log entries within 2 seconds of each other count once. A finding groups the bursts that '
    'share an event class and a joint.',
    'Severity: brake, gear-torsion and repeated-protective-stop codes are Critical; encoder, temperature and '
    'motor-current codes are High. '
    'Collision, position-deviation, payload and torque-demand warnings are Medium once and High when they recur. '
    'Blend warnings are Low once and Medium when they recur. Codes without a documented meaning are Info. '
    'A Low or Medium finding with a Rising trend moves up one level and is then marked as engineering inference.',
    'Joint status follows its most severe finding: Critical → Critical, High → Attention required, Medium → Monitor, '
    'Low/Info or none → Good. '
    '“Limited evidence” and “Not assessed” mean the records cannot support a status.',
    'Trend compares the first and second half of the logged period: Rising or Falling when one half has at least 1.5 '
    'times the events of the other; '
    'fewer than 4 events are not trended. Counts are not normalised by operating hours.',
]
# Program Check topics that bear on each event class (names from program_review.CATEGORIES).
RELATED_PROGRAM_CHECKS = {
    'Collision detection': ('Initial payload / CoG / inertia', 'Dynamic payload changes',
                            'Payload transition and inertia', 'Acceleration recommendations'),
    'Position deviation': ('Initial payload / CoG / inertia', 'Dynamic payload changes', 'Acceleration recommendations',
                           'Initial TCP', 'Dynamic TCP changes'),
    'Payload / load model': ('Initial payload / CoG / inertia', 'Dynamic payload changes',
                             'Payload transition and inertia'),
    'Repeated protective stops': ('Initial payload / CoG / inertia', 'Dynamic payload changes',
                                  'Acceleration recommendations'),
    'Torque demand': ('Acceleration recommendations', 'Blend radius overlap', 'Blended motion continuation'),
    'Blend / waypoint': ('Blend radius overlap', 'Blended motion continuation'),
    'Safety limit proximity': ('Velocity specifications',),
    'Motor current': ('Initial payload / CoG / inertia', 'Acceleration recommendations'),
}

CODES = {157: 'Collision detection', 153: 'Position deviation', 163: 'Repeated protective stops',
         171: 'Blend / waypoint',
         361: 'Gear torsion', 62: 'Temperature', **dict.fromkeys((158, 159, 162), 'Payload / load model'),
         **dict.fromkeys((173, 174), 'Torque demand'), **dict.fromkeys((150, 151, 152), 'Safety limit proximity'),
         **dict.fromkeys((284, 350), 'Brake'), **dict.fromkeys((263, 265, 75, 46), 'Encoder')}
SUBCODES = {(306, 1): 'Brake', (306, 9): 'Brake', (306, 10): 'Motor current', (261, 4): 'Temperature'}


def event_class(code):
    """The documented class of a controller code, or '' when its meaning is not established."""
    match = re.match(r'C(\d+)(?:A(\d+))?', code)
    if not match:
        return ''
    number = int(match[1])
    return CODES.get(number) or SUBCODES.get((number, int(match[2] or -1)), '')


def code_family(code):
    """C157 for C157A2; the code itself when it has another form."""
    match = re.match(r'C\d+', code)
    return match.group() if match else code


def trend(times, start, end):
    """('Rising', 'Falling', 'Stable' or 'Too few', events in the first half, in the second half). See METHOD."""
    times = [time for time in times if time is not None]
    if len(times) < 4 or start is None or end <= start:
        return 'Too few', 0, 0
    middle = start + (end - start) / 2
    first = sum(time < middle for time in times)
    second = len(times) - first
    if second >= 1.5 * max(first, 1):
        return 'Rising', first, second
    if first >= 1.5 * max(second, 1):
        return 'Falling', first, second
    return 'Stable', first, second
