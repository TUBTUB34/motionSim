"""What a recording shows about an incident: peaks, tracking errors, current bounds, gaps and program lines.

Every sentence states a measurement and its limits. Peaks are never compared with invented model limits.
"""
from dataclasses import dataclass, replace

import numpy as np

from armchair.domain.incidents import ChartEvidence, JointEvidence, ProgramEvidence, unique
from armchair.domain.matching import find_marker
from armchair.domain.robots import JOINTS

SECONDS_BEFORE, SECONDS_AFTER = 2.0, 1.0  # the window around a located fault
LINE_HEADERS = ('Script control line', 'Script line', 'Script line number', 'Script line number [line]')
SETTINGS = (('program', 'Program'), ('installation', 'Installation'), ('payload_kg', 'Configured payload (kg)'),
            ('center_of_gravity', 'Configured center of gravity (m)'), ('tcp_offset', 'TCP offset (m, rad)'),
            ('software_version', 'Controller software'))


@dataclass(frozen=True)
class Window:
    """The samples under review: around the marker, or the whole recording when none is established."""
    marker: float | None
    reason: str
    start: float
    end: float
    mask: np.ndarray
    has_gaps: bool

    @property
    def scope(self):
        return 'Recording-level' if self.marker is None else 'Incident window'


def _window(flight):
    marker, reason = find_marker(flight)
    start, end = ((0., flight.duration) if marker is None else
                  (max(0., marker - SECONDS_BEFORE), min(flight.duration, marker + SECONDS_AFTER)))
    mask = (flight.time >= start) & (flight.time <= end)
    gaps = np.r_[False, np.diff(flight.time) > flight.gap_threshold]
    if flight.break_before is not None:
        gaps |= flight.break_before
    return Window(marker, reason, start, end, mask, bool((gaps & mask).any()))


def _peak(values, mask):
    values = values[mask & np.isfinite(values)]
    return float(np.max(np.abs(values))) if len(values) else None


def measure(flight, incident):
    """Add what ``flight`` shows to ``incident``."""
    flight = replace(flight, _derived={})  # derived channels are temporary, not kept on every retained recording
    window = _window(flight)
    _describe_window(flight, window, incident)
    joints = [_JointReview(flight, window, index, incident) for index in range(len(JOINTS))]
    syntheses = [text for joint in joints for text in joint.syntheses]
    tracking = [(joint.tracking_peak, joint.name) for joint in joints if joint.tracking_peak is not None]
    if len(tracking) > 1:
        value, name = max(tracking)
        syntheses.insert(0, f'Among {len(tracking)} joints with paired velocity channels, {name} has the largest '
                            f'absolute velocity tracking mismatch ({value:.4g} rad/s) in this {window.scope.lower()}. '
                            f'Use that location to focus trace review; this comparison is not normalized to each '
                            f'joint\'s limits and does not identify a failed joint.')
    incident.observations[1:1] = syntheses
    if not any(joint.parts for joint in joints):
        incident.missing_evidence.append('No usable joint motion/current channels are present; telemetry cannot '
                                         'corroborate a mechanical explanation.')
    incident.counterevidence += [
        'Velocity, acceleration and current peaks are observations, not proof of a model-specific safety-limit '
        'violation. Current residuals are not calibrated contact force.',
        'Deceleration and tracking changes at or after a protective stop may be consequences of the stop, rather than '
        'its initiating cause.']
    if window.has_gaps:
        incident.missing_evidence.append('The analyzed window contains data gaps or discarded rows; derivative '
                                         'calculations do not bridge those breaks and the transient may be '
                                         'incompletely captured.')
    incident.observations += [f'{label}: {flight.metadata[key]}.' for key, label in SETTINGS
                              if flight.metadata.get(key)]
    _review_program(flight, window, incident)
    incident.missing_evidence.extend(flight.warnings)
    if not any(flight.source_header(bound, index) for index in range(6)
               for bound in ('current_upper', 'current_lower')):
        incident.missing_evidence.append('No recorded current envelope is available; no current-limit exceedance is '
                                         'asserted.')


def _describe_window(flight, window, incident):
    incident.window_reason = window.reason
    incident.charts.append(ChartEvidence(str(flight.path), flight.name, window.marker, window.start, window.end,
                                         window.scope))
    incident.observations.append(f'{window.scope} evidence from {flight.name}: elapsed '
                                 f'{window.start:.3f}–{window.end:.3f} s, {int(window.mask.sum())} samples. '
                                 f'{window.reason}')
    if window.marker is None:
        incident.missing_evidence.append('An exact fault sample is not established; recording peaks cannot be '
                                         'attributed to the instant of the stop.')
    else:
        incident.confidence = 'Located in recording; cause unconfirmed'


class _JointReview:
    """One joint in the window. Adds its findings to the incident and keeps what is compared across joints."""

    def __init__(self, flight, window, index, incident):
        self.flight, self.window, self.index, self.incident = flight, window, index, incident
        self.name = JOINTS[index]
        self.parts = []
        self.syntheses = []
        self.evidence = JointEvidence(self.name, flight.name, window.scope, int(window.mask.sum()),
                                      has_gaps=window.has_gaps)
        self._record_peaks()
        outside = self._compare_with_bounds()
        tracking = np.abs(self._series('velocity') - self._series('velocity', target=True))
        self.tracking_peak = _peak(tracking, window.mask)
        self._relate_excursions(outside, tracking)
        if window.marker is not None:
            self._compare_across_marker()
        if self.parts:
            incident.observations.append(f'{self.name}: ' + '; '.join(self.parts) + '.')

    def _series(self, metric, target=False):
        return self.flight.series(metric, self.index, target=target)

    def _record_peaks(self):
        for metric in ('position', 'velocity', 'acceleration', 'current', 'temperature'):
            value = _peak(self._series(metric), self.window.mask) if self.flight.source_header(metric,
                                                                                               self.index) else None
            if value is not None:
                self.evidence.channels.append(metric)
                self.evidence.metrics['peak_' + metric] = value
        for metric, unit in (('velocity', 'rad/s'), ('acceleration', 'rad/s²')):
            value = _peak(self._series(metric), self.window.mask)
            if value is not None:
                kind = 'derived ' if metric == 'acceleration' and not self.flight.source_header(metric,
                                                                                                self.index) else ''
                self.parts.append(f'peak |{kind}{metric}| {value:.4g} {unit}')
        for metric, unit, label, key in (('position', 'rad', 'position tracking error', 'position_tracking_error'),
                                         ('velocity', 'rad/s', 'velocity tracking error', 'velocity_tracking_error'),
                                         ('current', 'A', 'actual−target current residual', 'current_residual')):
            value = _peak(self._series(metric) - self._series(metric, target=True), self.window.mask)
            if value is not None:
                self.parts.append(f'peak |{label}| {value:.4g} {unit}')
                self.evidence.metrics[key] = value

    def _compare_with_bounds(self):
        """Mask of the samples whose current is outside a recorded bound."""
        mask, scope, name = self.window.mask, self.window.scope.lower(), self.name
        current, upper, lower = self._series('current'), self._series('current_upper'), self._series('current_lower')
        inverted = np.isfinite(upper) & np.isfinite(lower) & (lower > upper)
        if (inverted & mask).any():
            self.incident.missing_evidence.append(f'{name}: inverted recorded current envelopes were excluded from '
                                                  f'comparisons.')
        usable = mask & np.isfinite(current) & ~inverted
        has_upper, has_lower = usable & np.isfinite(upper), usable & np.isfinite(lower)
        comparable, both = has_upper | has_lower, has_upper & has_lower
        outside = (has_upper & (current > upper)) | (has_lower & (current < lower))
        self.evidence.current_comparable_samples = int(comparable.sum())
        self.evidence.current_both_bound_samples = int(both.sum())
        self.evidence.current_excursion_samples = int(outside.sum())
        if self.evidence.channels:
            self.incident.joint_evidence.append(self.evidence)
        if not comparable.any():
            return outside
        label = 'recorded envelope' if np.array_equal(both, comparable) else (
            'recorded current bound(s) (one-sided where only one bound is available)')
        self.parts.append(f'current outside {label} at {int(outside.sum())}/{int(comparable.sum())} comparable samples')
        if outside.any():
            self.incident.hypotheses.append(f'{name} current exceeds the {label} in the {scope}; investigate '
                                            f'load/contact and configuration, without inferring a failed joint from '
                                            f'current alone.')
            self.incident.actions.insert(0, f"Prioritize {name}'s load and clearance review against the recorded "
                                            f"current-bound excursion: verify tool/workpiece mass and center of "
                                            f"gravity, then inspect the corresponding motion stage and external "
                                            f"contact/cabling.")
        elif both.any():
            self.syntheses.append(f'{name} current stays within the recorded lower/upper envelope at all '
                                  f'{int(both.sum())} comparable samples in this {scope}. This does not rule out '
                                  f'contact or unrecorded transients.')
        return outside

    def _relate_excursions(self, outside, tracking):
        """Current excursions at the same samples as high tracking error. The reference is the recording itself."""
        marker = self.window.marker
        tracked = self.window.mask & np.isfinite(tracking)
        baseline = tracked if marker is None else tracked & (self.flight.time < marker)
        if baseline.sum() < 3 or tracked.sum() < 5 or not outside.any():
            return
        usual = float(np.percentile(tracking[baseline], 75 if marker is None else 95))
        together = int((outside & tracked & (tracking > usual)).sum())
        if together:
            reference = "recording's 75th percentile" if marker is None else 'pre-marker 95th percentile'
            self.syntheses.append(f'{self.name}: current-bound excursions coincide with velocity tracking error above '
                                  f'the {reference} ({usual:.4g} rad/s) at {together} samples. This links the '
                                  f'load/current and tracking observations in time; the comparison is descriptive, '
                                  f'not a UR fault threshold or proof of contact.')
            self.incident.actions.insert(0, f"Inspect {self.name}'s motion and load state where the current excursion "
                                            f"and tracking mismatch coincide, before considering a component "
                                            f"explanation.")

    def _compare_across_marker(self):
        velocity = self._series('velocity')
        valid = self.window.mask & np.isfinite(velocity)
        before = np.abs(velocity[valid & (self.flight.time < self.window.marker)])
        after = np.abs(velocity[valid & (self.flight.time >= self.window.marker)])
        if len(before) and len(after):
            self.parts.append(f'pre/post peak |velocity| {before.max():.4g}/{after.max():.4g} rad/s')
        if len(before) < 3 or len(after) < 3:
            return
        usual, stopped = float(np.median(before)), float(np.median(after))
        if usual > 0 and stopped < usual * .5:
            self.syntheses.append(f'{self.name} median absolute speed falls from {usual:.4g} to {stopped:.4g} rad/s '
                                  f'across the recorded marker. That reduction is consistent with stopping behavior; '
                                  f'it does not identify what initiated the stop.')


def _review_program(flight, window, incident):
    program = ProgramEvidence(flight.metadata.get('program', ''), flight.metadata.get('installation', ''), flight.name,
                              window.scope)
    incident.program_evidence.append(program)
    header = next((name for name in LINE_HEADERS if name in flight.columns), None)
    if header is None:
        incident.missing_evidence.append('Executed script-line channel is missing; source script text alone does not '
                                         'establish which command caused a stop.')
        return
    recorded = flight.columns[header]
    executed = unique(int(value) for value in recorded[window.mask] if _is_line(value))
    program.script_lines = sorted(executed)
    if not executed:
        return
    incident.observations.append(f'Script lines observed in this {window.scope.lower()}: '
                                 + ', '.join(map(str, executed[:20]))
                                 + (' (additional lines omitted).' if len(executed) > 20 else '.'))
    if window.marker is None:
        return
    line = recorded[int(np.argmin(np.abs(flight.time - window.marker)))]
    script = flight.script.splitlines()
    if _is_line(line):
        program.marker_line = int(line)
        if line <= len(script):
            incident.observations.append(f'Recorded script line {int(line)} near marker: '
                                         f'{script[int(line) - 1].strip()[:400]}')


def _is_line(value):
    return bool(np.isfinite(value)) and value > 0 and value == int(value)
