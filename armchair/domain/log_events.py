"""What robot log lines say: monitored incidents, the joint each belongs to, and evidence totals.

Counts are evidence to investigate, never a prediction, and never normalised by operating hours.
"""
from collections import Counter, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re

from armchair.domain.robots import JOINTS

MAX_LOG_BYTES = 64 * 1024 * 1024
UNINTERPRETED = 'Uninterpreted controller code'
HEALTH_SIGNAL = 'Joint health signal'
CATEGORIES = ('Collision', 'Position deviation', 'Payload warning', HEALTH_SIGNAL, 'Safety limit proximity',
              'Blend warning')
UR_CODES = 'https://www.universal-robots.com/manuals/EN/HTML/SW5_24/Content/prod-err-codes/topics/'

# ErrorCodes.pdf lists these families under the indicated headings. The A number
# identifies the joint (0 through 5); the colon suffix is a log-message variant.
CODES = {
    'C153': ('Position deviation', 'Position deviates from path'),
    'C159': ('Payload warning', 'Payload set to 0 kg; check mass and center of gravity'),
    'C157': ('Collision', 'Collision detected by joint'),
    'C158': ('Payload warning', 'Payload set to 0 kg; check mass and center of gravity'),
}
# These UR Application Deployment workshop signals describe the application,
# not a particular joint. Their A subcodes must never become joint indices.
# Exact code meanings: official CODE_150/151/152/171.html error-code pages.
CONTROLLER_CODES = {
    'C150': ('Safety limit proximity', 'Position near configured joint limits'),
    'C151': ('Safety limit proximity', 'Tool orientation near configured limits'),
    'C152': ('Safety limit proximity', 'Position near a configured safety plane'),
    'C171': ('Blend warning', 'Blend issue; review the exact controller subtype'),
}
BLEND_DESCRIPTIONS = {
    0: 'Waypoint skipped during MoveC blending',
    1: 'MoveC blend radius is too small',
    3: 'Waypoint skipped during ServoC blending',
    9: 'Waypoint skipped during MoveP blending',
    10: 'MoveP blend radius is too small',
    **{value: 'MoveJ waypoint skipped because blends overlap' for value in (4, 5, 6, 7)},
    **{value: 'MoveL waypoint skipped because blends overlap' for value in (11, 12, 13, 14)},
}
# Joint-health codes selected from the supplied ErrorCodes.pdf. These are
# indicators to investigate, not a prediction that a joint will fail.
# CB3-style A values identify a joint; e-Series messages use source 110-115.
HEALTH_CODES = {
    'C163': ('Repeated protective stops', 'a_joint'),
    'C174': ('Sudden jump in joint torque', 'a_joint_variants'),
    'C261A4': ('Joint temperature too high', 'source'),
    'C263A0': ('Motor encoder critical error', 'source'),
    'C263A1': ('Motor encoder unavailable', 'source'),
    'C263A2': ('Motor encoder calibration invalid', 'source'),
    'C263A3': ('Motor encoder calibration quality poor', 'source'),
    'C263A4': ('Motor encoder calibration quality poor', 'source'),
    'C263A39': ('Motor encoder data CRC invalid', 'source'),
    'C263A41': ('Too many invalid motor encoder samples', 'source'),
    'C265A0': ('Joint encoder position invalid', 'source'),
    'C265A5': ('Joint encoder near operating limits', 'source'),
    'C265A6': ('Joint encoder not responding', 'source'),
    'C265A26': ('Joint encoder decoding warning', 'source'),
    'C265A41': ('Joint encoder read-head temperature out of range', 'source'),
    'C265A42': ('Joint encoder signal amplitude low', 'source'),
    'C265A47': ('Joint encoder magnetic decoding error', 'source'),
    'C265A48': ('Joint encoder signal lost', 'source'),
    'C265A53': ('Repeated joint encoder warnings', 'source'),
    'C284A0': ('Brake release critical error', 'source'),
    'C284A6': ('Motor could not move far enough during brake release', 'source'),
    'C306A1': ('Joint did not stop fast enough', 'source'),
    'C306A9': ('Joint moved beyond allowable limit; possible brake problem', 'source'),
    'C306A10': ('Motor current exceeded limit', 'source'),
    'C350A0': ('Joint drifted in failed-brake state', 'source'),
    'C350A1': ('Movement blocked by failed brake system', 'source'),
    'C350A3': ('Brake system failed to engage', 'source'),
    'C361A0': ('Excessive gear torsion', 'source'),
    'C361A1': ('Movement blocked after excessive gear torsion', 'source'),
    # Family-level CB3 signals retain their A subcode; only source 110-115 maps a joint.
    'C46': ('Loose gearbox or bad encoder mounting', 'source'),
    'C62': ('Thermal issue', 'source'),
    'C75': ('Joint encoder error', 'source'),
}
CODE = re.compile(r'^((C\d+)A(\d+)):\d+$')
MODE_FAMILIES = ('C100', 'C101', 'C102')  # mode changes and real or simulated robot selection
STOP_FAMILIES = ('C153', 'C157', 'C158', 'C159')
STOP_WINDOW = timedelta(hours=8)


@dataclass
class LogData:
    source: str
    events: list        # newest first
    skipped: int        # malformed records
    metadata: dict      # coverage, payload context, unmapped signals, file names and notices
    diagnostics: dict   # see summarize


class _Sessions:
    """Numbers controller sessions. A dated header that a rotation repeated in the next file is the same session."""

    def __init__(self):
        self.current = self._last = 0
        self._known = {}
        self._occurrences = Counter()

    def start_file(self):
        self._occurrences.clear()

    def header(self, line, file_index):
        self._occurrences[line] += 1
        key = line, self._occurrences[line]
        first_file, session = self._known.get(key, (file_index, None))
        # Repeated reboot markers within one file, and undated ones, are separate sessions.
        if '(' in line and first_file < file_index:
            self.current = session
        else:
            self._last += 1
            self.current = self._last
            self._known[key] = file_index, self.current


def parse_events(files, metadata=None, check=lambda: None, *, include_unmapped=False):
    """Incidents and the number of malformed records from ``files``, an iterable of (name, lines), oldest file first.

    ``metadata`` receives the dates covered, the payload context and the count of signals without a joint.
    ``include_unmapped`` also keeps codes this application does not interpret, for searching around an incident.
    """
    metadata = metadata if metadata is not None else {}
    metadata.update(first_date='', last_date='', context=[], unmapped=0)
    events, seen, sessions, skipped = [], set(), _Sessions(), 0
    for file_index, (name, lines) in enumerate(files):
        sessions.start_file()
        for number, line in enumerate(lines, 1):
            check()
            if line.startswith('******** Log start'):
                sessions.header(line.strip(), file_index)
                continue
            if ' :: ' not in line:
                continue
            fields = [part.strip() for part in line.split(' :: ')]
            timestamp = _timestamp(fields[2]) if len(fields) >= 6 else None
            if timestamp is None:
                skipped += 1
                continue
            message = ' :: '.join(fields[5:])
            day = timestamp.date().isoformat()
            metadata['first_date'] = min(metadata['first_date'] or day, day)
            metadata['last_date'] = max(metadata['last_date'], day)
            match = CODE.match(fields[4])
            if not match or match.group(2) == 'C0':
                continue  # controller status messages are not diagnostic faults
            code, family, subcode = match.group(1), match.group(2), int(match.group(3))
            when = {'date': day, 'time': timestamp.isoformat(sep=' '), 'code': code}
            if include_unmapped and family in MODE_FAMILIES:
                metadata['context'].append({**when, 'message': message})
                continue
            incident = sessions.current, fields[1], code
            if code == 'C162A0' and incident not in seen:
                seen.add(incident)
                metadata['context'].append(when)
            meaning = _interpret(code, family, subcode, fields[3])
            if meaning is None and not include_unmapped:
                continue
            category, description, joint = meaning or (UNINTERPRETED, UNINTERPRETED, 'Unknown')
            if joint == 'Unknown':
                metadata['unmapped'] += 1
                if not include_unmapped:
                    continue
            # One incident may be logged as :5 and :6 within milliseconds, at the same controller uptime.
            key = (*incident, joint, message if include_unmapped else '')
            if key in seen:
                continue
            seen.add(key)
            events.append({**when, 'joint': joint, 'family': family, 'category': category, 'description': description,
                           'session': sessions.current, 'message': message, 'uptime': fields[1],
                           'source_path': name, 'source_line': number})
    return events, skipped


def _timestamp(text):
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _interpret(code, family, subcode, source):
    """(category, description, joint) for a monitored code. The joint is 'Unknown' when the record does not name one."""
    if family in CONTROLLER_CODES:
        category, description = CONTROLLER_CODES[family]
        if family == 'C171':
            description = BLEND_DESCRIPTIONS.get(subcode, description)
        return category, description, 'Controller'
    if family in CODES and subcode < len(JOINTS):
        return *CODES[family], JOINTS[subcode]
    rule = HEALTH_CODES.get(code) or HEALTH_CODES.get(family)
    if rule is None:
        return None
    description, mode = rule
    if mode == 'source':
        try:
            index = int(source) - 110
        except ValueError:
            index = -1
    else:
        index = subcode - len(JOINTS) if mode == 'a_joint_variants' and subcode >= len(JOINTS) else subcode
    return HEALTH_SIGNAL, description, JOINTS[index] if 0 <= index < len(JOINTS) else 'Unknown'


def summarize(events, joints, coverage):
    """Per-joint evidence for the whole log and its last 30 and 90 days: {'all' | '30' | '90': {...}}."""
    first = coverage.get('first_date') or min((event['date'] for event in events), default='')
    last = coverage.get('last_date') or max((event['date'] for event in events), default='')
    by_joint = {joint: sorted((event for event in events if event['joint'] == joint), key=lambda event: event['time'])
                for joint in joints}
    result = {}
    for period in ('all', '30', '90'):
        start = first if period == 'all' else _days_before(last, int(period) - 1)
        result[period] = dict(cards=[_joint_card(joint, own, start, first, last) for joint, own in by_joint.items()],
                              start=start, end=last,
                              payload_context=sum(item['date'] >= start for item in coverage.get('context', [])))
    return result


def _days_before(day, count):
    return (date.fromisoformat(day) - timedelta(days=count)).isoformat() if day else ''


def _joint_card(joint, events, start, first, last):
    selected = [event for event in events if event['date'] >= start]
    health = sum(event['category'] == HEALTH_SIGNAL for event in selected)
    stops = [event for event in selected if event['family'] in STOP_FAMILIES]
    peak, peak_time = _peak_stops(stops)
    recent_start, previous_start = _days_before(last, 29), _days_before(last, 59)
    if health:
        status = 'Review health signals'
    elif len(stops) > 1:
        status = 'Investigate repeated stops'
    else:
        status = 'Review incident' if selected else 'No monitored incidents'
    return dict(joint=joint, status=status, total=len(selected), health=health, stops=len(stops),
                days=len({event['date'] for event in selected}), last=selected[-1]['time'] if selected else '',
                peak=peak, peak_time=peak_time,
                recent=sum(recent_start <= event['date'] <= last for event in events),
                previous=sum(previous_start <= event['date'] < recent_start for event in events),
                comparison_available=bool(first and first <= previous_start),
                codes=[{'code': code, 'count': count, 'url': f'{UR_CODES}CODE_{code.split("A")[0][1:]}.html'}
                       for code, count in Counter(event['code'] for event in selected).most_common()])


def _peak_stops(stops):
    """Most stops within any eight hours of wall-clock time in one log session, and when that was reached."""
    windows, peak, peak_time = {}, 0, ''
    for event in stops:
        window = windows.setdefault(event.get('session', 0), deque())
        now = datetime.fromisoformat(event['time'])
        while window and now - window[0] >= STOP_WINDOW:
            window.popleft()
        window.append(now)
        if len(window) > peak:
            peak, peak_time = len(window), event['time']
    return peak, peak_time
