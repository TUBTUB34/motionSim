"""What the screen says about a recording. Descriptions of recorded values: never a cause, a limit or a verdict."""
import numpy as np

from armchair.domain.playback import script_line_at
from armchair.domain.recording_stats import protective_stops, state_changes
from armchair.domain.robots import JOINTS

METRICS = ('position', 'velocity', 'acceleration', 'current', 'torque', 'temperature', 'voltage', 'control_mode')
METRIC_LABELS = {metric: metric.replace('_', ' ').title() for metric in METRICS}
UNITS = {'position': 'rad', 'velocity': 'rad/s', 'acceleration': 'rad/s²', 'current': 'A',
         'torque': 'Nm', 'temperature': '°C', 'voltage': 'V', 'control_mode': 'code'}
DEGREE_UNITS = {'position': '°', 'velocity': '°/s', 'acceleration': '°/s²'}
ALL_READINGS = 'All readings'
SERIES = {'Actual + target': (False, True), 'Actual': (False,), 'Target': (True,)}
EVIDENCE_WINDOW = .25
DETAILS = (('program', 'Program'), ('serial', 'Serial'), ('software_version', 'Software'),
           ('incident_time', 'Incident'), ('reporting_time', 'Reported'), ('recorded_at', 'Recorded'),
           ('robot_address', 'Robot address'),
           ('report_type', 'Type'), ('payload_kg', 'Payload [kg]'), ('notes', 'Notes'))


def metric_unit(metric, degrees=False):
    return DEGREE_UNITS.get(metric, UNITS[metric]) if degrees else UNITS[metric]


def chosen_metrics(focus):
    """The metrics behind a chart tab: one, or all of them."""
    return METRICS if focus == ALL_READINGS else (focus.lower().replace(' ', '_'),)


def series_label(report, metric, joint, target=False):
    if target:
        return 'Target'
    if metric == 'acceleration' and report.source_header(metric, joint) is None:
        return 'Actual (derived dV/dt)'
    if metric == 'torque' and (report.source_header(metric, joint) or '').startswith('Actual current as torque'):
        return 'Actual (controller current as torque)'
    return 'Actual'


def day_text(moment):
    return f'{moment:%A} {moment.day} {moment:%B %Y}'


def moment_text(moment):
    return f'{moment.day} {moment:%b %Y}, {moment:%H:%M:%S}'


def headline(report):
    metadata = report.metadata
    rate = metadata.get('sample_rate_hz')
    return ' · '.join(filter(None, (report.model or 'Unknown model', metadata.get('program'),
                                    f'{report.sample_count:,} samples', f'{report.duration:.3f} s',
                                    rate and f'{rate} Hz')))


def details(report):
    """Identity, mounting and source notes, one per line."""
    lines = [f'{caption}: {report.metadata[key]}' for key, caption in DETAILS if report.metadata.get(key)]
    installation = report.installation
    if installation and installation.mounting:
        base, tilt = np.degrees(installation.mounting)
        lines.append(f'Mounting: base {base:.1f}°, tilt {tilt:.1f}° ({installation.mounting_source})')
    else:
        lines.append('Mounting: not recorded; shown upright')
    return '\n'.join(lines + ([''] if report.warnings else []) + list(report.warnings))


def nearest_sample(report, elapsed):
    index = min(int(np.searchsorted(report.time, elapsed)), report.sample_count - 1)
    if index and abs(report.time[index - 1] - elapsed) < abs(report.time[index] - elapsed):
        index -= 1
    return max(index, 0)


def charted_reading(report, index, joints, focus, *, comparing=False, series='Actual + target'):
    """The charted values at one recorded sample, each with its unit and source."""
    targets = SERIES[series] if comparing else (False, True)
    lines = ['Charted reading at this sample' + (f' · {series}' if comparing else '')]
    for joint in joints:
        for metric in chosen_metrics(focus):
            values = []
            for target in targets:
                # Temperature, voltage and mode have no target; one joint is not cluttered with that fact.
                if (target and not comparing and metric in ('temperature', 'voltage', 'control_mode')
                        and report.source_header(metric, joint, True) is None):
                    continue
                source = series_label(report, metric, joint, target)
                if comparing and len(targets) == 1:
                    source = 'Derived' if 'derived' in source else ''
                value = report.series(metric, joint, target)[index]
                values.append((f'{source}: ' if source else '')
                              + (f'{value:.4g} {UNITS[metric]}' if np.isfinite(value) else 'unavailable'))
            lines.append(f'{JOINTS[joint] if comparing else METRIC_LABELS[metric]} — ' + ', '.join(values))
    return '\n'.join(lines)


def joint_values(report, index, degrees=False):
    """(actual position, target position, speed, current) for each joint; a dash where nothing was recorded."""
    rows = []
    for joint in range(6):
        row = []
        for metric, target in (('position', False), ('position', True), ('velocity', False), ('current', False)):
            value = report.series(metric, joint, target)[index]
            if degrees and metric in DEGREE_UNITS:
                value = np.degrees(value)
            row.append(f'{value:.4g}' if np.isfinite(value) else '—')
        rows.append(tuple(row))
    return rows


def recorded_events(report):
    """(elapsed, label, is a protective stop): the stops first, then every other recorded state change."""
    events = [(first, f'Protective stop · {first:.3f} s', True) for first, _last in protective_stops(report)]
    return events + [(change.elapsed, f'{change.field} → {change.label} · {change.elapsed:.3f} s', False)
                     for change in state_changes(report) if change.previous is not None
                     and not (change.field == 'Safety mode' and change.value == 3)]


def stop_evidence(report, elapsed):
    """Recorded values around a protective stop."""
    window = np.abs(report.time - elapsed) <= EVIDENCE_WINDOW
    lines = [f'Safety mode became Protective stop at {elapsed:.3f} s '
             f'(controller time {report.timestamps[0] + elapsed:.3f} s).']
    number, program = script_line_at(report, elapsed), report.metadata.get('program')
    if number is not None or program:
        lines.append(' · '.join(filter(None, (number is not None and f'Script line {number}',
                                              program and f'Program {program}'))))
    for metric, caption, unit in (('current', 'Highest current', 'A'), ('velocity', 'Highest speed', 'rad/s')):
        peaks = []
        for joint in range(6):
            values = np.where(window, np.abs(report.series(metric, joint)), np.nan)
            if np.isfinite(values).any():
                peaks.append((float(np.nanmax(values)), joint, int(np.nanargmax(values))))
        if peaks:
            _size, joint, index = max(peaks)
            lines.append(f'{caption} within ±{EVIDENCE_WINDOW} s: {JOINTS[joint]} '
                         f'{report.series(metric, joint)[index]:.3g} {unit} at {report.time[index]:.3f} s')
    lines.append('Recorded values around the stop; they do not establish its cause.')
    return '\n'.join(lines)
