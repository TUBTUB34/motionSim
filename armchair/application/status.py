"""Robot Status from a folder of logs and recordings. Everything is read and analysed on this computer."""
from armchair.domain.incident_review import review_incidents
from armchair.domain.joint_status import build_robot_status
from armchair.domain.matching import log_zone, parse_time
from armchair.domain.program_findings import program_report
from armchair.domain.program_review import review_program


def analyze_folder(adapters, folder, job, *, log_utc_offset=''):
    """The RobotStatusReport for everything below ``folder``."""
    log_zone(log_utc_offset)  # refuse a wrong offset before reading for minutes
    evidence = adapters.load_evidence(folder, job.check, job.status)
    job.check()
    report = review_incidents(evidence.logs, evidence.flights, evidence.source, log_utc_offset=log_utc_offset)
    for chart in (chart for incident in report.incidents for chart in incident.charts):
        chart.source_sha256 = evidence.hashes.get(chart.flight_path, '')
    report.warnings += evidence.warnings
    report.coverage += evidence.coverage
    report.program_checks = _check_programs(adapters, evidence.flights, report.warnings, job)
    return build_robot_status(report)


def _check_programs(adapters, flights, warnings, job):
    """Program Check of the program each recording saved, from the newest recording of every program."""
    newest = {}
    for flight in flights:
        program = flight.metadata.get('program')
        if program and flight.path.suffix.lower() == '.zip':
            stamp = parse_time(flight.metadata.get('incident_time', ''))
            age = stamp.timestamp() if stamp is not None and stamp.tzinfo else 0
            if program not in newest or age >= newest[program][0]:
                newest[program] = age, flight
    checks = []
    for program, (_age, flight) in sorted(newest.items()):
        job.check()
        try:
            pairs = [pair for pair in adapters.discover_programs(flight.path) if pair.script]
            if len(pairs) != 1:
                raise ValueError('the recording does not hold exactly one saved program script')
            result = program_report(review_program(adapters.load_program(pairs[0])))
        except Exception as error:  # a program that cannot be read must not stop the robot review
            warnings.append(f'Program Check of {program} from {flight.name} failed ({error}).')
            continue
        checks.append(dict(program=program, recording=flight.name, score=result.score,
                           findings=[dict(id=finding.id, severity=finding.severity, category=finding.category,
                                          location=finding.location,
                                          issue=finding.issue) for finding in result.findings]))
    return checks
