"""Arm health from analysed incidents: rated findings, the joint dashboard, hot spots and recommendations.

A finding groups the logged fault bursts that share an event class and a joint, so a recurring warning is reported
once with its count, dates and trend. The rules are in event_classes.METHOD.
"""
from collections import Counter
from dataclasses import dataclass, field

from armchair.domain.event_classes import (CLASSES, RELATED_PROGRAM_CHECKS, SEVERITIES, STATUS_BY_SEVERITY, code_family,
                                           event_class, trend)
from armchair.domain.incidents import unique
from armchair.domain.matching import parse_time
from armchair.domain.program_findings import line_ranges
from armchair.domain.robots import JOINTS

UR_DOCUMENTED = 'UR documented recommendation'
INFERENCE = 'Engineering best practice / inference'
NO_RECORDING = 'Not identified (no recording)'
UNINTERPRETED = 'Uninterpreted controller codes'
CONTROLLER_CLASSES = ('Blend / waypoint', 'Safety limit proximity')  # they describe the application, not a joint
MAX_HOT_SPOTS, MAX_TIMELINE = 10, 18
METRICS = (('peak_velocity', 'Speed {:.2f} rad/s', 1), ('position_tracking_error', 'Tracking {:.1f} mrad', 1000),
           ('current_residual', 'Current Δ {:.2f} A', 1), ('peak_temperature', 'Temp {:.1f} °C', 1))


def local_time(text):
    """The wall time without its zone, so that zoned and unzoned records share one timeline."""
    stamp = parse_time(text)
    return stamp.replace(tzinfo=None) if stamp is not None else None


def period(first, last):
    if first is None:
        return 'date unknown'
    first, last = first.strftime('%Y-%m-%d'), last.strftime('%Y-%m-%d')
    return first if first == last else f'{first} to {last}'


@dataclass
class Finding:
    id: str = ''
    severity: str = 'Info'
    category: str = ''
    joint: str = ''
    count: int = 0
    first: object = None
    last: object = None
    trend: str = 'Too few'
    trend_counts: tuple = (0, 0)
    codes: list[str] = field(default_factory=list)
    locations: Counter = field(default_factory=Counter)
    recordings: list[str] = field(default_factory=list)
    incident_ids: list[str] = field(default_factory=list)
    basis: str = UR_DOCUMENTED

    @property
    def title(self):
        return f'{self.category} · {self.joint}' if self.joint else self.category

    @property
    def where(self):
        """Program locations with counts; events without a recording are counted, not named."""
        parts = [f'{location} ×{count}' for location, count in self.locations.most_common() if location != NO_RECORDING]
        unplaced = self.locations[NO_RECORDING]
        if unplaced:
            parts.append(f'{unplaced} not placed' if parts else 'Not placed (no recording)')
        return ', '.join(parts) or '–'

    @property
    def period(self):
        return period(self.first, self.last)

    @property
    def trend_text(self):
        """The trend with the event counts of both halves, when there were enough events to compare."""
        return f'{self.trend} {self.trend_counts[0]}→{self.trend_counts[1]}' if any(self.trend_counts) else self.trend

    @property
    def what(self):
        if self.category == UNINTERPRETED:
            return f'{self.count} event(s) with codes {", ".join(self.codes)}, {self.period}.'
        if self.category == 'Payload / load model' and all(code.startswith('C162') for code in self.codes):
            # C162 is the controller's note on a stop, not a separate stop.
            return (f'In {self.count} logged stop(s) the controller named the payload or centre of gravity as a '
                    f'likely cause '
                    f'({", ".join(self.codes)}), {self.period}.')
        subject = f' on {self.joint}' if self.joint and self.joint != 'Controller' else ''
        return f'{self.count} {self.category.lower()} event(s){subject}, {self.period}.'

    @property
    def info(self):
        """The EventClass behind the finding, or None for uninterpreted codes."""
        return CLASSES.get(self.category)


@dataclass
class JointHealth:
    joint: str
    status: str = 'Not assessed'
    events: int = 0
    trend: str = '–'
    metrics: list[str] = field(default_factory=list)
    notes: str = ''


@dataclass
class HotSpot:
    rank: int
    location: str
    count: int
    types: str
    cause: str
    findings: list[str] = field(default_factory=list)
    program_refs: list[str] = field(default_factory=list)  # Program Check finding IDs of that program
    stop_lines: list[int] = field(default_factory=list)      # script lines at located fault samples
    recorded_lines: list[int] = field(default_factory=list)  # all lines its recordings ran

    @property
    def where(self):
        """The program with its script lines. Lines are called the stop's own only where the stop was located."""
        if self.stop_lines:
            return f'{self.location} · stopped at script lines {line_ranges(self.stop_lines)}'
        if self.recorded_lines:
            return f'{self.location} · stop line not known; script lines recorded: {line_ranges(self.recorded_lines)}'
        return self.location


@dataclass
class ArmHealth:
    overall: str = 'Not assessed'
    start: object = None
    end: object = None
    bursts: int = 0
    findings: list[Finding] = field(default_factory=list)
    joints: list[JointHealth] = field(default_factory=list)
    hot_spots: list[HotSpot] = field(default_factory=list)
    timeline: list[tuple[str, str, str, str]] = field(default_factory=list)
    monthly: dict[str, Counter] = field(default_factory=dict)  # 'YYYY-MM' -> events per class
    program: list[str] = field(default_factory=list)
    maintenance: list[str] = field(default_factory=list)
    application: list[str] = field(default_factory=list)
    data_needed: list[str] = field(default_factory=list)
    monitoring: list[str] = field(default_factory=list)
    matched_recordings: int = 0
    programs: list[str] = field(default_factory=list)
    program_checks: list[dict] = field(default_factory=list)

    def counts(self):
        counted = Counter(finding.severity for finding in self.findings)
        return [(name, counted[name]) for name in SEVERITIES]

    @property
    def period(self):
        return period(self.start, self.end)

    @property
    def recommendations(self):
        """(heading, texts) in the order of the report; empty when nothing was analysed."""
        groups = (('Program changes', self.program), ('Maintenance and hardware', self.maintenance),
                  ('Application and environment', self.application), ('Further data needed', self.data_needed),
                  ('Monitoring', self.monitoring))
        return [(heading, texts) for heading, texts in groups if texts]

    @property
    def concerns(self):
        """Joints whose findings ask for action."""
        return [row.joint for row in self.joints if row.status in ('Critical', 'Attention required')]


@dataclass(frozen=True)
class Burst:
    """A logged incident with what the grouping needs from it."""
    incident: object
    time: object
    location: str
    keys: tuple  # distinct (event class, joint) pairs

    @classmethod
    def of(cls, incident):
        joints_of = {}  # one code can stop several joints at once
        for joint, codes in incident.joint_codes.items():
            for code in codes:
                joints_of.setdefault(code, []).append(joint)
        classes = {code: event_class(code) for code in incident.codes}
        keys = unique((name, joint) for code, name in classes.items() if name
                      for joint in joints_of.get(code, ['Controller' if name in CONTROLLER_CLASSES else '']))
        programs = [evidence.program for evidence in incident.program_evidence if evidence.program]
        return cls(incident, local_time(incident.time), programs[0] if programs else NO_RECORDING, tuple(keys))


def build_arm_health(report, statuses):
    """``statuses`` maps a joint to its evidence status: one that the records cannot assess is never shown as Good."""
    bursts = [Burst.of(incident) for incident in report.incidents if incident.codes]
    times = [burst.time for burst in bursts if burst.time is not None]
    health = ArmHealth(bursts=len(bursts), start=min(times, default=None), end=max(times, default=None),
                       matched_recordings=sum(bool(burst.incident.flight_names) for burst in bursts),
                       program_checks=report.program_checks)
    for burst in bursts:
        month = burst.time.strftime('%Y-%m') if burst.time else 'Unknown'
        health.monthly.setdefault(month, Counter()).update(unique(name for name, _joint in burst.keys)
                                                           or ['Uninterpreted'])
    health.findings = _findings(bursts, health)
    health.joints = _joint_rows(report, health, bursts, statuses)
    present = {row.status for row in health.joints}
    health.overall = next((status for status in ('Critical', 'Attention required', 'Monitor', 'Good')
                           if status in present), 'Not assessed')
    health.programs = sorted({evidence.program for incident in report.incidents
                              for evidence in incident.program_evidence if evidence.program})
    health.hot_spots = _hot_spots(health, bursts)
    health.timeline = _timeline(health, bursts)
    _recommend(health, report)
    return health


def _findings(bursts, health):
    groups = {}
    for burst in bursts:
        for key in burst.keys:
            groups.setdefault(key, []).append(burst)
    findings = [_finding(name, joint, items, health) for (name, joint), items in groups.items()]
    unknown = _uninterpreted(bursts)
    if unknown:
        findings.append(unknown)
    findings.sort(key=lambda finding: (SEVERITIES.index(finding.severity), -finding.count, finding.category,
                                       JOINTS.index(finding.joint) if finding.joint in JOINTS else 9))
    for number, finding in enumerate(findings, 1):
        finding.id = f'F-{number:02d}'
    return findings


def _finding(name, joint, bursts, health):
    times = sorted(burst.time for burst in bursts if burst.time is not None)
    info = CLASSES[name]
    direction, *halves = trend(times, health.start, health.end)
    finding = Finding(category=name, joint=joint, count=len(bursts), trend=direction, trend_counts=tuple(halves),
                      severity=info.recurring_severity if len(bursts) > 1 else info.severity,
                      first=times[0] if times else None, last=times[-1] if times else None,
                      codes=sorted({code for burst in bursts for code in burst.incident.codes
                                    if event_class(code) == name}),
                      locations=Counter(burst.location for burst in bursts),
                      recordings=unique(flight for burst in bursts for flight in burst.incident.flight_names),
                      incident_ids=[burst.incident.id for burst in bursts])
    if direction == 'Rising' and finding.severity in ('Low', 'Medium'):
        finding.basis = INFERENCE  # raised because of its trend, not by a documented rule
        finding.severity = SEVERITIES[SEVERITIES.index(finding.severity) - 1]
    return finding


def _uninterpreted(bursts):
    """All codes without a documented meaning in one finding: counted by family, never explained."""
    families, affected = Counter(), []
    for burst in bursts:
        unknown = unique(code_family(code) for code in burst.incident.codes if not event_class(code))
        families.update(unknown)
        if unknown:
            affected.append(burst)
    if not affected:
        return None
    times = [burst.time for burst in affected if burst.time is not None]
    ranked = sorted(sorted(families.items()), key=lambda item: -item[1])
    return Finding(category=UNINTERPRETED, count=len(affected), first=min(times, default=None),
                   last=max(times, default=None),
                   codes=[f'{family} ×{count}' for family, count in ranked],
                   incident_ids=[burst.incident.id for burst in affected], basis=INFERENCE, trend='–')


def _joint_rows(report, health, bursts, statuses):
    metrics = _largest_metrics(report.incidents)
    has_logs = bool(report.log_source_count)
    rows = []
    for joint in JOINTS:
        row = JointHealth(joint, metrics=metrics.get(joint, []))
        own = [finding for finding in health.findings if finding.joint == joint]
        if own:
            involved = {incident_id for finding in own for incident_id in finding.incident_ids}
            kinds = Counter()
            for finding in own:
                kinds[finding.category] += finding.count
            row.events = len(involved)
            row.trend = trend([burst.time for burst in bursts if burst.incident.id in involved], health.start,
                              health.end)[0]
            row.status = STATUS_BY_SEVERITY[min((finding.severity for finding in own), key=SEVERITIES.index)]
            row.notes = ', '.join(f'{name.lower()} ×{count}' for name, count in kinds.most_common())
        elif statuses.get(joint) in ('Limited evidence', 'Not assessed'):
            row.status = statuses[joint]
            row.notes = ('No joint warnings logged; the records are too limited to assess it.' if has_logs else
                         'No logs or measurements for this joint.')
        elif statuses.get(joint) == 'Monitor':
            row.status = 'Monitor'
            row.notes = 'Recorded current crossed the recorded bounds; no logged joint warning.'
        else:
            row.status = 'Good' if has_logs else 'Not assessed'
            row.notes = 'No joint warnings in the logged period.' if has_logs else 'No logs for this joint.'
        rows.append(row)
    return rows


def _largest_metrics(incidents):
    """The largest recorded values per joint across the reviewed recordings, as text."""
    largest = {}
    for incident in incidents:
        for evidence in incident.joint_evidence:
            values = largest.setdefault(evidence.joint, {})
            for name, value in evidence.metrics.items():
                values[name] = max(values.get(name, value), value)
    return {joint: [text.format(values[name] * factor) for name, text, factor in METRICS if name in values]
            for joint, values in largest.items()}


def _hot_spots(health, bursts):
    """The program locations behind the classified findings, worst and most frequent first."""
    by_id = {burst.incident.id: burst for burst in bursts}
    spots = {}
    for finding in health.findings:  # already in order of severity, so a spot's first finding is its worst
        for location, count in finding.locations.items():
            spot = spots.setdefault((location, finding.category),
                                    dict(severity=SEVERITIES.index(finding.severity), count=0, joints=Counter(),
                                         findings=[]))
            spot['count'] += count
            spot['findings'].append(finding)
            if finding.joint:
                spot['joints'][finding.joint] += count
    ranked = sorted(spots.items(), key=lambda item: (item[1]['severity'], -item[1]['count']))[:MAX_HOT_SPOTS]
    result = []
    for rank, ((location, name), spot) in enumerate(ranked, 1):
        involved = [by_id[incident_id] for finding in spot['findings'] for incident_id in finding.incident_ids]
        evidence = [item for burst in involved if burst.location == location
                    for item in burst.incident.program_evidence]
        joints = ', '.join(f'{joint} {count}' for joint, count in spot['joints'].most_common())
        note = 'controller note on the stops' if name == 'Payload / load model' else ''
        related = RELATED_PROGRAM_CHECKS.get(name, ())
        result.append(HotSpot(
            rank, location, spot['count'], f'{name} ({joints or note})' if joints or note else name,
            CLASSES[name].cause, [finding.id for finding in spot['findings']],
            [found['id'] for check in health.program_checks if check['program'] == location
             for found in check['findings'] if found['category'] in related],
            sorted({item.marker_line for item in evidence if item.marker_line}),
            sorted({line for item in evidence for line in item.script_lines})))
    return result


def _timeline(health, bursts):
    """Recorded incidents, and the first and latest occurrence of each Critical or High finding."""
    by_id = {burst.incident.id: burst for burst in bursts}
    rows = {}
    for finding in health.findings:
        if finding.severity in ('Critical', 'High'):
            what = finding.category.lower() + (f' on {finding.joint}' if finding.joint else '')
            for label, incident_id in (('First', finding.incident_ids[0]), ('Latest', finding.incident_ids[-1])):
                rows.setdefault(incident_id, (f'{label} {what}', finding.id))
    for incident_id, burst in by_id.items():
        if burst.incident.flight_names:
            rows[incident_id] = ('Flight recording captured',
                                 ', '.join(finding.id for finding in health.findings
                                           if incident_id in finding.incident_ids))
    dated = sorted(rows, key=lambda incident_id: (by_id[incident_id].time is None, by_id[incident_id].time or 0))
    return [_timeline_row(by_id[incident_id], *rows[incident_id]) for incident_id in dated[-MAX_TIMELINE:]]


def _timeline_row(burst, what, finding_ids):
    incident = burst.incident
    joints = ', '.join(joint for joint in incident.joints if joint != 'Unknown') or 'Controller'
    detail = f'{", ".join(incident.codes[:4])}{" …" if len(incident.codes) > 4 else ""} · {joints}'
    if burst.location != NO_RECORDING:
        detail += f' · {burst.location}'
    when = burst.time.strftime('%Y-%m-%d %H:%M:%S') if burst.time else incident.time or 'Unknown'
    return when, what, detail, finding_ids


def _recommend(health, report):
    by_class = {}
    for finding in health.findings:
        if finding.info and finding.severity in ('Critical', 'High', 'Medium'):
            by_class.setdefault(finding.category, []).append(finding)
    for name, findings in by_class.items():
        joints = ', '.join(finding.joint for finding in findings if finding.joint and finding.joint != 'Controller')
        subject = name + (f' ({joints})' if joints else '')
        ids = ', '.join(finding.id for finding in findings)
        info = CLASSES[name]
        for target, advice in ((health.program, info.program), (health.maintenance, info.hardware),
                               (health.application, info.application)):
            if advice:
                target.append(f'{subject}: {advice} [{ids}]')
    related = {category for name in by_class for category in RELATED_PROGRAM_CHECKS.get(name, ())}
    for check in health.program_checks:
        hits = [found for found in check['findings'] if found['category'] in related]
        if hits:
            health.program.insert(0, f'Program Check of {check["program"]} (saved in {check["recording"]}) found '
                                     + '; '.join(f'{found["id"]} {found["category"].lower()} at '
                                                 f'{found["location"].lower()}' for found in hits)
                                     + '. Correct these first: they bear on the stops above.')
    if health.concerns and not health.maintenance:
        health.maintenance.append(f'If warnings on {", ".join(health.concerns)} continue after the program and '
                                  f'payload corrections, '
                                  'have the joint(s) inspected by qualified UR service and include the support files.')
    health.data_needed = _data_needed(health, report)
    if health.findings:
        health.monitoring = ['After changing the program or payload, collect again after 2–4 weeks of normal '
                             'production and compare the event counts per finding.',
                             'Recheck the joints marked Attention required or Critical first; a falling count after '
                             'the change confirms the cause.']
    else:
        health.monitoring = ['Keep this report as a baseline and compare it with the next scheduled collection.']


def _data_needed(health, report):
    needed = []
    unmatched = health.bursts - health.matched_recordings
    if unmatched:
        needed.append(f'{unmatched} of {health.bursts} events have no flight recording, so their program location is '
                      f'unknown. '
                      'Save a flight report (or keep the robot\'s automatic ones) when the stops happen.')
    for finding in health.findings:
        if finding.category == UNINTERPRETED:
            needed.append('Look up the uninterpreted code families (' + ', '.join(finding.codes[:6]) +
                          ') in the UR error-code directory for this software version; they are not classified in '
                          'this report.')
    if not report.log_source_count:
        needed.append('Collect log_history.txt and its rotated .bak from the controller.')
    located = any(chart.marker_elapsed is not None for incident in report.incidents for chart in incident.charts)
    if not located and any(finding.recordings for finding in health.findings):
        needed.append('The recordings do not mark the fault sample, so the exact program line at the stop is not '
                      'known; '
                      'record the program line (or a marker) at the stop to locate it.')
    return needed
