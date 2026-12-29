"""Fault incidents: the evidence model, and the grouping of log events into fault bursts.

An incident collects what was recorded and what could explain it. It never states a root cause.
"""
from dataclasses import dataclass, field
from datetime import timezone

from armchair.domain.matching import identity, parse_time, seconds_between, serial_of

BURST_SECONDS = 2.0
MAX_DETAILED = 25


@dataclass
class ChartEvidence:
    flight_path: str
    flight_name: str
    marker_elapsed: float | None
    window_start: float
    window_end: float
    scope: str
    source_sha256: str = ''


@dataclass
class JointEvidence:
    joint: str = ''
    flight_name: str = ''
    scope: str = 'Recording-level'
    sample_count: int = 0
    channels: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    current_comparable_samples: int = 0
    current_both_bound_samples: int = 0
    current_excursion_samples: int = 0
    has_gaps: bool = False


@dataclass
class ProgramEvidence:
    program: str = ''
    installation: str = ''
    flight_name: str = ''
    scope: str = 'Recording-level'
    script_lines: list[int] = field(default_factory=list)
    marker_line: int | None = None


@dataclass
class Incident:
    id: str = ''
    title: str = ''
    time: str = ''
    codes: list[str] = field(default_factory=list)  # in the order they were logged
    joints: list[str] = field(default_factory=list)
    flight_names: list[str] = field(default_factory=list)
    confidence: str = 'Limited'
    window_reason: str = 'No flight recording associated.'
    observations: list[str] = field(default_factory=list)
    hypotheses: list[str] = field(default_factory=list)
    counterevidence: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    missing_evidence: list[str] = field(default_factory=list)
    provenance: list[str] = field(default_factory=list)
    charts: list[ChartEvidence] = field(default_factory=list)
    joint_codes: dict[str, list[str]] = field(default_factory=dict)
    joint_evidence: list[JointEvidence] = field(default_factory=list)
    program_evidence: list[ProgramEvidence] = field(default_factory=list)
    association_verified: bool = False  # both files name the same robot

    def sections(self):
        """The narrative as (heading, texts), each distinct text once; the page and the PDF tell it alike."""
        seen, sections = {''}, []
        for heading, texts in (('What the evidence shows', self.observations),
                               ('Possible contributors', self.hypotheses),
                               ('Alternative explanations and limits', self.counterevidence),
                               ('What to check next', self.actions), ('Evidence still needed', self.missing_evidence)):
            fresh = [text for text in unique(texts) if text not in seen]
            seen.update(fresh)
            if fresh:
                sections.append((heading, fresh))
        return sections


@dataclass
class DiagnosticReport:
    source: str = ''
    incidents: list[Incident] = field(default_factory=list)
    coverage: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)  # guidance addresses
    robot_context: list[dict[str, str]] = field(default_factory=list)
    log_source_count: int = 0
    recording_count: int = 0
    # Program Check of the program saved in a recording: dicts with program, recording, score and findings.
    program_checks: list[dict] = field(default_factory=list)

    @property
    def gaps(self):
        """Warnings worth showing: each once, without the empty 'Source: ' stubs of older collections."""
        return [text for text in unique(self.warnings) if text and not text.rstrip().endswith(':')]

    @property
    def detailed_incidents(self):
        """Incidents that get their own page: all of a short list, otherwise those with a flight recording."""
        if len(self.incidents) <= MAX_DETAILED:
            return self.incidents
        return [incident for incident in self.incidents if incident.flight_names]


def unique(values):
    return list(dict.fromkeys(values))


def merge_events(logs, zone=None):
    """Events of all logs in time order, each once with every place it was read from, and warnings.

    ``zone`` is applied only to times that carry none.
    """
    merged = {}
    for log in logs:
        for event in log.events:
            event = {**event, 'robot_id': identity(log.metadata), 'serial': serial_of(log.metadata)}
            stamp = parse_time(event['time'])
            if stamp is not None and stamp.tzinfo is None and zone is not None:
                event['time'] = stamp.replace(tzinfo=zone).isoformat(sep=' ')
            # Copies of one log in several folders have different sessions, but the same robot, time and uptime.
            # Without a readable time only the session keeps equal uptimes after a reboot apart.
            key = (event['session'] if stamp is None else '',
                   *(event[name] for name in ('robot_id', 'time', 'uptime', 'code', 'joint', 'message')))
            places = merged.setdefault(key, {**event, 'provenance': []})['provenance']
            place = f'{event["source_path"]}:{event["source_line"]}'
            if place not in places:
                places.append(place)
    warnings = [f'{log.source}: {log.skipped} malformed log records omitted.' for log in logs if log.skipped]
    return sorted(merged.values(), key=_event_order), warnings


def _event_order(event):
    """Zoned times by instant, then local times, then unreadable ones: the three cannot be compared."""
    stamp = parse_time(event['time'])
    if stamp is None:
        return 2, event['time']
    if stamp.tzinfo is None:
        return 1, stamp.isoformat()
    return 0, stamp.astimezone(timezone.utc).isoformat()


def group_bursts(events):
    """Events within BURST_SECONDS of a burst's first event, on one robot and in one log session, are one burst."""
    bursts = []
    for event in events:
        first = bursts[-1][0] if bursts else None
        delta = seconds_between(parse_time(event['time']), parse_time(first['time'])) if first else None
        if (delta is not None and 0 <= delta <= BURST_SECONDS
                and (event['session'], event['robot_id']) == (first['session'], first['robot_id'])):
            bursts[-1].append(event)
        else:
            bursts.append([event])
    return bursts
