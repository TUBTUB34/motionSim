"""What the Robot Status page tells: one topic per entry of its navigation, with the text shown for it."""
from typing import NamedTuple

from armchair.domain.event_classes import METHOD

GAPS_SHOWN = 3
INTRODUCTION = ('Prepare a Robot Status report', [
    ('1. Choose the evidence', ['Use an existing folder, including subfolders, or pull logs and flight recordings '
                                'from a robot into a new local dataset.']),
    ('2. Review the robot and each joint', ['Read the overall assessment, six joint summaries and specific program '
                                            'areas that warrant attention. '
                                            'The report states where evidence is insufficient.']),
    ('3. Share a clear client report', ['Export a concise PDF with the status and recommended next steps. '
                                        'Add client details or a technical evidence appendix in Advanced.'])])
IN_PROGRESS = ('Review in progress', [('Evidence collection and analysis', [
    'The assessment will appear here when analysis finishes.'])])


class Topic(NamedTuple):
    key: str
    parent: str     # key of the topic it is listed under, or ''
    label: str      # its entry in the navigation
    title: str
    sections: list  # (heading, texts)


def outline(status):
    """All topics of a RobotStatusReport; a parent comes before the topics listed under it."""
    return [Topic('overview', '', 'Overall assessment', 'Overall Assessment', _overview(status)), *_joints(status),
            *_findings(status.health),
            Topic('programs', '', 'Where the program struggles', 'Where the program struggles', _programs(status)),
            Topic('timeline', '', 'Event timeline', 'Event timeline', _timeline(status.health)),
            Topic('actions', '', 'Recommendations', 'Recommendations',
                  [(heading, [f'{number}. {text}' for number, text in enumerate(texts, 1)])
                   for heading, texts in status.health.recommendations or [('Next checks', status.actions)]]),
            *_evidence(status.diagnostic_report),
            Topic('sources', '', 'Coverage & sources', 'Coverage & sources', _sources(status))]


def _overview(status):
    health, report, numbers = status.health, status.diagnostic_report, []
    if health.findings:
        numbers = [f'{health.bursts:,} logged events from {health.period}; {len(health.concerns)} of 6 joints need '
                   f'attention; '
                   f'{health.matched_recordings} of {report.recording_count} recordings matched to events.',
                   'Findings by severity: ' + ' · '.join(f'{name} {count}' for name, count in health.counts())]
    gaps = report.gaps
    if len(gaps) > GAPS_SHOWN:
        gaps = gaps[:GAPS_SHOWN] + [f'{len(gaps) - GAPS_SHOWN} more in Coverage & sources.']
    return [(status.overall_status, status.assessment), ('Key numbers', numbers),
            ('Top risks', [f'{f.id} · {f.severity} · {f.title}: {f.what}'
                           for f in health.findings[:3]]), ('Gaps in the data', gaps)]


def _joints(status):
    rows = {row.joint: row for row in status.health.joints}
    summaries, topics = [], []
    for index, joint in enumerate(status.joints):
        row, heading = rows.get(joint.joint), f'{joint.joint} · {joint.status}'
        events = f' · {row.events} events, trend {row.trend.lower()}' if row and row.events else ''
        summaries.append((heading, [(row.notes if row else joint.summary) + events]))
        own = [f'{f.id} · {f.severity} · {f.category}: {f.count} events, {f.period}, trend {f.trend.lower()}. Where: '
               f'{f.where}'
               for f in status.health.findings if f.joint == joint.joint]
        topics.append(Topic(f'joint-{index}', 'joints', heading, heading, [
            ('Assessment', [joint.summary]), ('Findings', own), ('Recorded metrics', row.metrics if row else []),
            ('Recommended checks', joint.recommendations), ('Limits of this assessment', joint.limitations)]))
    return [Topic('joints', '', 'Joint health', 'Joint health', summaries), *topics]


def _findings(health):
    overview = [(f'{f.id} · {f.severity}', [f'{f.title}: {f.count} events, trend {f.trend.lower()}. {f.where}'])
                for f in health.findings]
    yield Topic('findings', '', f'Findings ({len(health.findings)})', 'Findings',
                overview or [('None', ['No classified controller warnings in these records.'])])
    for index, finding in enumerate(health.findings):
        info, trend = finding.info, []
        if any(finding.trend_counts):
            before, after = finding.trend_counts
            trend = [f'Trend: {finding.trend} ({before} → {after} events, first → second half)']
        meaning = [('Likely cause', [info.cause]), ('Why it matters', [info.impact]),
                   ('Recommended fix', [info.fix])] if info else []
        yield Topic(f'finding-{index}', 'findings', f'{finding.id} · {finding.severity} · {finding.title}',
                    f'{finding.id} · {finding.title}', [
            ('What', [finding.what]), ('Where', [finding.where]), *meaning,
            ('Evidence', [f'Codes: {", ".join(finding.codes)}', *trend,
                          *(f'Recording: {name}' for name in finding.recordings)]),
            ('Basis', [finding.basis + (f'. Reference: {info.reference} ({info.url})' if info else '')])])


def _programs(status):
    sections = []
    for spot in status.health.hot_spots:
        checks = ' · Program Check: ' + ', '.join(spot.program_refs) if spot.program_refs else ''
        sections.append((f'{spot.rank}. {spot.where} · {spot.count} events',
                         [spot.types, 'Likely cause: ' + spot.cause, 'Findings: ' + ', '.join(spot.findings) + checks]))
    for check in status.health.program_checks:
        sections.append((f'Program Check of {check["program"]} · score {check["score"]}/100', [
            f'Program saved in {check["recording"]}.',
            *(f'{f["id"]} · {f["severity"]} · {f["category"]} · {f["location"]}: {f["issue"]}'
              for f in check['findings'])]))
    if not status.health.hot_spots:
        sections += [(area.area, [f'Program: {area.program or "Not identified"}', area.summary, *area.recommendations])
                     for area in status.program_areas]
    return sections or [('More evidence needed', ['No program location is established by these files. '
                                                  'A flight recording at the time of an event is needed.'])]


def _timeline(health):
    return [(when, [' · '.join(filter(None, (what, detail, finding)))]) for when, what, detail,
            finding in health.timeline] or [
        ('No events', ['No dated controller events in these records.'])]


def _evidence(report):
    shown, total = report.detailed_incidents, len(report.incidents)
    rest = '.' if len(shown) == total else ' (those with a flight recording); the rest are counted in Findings.'
    yield Topic('evidence', '', 'Technical incident evidence', 'Technical incident evidence', [('Supporting detail', [
        'Select an incident to inspect its controller messages, measurements and matching confidence. This detail is '
        'optional in the client PDF.',
        f'{len(shown)} of {total} incidents are listed{rest}'])])
    for index, incident in enumerate(shown):
        title = f'{incident.id} · {incident.title}'
        context = [incident.time or 'Time unavailable', ', '.join(incident.codes) or 'No associated controller code',
                   incident.confidence, incident.window_reason]
        yield Topic(f'incident-{index}', 'evidence', title, title,
                    [('Context', context), *incident.sections(), ('Source evidence', incident.provenance)])


def _sources(status):
    report = status.diagnostic_report
    return [('Coverage', status.coverage + report.coverage), ('Gaps in the data', report.gaps),
            ('How findings are rated', METHOD),
            ('Evidence files', report.sources), ('Technical references',
                                                 [f'Diagnostic guidance source\n{url}' for url in report.references])]
