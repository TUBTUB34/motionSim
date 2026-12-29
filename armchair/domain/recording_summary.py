"""The facts a flight report states: identity, plain findings and what the recorded script contains.

Everything is read from the recording. A fact that was not recorded is left out, never filled in.
"""
from dataclasses import dataclass
import re

import numpy as np

from armchair.domain.playback import script_line_at
from armchair.domain.recording_stats import recording_overview, state_changes

DEGREES = 180 / np.pi
CALL = re.compile(r'^\s*(movej|movel|movep|set_payload|set_target_payload|set_tcp)\s*\((.*)\)\s*(?:#.*)?$')
SOURCE = re.compile(r'^\s*#\s*Source:\s*(.+)$')
SHOWN_CHANGES = 9


@dataclass(frozen=True)
class ProgramFacts:
    line_count: int
    calls: tuple   # (line number, function, arguments)
    urcaps: tuple  # (line number, source)

    def named(self, *names):
        return tuple(call for call in self.calls if call[1] in names)


def program_facts(script):
    """Count actual call statements, excluding comments and PolyScope label strings."""
    lines = script.splitlines()
    calls = tuple((number, match[1], match[2]) for number, line in enumerate(lines, 1) if (match := CALL.match(line)))
    urcaps = tuple((number, match[1]) for number, line in enumerate(lines, 1) if (match := SOURCE.match(line)))
    return ProgramFacts(len(lines), calls, urcaps)


def number(value, decimals):
    """Grouped digits with a real minus sign, and no negative zero."""
    text = f'{value:,.{decimals}f}'
    if float(text.replace(',', '')) == 0:
        text = text.lstrip('-')
    return text.replace('-', '−')


def plural(count, noun):
    return f'{count:,} {noun}' + ('' if count == 1 else 's')


def _vector(text):
    """Shorten a recorded numeric vector for reading; anything else is shown as recorded."""
    try:
        values = [float(part) for part in text.strip().lstrip('p').strip('[]').split(',')]
    except ValueError:
        return text
    return '[' + ', '.join(f'{value:.4g}' for value in values).replace('-', '−') + ']'


def torque_basis(report, joint):
    """What the reported torque is when it is not a recorded actual torque; '' when it is."""
    header = report.source_header('torque', joint)
    if header is None:
        return 'target'
    return 'controller current as torque' if header.startswith('Actual current as torque') else ''


def _joined(*parts):
    return ' · '.join(filter(None, parts))


def identity(report):
    """(label, value) rows; anything the file does not state is left out."""
    meta = report.metadata
    kind = meta.get('report_type', '')
    length = f'{plural(report.sample_count, "sample")} over {report.duration:.3f} s'
    if meta.get('sample_rate_hz'):
        length += f" at {meta['sample_rate_hz']} Hz"
    rows = [('Recording', report.name),
            ('Recording type', kind.replace('_', ' ').capitalize() if kind.isupper() else kind),
            ('Recorded', meta.get('recorded_at', '').replace('T', ' ')),
            ('Program', _joined(meta.get('program'),
                                meta.get('program_state') and f"state when reported: {meta['program_state']}",
                                meta.get('installation') and f"installation: {meta['installation']}")),
            ('Robot', _joined(report.model, meta.get('serial') and f"serial {meta['serial']}",
                              meta.get('robot_address') and f"address {meta['robot_address']}")),
            ('Controller software', meta.get('software_version', '')),
            ('Incident time', meta.get('incident_time') and meta['incident_time'] + ' (controller clock)'),
            ('Recording length', length),
            ('Time axis', f'Seconds from the first sample (controller uptime {report.timestamps[0]:.3f} s)'),
            ('Payload', _payload(report)),
            ('TCP offset', meta.get('tcp_offset')
             and _vector(meta['tcp_offset']) + ' (x, y, z in m; rotation vector in rad)'),
            ('Notes', meta.get('notes', ''))]
    return [(label, value) for label, value in rows if value]


def _payload(report):
    meta = report.metadata
    parts = [meta['payload_kg'] + ' kg in the report summary'] if meta.get('payload_kg') else []
    mass = report.columns.get('Payload mass [kg]')
    mass = mass[np.isfinite(mass)] if mass is not None else ()
    if len(mass):
        low, high = float(mass.min()), float(mass.max())
        parts.append(f'active setting {low:.2f} kg throughout the recording' if low == high
                     else f'active setting between {low:.2f} and {high:.2f} kg during the recording')
    if meta.get('center_of_gravity'):
        parts.append(f"centre of gravity {_vector(meta['center_of_gravity'])} m")
    return '; '.join(parts).capitalize()


def findings(report, statistics):
    """Plain statements of recorded facts; nothing is interpreted as a cause."""
    overview = recording_overview(report)
    return [_stops(report, overview['protective_stops']), *_states(report), *_peaks(statistics),
            *_whole_robot(overview)]


def _stops(report, stops):
    if 'Safety mode' not in report.columns:
        return 'Safety mode is not recorded, so protective stops cannot be identified from this file.'
    if not stops:
        return 'No protective stop is recorded.'
    spans = []
    for start, end in stops:
        span = (f'from {start:.2f} s to the end of the recording' if end >= report.duration
                else f'from {start:.2f} s to {end:.2f} s')
        line = script_line_at(report, start)
        spans.append(span + (f' (recorded script line {line} when it began)' if line else ''))
    lead = 'A protective stop is recorded ' if len(stops) == 1 else f'{len(stops)} protective stops are recorded: '
    return lead + '; '.join(spans) + '.'


def _states(report):
    changes = state_changes(report)
    for field in dict.fromkeys(change.field for change in changes):
        steps = [change for change in changes if change.field == field]
        if len(steps) == 1:
            yield f'{field}: {steps[0].label} for the whole recording.'
            continue
        text = ' → '.join(f'{step.label} at ' + (f'{step.elapsed:.2f} s' if step.elapsed else 'the start')
                          for step in steps[:SHOWN_CHANGES])
        more = len(steps) - SHOWN_CHANGES
        yield f'{field}: {text}' + (f', then {more} further changes.' if more > 0 else '.')


def _peaks(statistics):
    for label, attribute, unit, factor, decimals in (
            ('Highest joint speed', 'peak_velocity', ' °/s', DEGREES, 1),
            ('Highest joint current', 'peak_current', ' A', 1., 2),
            ('Largest tracking error (actual minus target position)', 'peak_tracking_error', '°', DEGREES, 3)):
        peaks = [(row.joint, getattr(row, attribute)) for row in statistics if getattr(row, attribute)]
        if peaks:
            joint, peak = max(peaks, key=lambda item: abs(item[1].value))
            yield f'{label}: {joint}, {number(peak.value * factor, decimals)}{unit} at {peak.elapsed:.2f} s.'


def _whole_robot(overview):
    scaling = overview['min_speed_scaling']
    if scaling:
        yield ('Speed scaling is 100 % for the whole recording.' if scaling.value >= 1 else
               f'Lowest speed scaling: {scaling.value * 100:.0f} % at {scaling.elapsed:.2f} s.')
    parts = [] if overview['tcp_path_m'] is None else [f"TCP path length {overview['tcp_path_m']:.2f} m"]
    for key, label, unit in (('peak_tcp_speed', 'highest TCP speed', 'm/s'),
                             ('peak_arm_current', 'highest arm current', 'A'),
                             ('min_main_voltage', 'lowest main voltage', 'V')):
        if overview[key]:
            parts.append(f'{label} {overview[key].value:.2f} {unit} at {overview[key].elapsed:.2f} s')
    if parts:
        text = '; '.join(parts) + '.'
        yield text[0].upper() + text[1:]
