"""Which recording belongs to which logged fault burst, and which of its samples is the fault.

Wall-clock association and locating the fault sample are deliberately separate steps: agreeing clocks say that
two files describe the same stop, not when in the recording it happened.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import re

import numpy as np

MATCH_SECONDS = 2.0
MONTHS = {name: number for number, name in enumerate(
    ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'), 1)}
ZONES = {'UTC': 0, 'GMT': 0, 'CET': 60, 'CEST': 120}
FAULT_FLAGS = ('Protective stop', 'Protective stop active', 'Fault active', 'Collision detected')


# Clocks ---------------------------------------------------------------------------------
@lru_cache(maxsize=65536)
def parse_time(text):
    """A datetime, zoned only when the text names its zone, or None.

    UR's summary.log prints local time like ``Mon Oct 12 15:10:47 CEST 2026``. Only unambiguous abbreviations give a
    zone; CST, IST and others name several, so those times stay the controller's wall time.
    """
    text = str(text).strip()
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        pass
    match = re.fullmatch(r'[A-Za-z]{3} ([A-Za-z]{3}) +(\d{1,2}) (\d{2}):(\d{2}):(\d{2}) '
                         r'([A-Z]{2,5}|[+-]\d{4}) (\d{4})', text)
    if not match:
        return None
    month, day, hour, minute, second, zone, year = match.groups()
    offset = ZONES.get(zone)
    if zone[0] in '+-':
        if int(zone[3:]) >= 60:
            return None
        offset = int(zone[0] + '1') * (int(zone[1:3]) * 60 + int(zone[3:]))
    try:
        return datetime(int(year), MONTHS[month], int(day), int(hour), int(minute), int(second),
                        tzinfo=None if offset is None else timezone(timedelta(minutes=offset)))
    except (KeyError, ValueError):
        return None


def log_zone(text):
    """The operator's verified log offset, or None when left blank: a log's zone is never guessed."""
    text = text.strip()
    if not text:
        return None
    match = re.fullmatch(r'([+-])(\d{2}):(\d{2})', text)
    if not match:
        raise ValueError('Log UTC offset must be blank or use +HH:MM / -HH:MM, for example +02:00.')
    minutes = int(match[2]) * 60 + int(match[3])
    if int(match[3]) > 59 or minutes > 14 * 60:
        raise ValueError('Log UTC offset must be between -14:00 and +14:00.')
    return timezone(timedelta(minutes=int(match[1] + '1') * minutes))


def seconds_between(later, earlier):
    """None when a time is missing or only one of the two has a zone."""
    if later is None or earlier is None or (later.tzinfo is None) != (earlier.tzinfo is None):
        return None
    return (later - earlier).total_seconds()


def parse_uptime(text):
    """Seconds from ``0d1h2m3.4s`` or ``3.4s``. A bare number is refused, because its unit would be a guess."""
    match = re.fullmatch(r'(?:(\d+)d(\d+)h(\d+)m)?(\d+(?:\.\d+)?)s', str(text).strip())
    if not match:
        return None
    days, hours, minutes, seconds = (float(part or 0) for part in match.groups())
    if match[1] is not None and (hours >= 24 or minutes >= 60 or seconds >= 60):
        return None
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


# Identity -------------------------------------------------------------------------------
def serial_of(metadata):
    return str(metadata.get('serial') or '').strip()


def identity(metadata):
    return str(metadata.get('serial') or metadata.get('robot_id') or '').strip()


# Recordings and bursts --------------------------------------------------------------------
@dataclass
class Matches:
    recordings: dict = field(default_factory=dict)      # burst index -> recording indexes
    ambiguous: set = field(default_factory=set)         # recordings that fit several bursts
    controller_clock: set = field(default_factory=set)  # (burst, recording) compared on the controller's own clock
    assumed: set = field(default_factory=set)           # of those, where the log itself names no robot
    sole_serial: str = ''                               # the one robot that every recording names, if so

    def recording_for(self, burst):
        """The recording of a burst, or None when there is none or more than one."""
        found = self.recordings.get(burst, ())
        return found[0] if len(found) == 1 else None

    def is_ambiguous(self, recording):
        return recording in self.ambiguous or any(recording in found and len(found) > 1
                                                  for found in self.recordings.values())


def match_recordings(flights, bursts, zone=None):
    """Associate recordings with fault bursts of the same controller within MATCH_SECONDS on a common clock."""
    serials = {serial_of(flight.metadata) for flight in flights}
    matches = Matches(sole_serial=serials.pop() if len(serials) == 1 else '')
    for index, flight in enumerate(flights):
        stamp = parse_time(flight.metadata.get('incident_time', ''))
        local = _on_log_clock(stamp, zone)
        found = []
        for number, burst in enumerate(bursts):
            if identity(flight.metadata) and burst[0]['robot_id'] and identity(flight.metadata) != burst[0]['robot_id']:
                continue
            controller = _same_controller(flight, burst, matches.sole_serial)
            if controller and _within(local, burst):
                found.append(number)
                matches.controller_clock.add((number, index))
                if controller == 'assumed':
                    matches.assumed.add((number, index))
            elif _within(stamp, burst):
                found.append(number)
        if len(found) == 1:
            matches.recordings.setdefault(found[0], []).append(index)
        elif found:
            matches.ambiguous.add(index)
    return matches


def _on_log_clock(stamp, zone):
    """A recording's time as the same controller writes it in its log, which states no zone; else None.

    Wall time as printed is correct across daylight-saving changes. ``zone`` is what the operator gave the log.
    """
    if stamp is None or zone is not None and stamp.tzinfo is not None:
        return None
    return stamp.replace(tzinfo=zone)


def _within(stamp, burst):
    deltas = (seconds_between(stamp, parse_time(event['time'])) for event in burst)
    return any(delta is not None and abs(delta) <= MATCH_SECONDS for delta in deltas)


def _same_controller(flight, burst, sole_serial):
    """'same' when both files name one serial; 'assumed' when the log names none but all recordings name this one."""
    serial = serial_of(flight.metadata)
    named = {event['serial'] for event in burst}
    if not serial:
        return ''
    return 'same' if named == {serial} else 'assumed' if named == {''} and sole_serial == serial else ''


# The fault sample -------------------------------------------------------------------------
NO_MARKER = 'No explicit incident uptime or unambiguous fault transition; measurements describe the whole recording.'


def find_marker(flight):
    """(elapsed seconds or None, why). Only an explicit incident uptime or a narrowly named recorded flag counts.

    Safety mode enumerations and generic bit fields are not booleans, so they are not interpreted.
    """
    if flight.metadata.get('incident_uptime') is not None:
        return _uptime_marker(flight, flight.metadata['incident_uptime'])
    changes = {float(flight.time[index]) for header in FAULT_FLAGS if header in flight.columns
               for index in _activations(flight, flight.columns[header])}
    if len(changes) == 1:
        return changes.pop(), 'Recorded fault flag changes from inactive to active at this sample.'
    if changes:
        return None, 'Multiple recorded fault transitions; incident sample is ambiguous.'
    return None, NO_MARKER


def _uptime_marker(flight, text):
    invalid = None, 'Recorded incident uptime is invalid or outside the recording.'
    try:
        uptime = float(str(text).removesuffix('s').strip())
    except ValueError:
        return invalid
    if not flight.sample_count or not flight.timestamps[0] <= uptime <= flight.timestamps[-1]:
        return invalid
    following = int(np.searchsorted(flight.timestamps, uptime))
    if flight.timestamps[following] != uptime and _gap_before(flight)[following]:
        return None, 'Recorded incident uptime falls inside a telemetry gap; the fault sample is unavailable.'
    return (uptime - float(flight.timestamps[0]),
            flight.metadata.get('incident_uptime_basis', 'Explicit incident controller uptime in recording metadata.'))


def _activations(flight, flag):
    """Samples where a flag goes from 0 to 1 without a gap in between."""
    return np.flatnonzero(np.r_[False, (flag[:-1] == 0) & (flag[1:] == 1)] & ~_gap_before(flight))


def _gap_before(flight):
    gaps = np.r_[False, np.diff(flight.time) > flight.gap_threshold]
    return gaps if flight.break_before is None else gaps | flight.break_before


def anchor_to_log(flight, burst, incident, *, controller_clock):
    """The flight with the logged fault uptime as its marker, when both files unquestionably share one clock.

    Otherwise the flight unchanged; ``incident`` then says why the log could not locate the fault.
    """
    if find_marker(flight) != (None, NO_MARKER):
        return flight
    uptimes = {parse_uptime(event['uptime']) for event in burst}
    uptime = next(iter(uptimes))
    serial = serial_of(flight.metadata)
    stamps = [parse_time(event['time']) for event in burst]
    if not serial or any(event['serial'] != serial for event in burst):
        problem = ('Logged uptime was not used to locate the fault because both sources do not carry the same '
                   'nonempty robot serial.')
    elif not controller_clock and any(stamp is None or stamp.tzinfo is None for stamp in stamps):
        problem = 'Logged uptime was not used to locate the fault because the log wall-clock timezone is unconfirmed.'
    elif len(uptimes) != 1 or uptime is None:
        problem = ('Logged uptime is missing, unrecognized or differs between entries in this burst; '
                   'no single sample marker was chosen.')
    elif not flight.sample_count or not flight.timestamps[0] <= uptime <= flight.timestamps[-1]:
        problem = ("Logged fault uptime is outside this recording's controller-uptime span; a boot or clock mismatch "
                   'is possible, so no marker was inferred.')
    else:
        clock = 'controller wall-clock' if controller_clock else 'zoned wall-clock'
        basis = (f'Explicit fault uptime from the log, after a unique {clock} match, equal robot serial, '
                 'one non-conflicting log session and an uptime inside the recording. This locates the logged event, '
                 'not a proven initiating cause.')
        incident.provenance.append(f'Fault marker: logged controller uptime {burst[0]["uptime"]} from '
                                   f'{burst[0]["provenance"][0]}')
        return replace(flight, metadata={**flight.metadata, 'incident_uptime': str(uptime),
                                         'incident_uptime_basis': basis})
    incident.missing_evidence.append(problem)
    return flight
