"""Turns loaded logs and recordings into incidents with their evidence, and says what was and was not covered."""
from armchair.domain.evidence import measure
from armchair.domain.guidance import guidance_for_codes
from armchair.domain.incidents import BURST_SECONDS, DiagnosticReport, Incident, group_bursts, merge_events, unique
from armchair.domain.matching import MATCH_SECONDS, anchor_to_log, identity, log_zone, match_recordings, parse_time
from armchair.domain.robots import JOINTS

TEXT_LISTS = ('observations', 'hypotheses', 'counterevidence', 'actions', 'missing_evidence', 'provenance')
CONTEXT = ('serial', 'robot_id', 'model', 'software_version')


def review_incidents(logs, flights, source='Provided data', *, log_utc_offset=''):
    """One incident per fault burst, with its matching recording, and one per recording that matches none."""
    zone = log_zone(log_utc_offset)
    events, warnings = merge_events(logs, zone)
    bursts = group_bursts(events)
    matches = match_recordings(flights, bursts, zone)
    report = DiagnosticReport(source=source, warnings=warnings, log_source_count=len(logs),
                              recording_count=len(flights))
    report.robot_context = _robot_context([*logs, *flights])
    references, matched = [], set()
    for number, burst in enumerate(bursts):
        incident = _logged_incident(number, burst, references)
        recording = matches.recording_for(number)
        if recording is None:
            incident.missing_evidence.append('No unique compatible flight recording matches this log incident. ' + (
                'Multiple recordings share the incident time.' if number in matches.recordings else
                'Check robot identity, incident wall time, clock/timezone and recording availability.'))
        else:
            matched.add(recording)
            _add_recording(incident, burst, flights[recording], (number, recording), matches)
        report.incidents.append(incident)
    report.incidents += [_unmatched_recording(index, flight, matches.is_ambiguous(index))
                         for index, flight in enumerate(flights) if index not in matched]
    for incident in report.incidents:
        for name in TEXT_LISTS:
            setattr(incident, name, unique(getattr(incident, name)))
    report.sources = unique([place for event in events for place in event['provenance']]
                            + [str(flight.path) for flight in flights])
    report.references = unique(references)
    report.coverage = _coverage(events, bursts, flights, len(matched), matches, log_utc_offset.strip())
    return report


def _robot_context(sources):
    """What the files say about their robot, each distinct statement once."""
    statements = unique(tuple((key, str(source.metadata[key])) for key in CONTEXT if source.metadata.get(key))
                        for source in sources)
    return [dict(statement) for statement in statements if statement]


def _logged_incident(number, burst, references):
    codes = unique(event['code'] for event in burst)
    incident = Incident(id=f'INC-{number + 1:03d}', time=burst[0]['time'], codes=codes,
                        joints=unique(event['joint'] for event in burst))
    incident.joint_codes = {joint: unique(event['code'] for event in burst if event['joint'] == joint)
                            for joint in incident.joints if joint in JOINTS}
    guide = guidance_for_codes(codes)
    incident.title = guide['title']
    for name in ('hypotheses', 'actions', 'counterevidence'):
        getattr(incident, name).extend(guide[name])
    references.extend(guide['references'])
    incident.observations.append(f"The log records {' followed by '.join(codes)} affecting "
                                 f"{', '.join(incident.joints)}. "
                                 f"The first recorded code is the reporting anchor, not a proven initiating cause.")
    if len(burst) > 1:
        incident.observations.append(f'{len(burst)} related log entries within {BURST_SECONDS:g} seconds of the first '
                                     f'entry are treated as one fault burst; a cascade is possible, but causal order '
                                     f'is not established.')
    incident.observations += [f"Controller message ({event['code']}, {event['time']}, uptime {event['uptime']}): "
                              f"{event['message'][:600]}"
                              for event in burst if event['message']]
    incident.provenance = [place for event in burst for place in event['provenance']]
    return incident


def _add_recording(incident, burst, flight, pair, matches):
    own_clock = pair in matches.controller_clock
    incident.flight_names.append(flight.name)
    incident.provenance.append(str(flight.path))
    incident.confidence = 'Wall-clock association; cause unconfirmed'
    incident.observations.append(f'Flight incident wall time agrees with this fault burst within {MATCH_SECONDS:g} '
                                 f'seconds. This is an association, not a conversion of controller uptime to UTC.'
                                 + (" Both files carry the same robot serial, so the recording's local controller "
                                    "time was compared with the unzoned log time."
                                    if own_clock and pair not in matches.assumed else ''))
    # Different identities never match, so two named robots are the same one.
    incident.association_verified = bool(identity(flight.metadata) and burst[0]['robot_id'])
    if not incident.association_verified:
        incident.missing_evidence.append('Robot identity is missing from one source; wall-clock association is '
                                         'provisional and requires operator confirmation that both files came from '
                                         'the same robot.')
    if pair in matches.assumed:
        incident.missing_evidence.append(f'The log names no robot serial. It was matched on the controller clock '
                                         f'because every recording supplied names robot {matches.sole_serial}; '
                                         f'confirm the log came from that robot.')
    measure(anchor_to_log(flight, burst, incident, controller_clock=own_clock), incident)


def _unmatched_recording(index, flight, ambiguous):
    when = flight.metadata.get('incident_time', '')
    incident = Incident(id=f'REC-{index + 1:03d}', title='Unmatched recording: evidence review', time=when,
                        flight_names=[flight.name], provenance=[str(flight.path)])
    incident.missing_evidence.append('Recording has no unique log incident association; do not attribute its '
                                     'measurements to an unrelated log fault.')
    if parse_time(when) is None:
        incident.missing_evidence.append('Flight incident wall time is missing or its format/timezone is '
                                         'unrecognized; reporting time and filename were not substituted.')
    if ambiguous:
        incident.missing_evidence.append('The wall-clock match is ambiguous; recordings/log sessions are kept '
                                         'separate.')
    measure(flight, incident)
    incident.actions.append("Confirm this recording's robot identity and incident time, then obtain the matching "
                            "current and rotated controller logs.")
    return incident


def _coverage(events, bursts, flights, matched, matches, offset):
    lines = [f'{len(events)} unique diagnostic log events grouped into {len(bursts)} controller-event bursts; '
             f'{len(flights)} recordings reviewed, {matched} uniquely associated.',
             'Only supplied files are analyzed. Missing log history is not evidence of fault-free operation; counts '
             'are not normalized by operating hours. Unrecognized codes require manual classification and are not '
             'automatically proof of a fault.']
    if offset:
        lines.append(f'Operator-supplied UTC offset {offset} was applied only to log timestamps without a timezone. '
                     f'Already-zoned timestamps were preserved; confirm the offset for each recording date, including '
                     f'daylight-saving changes.')
    elif own_clock := {pair for pair in matches.controller_clock if matches.recording_for(pair[0]) == pair[1]}:
        lines.append(_controller_clock_note(own_clock, own_clock & matches.assumed, matches.sole_serial))
    else:
        lines.append('No log timezone was assumed. Zoned flight incident times cannot match unzoned log times; supply '
                     'the historical log UTC offset in Advanced options when needed.')
    if events:
        lines.append(f'Parsed diagnostic event span: {events[0]["time"]} to {events[-1]["time"]}. This is observed '
                     f'event coverage, not continuous operating time.')
    return lines + [_recording_note(flight) for flight in flights]


def _controller_clock_note(pairs, assumed, sole_serial):
    note = (f"Log times carry no time zone. {len(pairs)} recording(s) were matched on the controller's local "
            f"wall-clock time printed in the recording, "
            'because both files name the same robot serial and so share one controller clock.')
    if assumed:
        note += (f' For {len(assumed)} of them the log names no serial; every recording supplied names robot '
                 f'{sole_serial}, '
                 'so the log is assumed to come from it (provisional).')
    return note


def _recording_note(flight):
    data = flight.metadata
    basis = f' Model basis: {data["model_basis"]}.' if data.get('model_basis') else ''
    return (f'{flight.name}: robot {identity(data) or "identity unavailable"}; model {flight.model or "unknown"}; '
            f'software {data.get("software_version") or "unknown"}; '
            f'incident time {data.get("incident_time") or "unavailable"}.{basis}')
