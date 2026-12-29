"""The Robot Status report: each joint's condition, program areas and next steps, from analysed evidence.

A status describes the supplied history. It is not an inspection, a prediction of remaining life or a permission to
operate, and a joint without enough evidence is never called healthy.
"""
from dataclasses import dataclass, field

from armchair.domain.arm_health import ArmHealth, build_arm_health
from armchair.domain.event_classes import code_family
from armchair.domain.incidents import DiagnosticReport, unique
from armchair.domain.log_events import CODES, HEALTH_CODES
from armchair.domain.matching import parse_time
from armchair.domain.program_areas import ProgramArea, program_areas
from armchair.domain.robots import JOINTS

COLLISION = {'C153', 'C157', 'C158', 'C159'}
MOTION_REVIEW = ('Review {joints} at the affected motion stage: check physical clearance, '
                 'active payload and centre of gravity, then acceleration changes and move transitions.')


@dataclass
class JointStatus:
    joint: str = ''
    status: str = 'Not assessed'
    summary: str = ''
    recommendations: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    needs_motion_review: bool = False


@dataclass
class RobotStatusReport:
    source: str = ''
    overall_status: str = 'Insufficient evidence'
    assessment: list[str] = field(default_factory=list)
    joints: list[JointStatus] = field(default_factory=list)
    program_areas: list[ProgramArea] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    coverage: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    robot_details: list[tuple[str, str]] = field(default_factory=list)
    diagnostic_report: DiagnosticReport = field(default_factory=DiagnosticReport)
    health: ArmHealth = field(default_factory=ArmHealth)


def build_robot_status(report):
    """The client report for one robot. Evidence from several robots gets no combined status."""
    status = RobotStatusReport(source=report.source, diagnostic_report=report)
    serials = _named(report, 'serial')
    # A recording that names no robot takes its collection's serial as its identity; that is not another robot.
    robot_ids = [robot_id for robot_id in _named(report, 'robot_id') if robot_id not in serials]
    _describe_scope(status, report, serials)
    if len(serials) > 1 or len(robot_ids) > 1:
        status.overall_status = 'Separate robot datasets'
        status.assessment = ['The supplied files identify more than one robot. A single robot condition assessment '
                             'would combine unrelated evidence, so no combined joint assessment has been made.']
        status.joints = [JointStatus(joint, summary='Not assessed: source files identify multiple robot serial '
                                                    'numbers.') for joint in JOINTS]
        status.actions = ['Separate the source files by robot serial number and generate one Robot Status report per '
                          'robot.']
        return status
    status.joints = [_review_joint(joint, report) for joint in JOINTS]
    status.program_areas = program_areas(report.incidents)
    _grade_joints(status, report)
    _assess(status, report)
    status.actions = _actions(status)
    return status


def _named(report, key):
    return unique(context[key] for context in report.robot_context if context.get(key))


def _describe_scope(status, report, serials):
    dates = sorted({stamp.date().isoformat() for incident in report.incidents
                    if (stamp := parse_time(incident.time)) is not None})
    span = ' to '.join(unique((dates[0], dates[-1]))) if dates else ''
    status.robot_details = [('Robot serial', ', '.join(serials) or 'Not available in supplied evidence'),
                            ('Robot model', ', '.join(_named(report, 'model')) or 'Not established'),
                            ('Controller software', ', '.join(_named(report, 'software_version')) or 'Not established'),
                            ('Incident dates', span or 'Not established')]
    status.coverage = [f'Reviewed {report.log_source_count} controller log dataset(s) and {report.recording_count} '
                       f'flight recording(s).',
                       'The findings describe the supplied history and recorded windows, not continuous monitoring or '
                       'a physical inspection.']
    if span:
        status.coverage.append(f'Available incident dates: {span}.')
    if report.warnings:
        status.coverage.append('Source warnings were reported. Check the technical coverage details before treating '
                               'this as a complete review.')
    status.limitations = ['This review does not predict remaining joint life or certify that the robot is safe to '
                          'operate. Findings must be considered with the real application and any maintenance '
                          'completed after these records.']
    if not serials:
        status.limitations.append('Robot identity was not established from source serial numbers. Confirm all '
                                  'supplied files belong to the robot named on this report.')


# One joint --------------------------------------------------------------------------------
def _is_known(code):
    return code_family(code) in CODES or _health_rule(code) is not None


def _health_rule(code):
    return HEALTH_CODES.get(code) or HEALTH_CODES.get(code_family(code))


def _review_joint(joint, report):
    """What the evidence supports for one joint, before severity and recurrence grade it."""
    logged = [(incident, incident.joint_codes[joint]) for incident in report.incidents
              if incident.joint_codes.get(joint)]
    known = [incident for incident, codes in logged if any(map(_is_known, codes))]
    measured = [(incident, evidence) for incident in report.incidents for evidence in incident.joint_evidence
                if evidence.joint == joint and evidence.channels]
    status = JointStatus(joint, limitations=_limitations(report, measured))
    if known:
        _logged_warnings(status, known, unique(code for _incident, codes in logged for code in codes), measured)
    elif any(evidence.current_excursion_samples for _incident, evidence in measured):
        status.status = 'Review motion evidence'
        status.summary = (f'{joint} has a recorded current-bound excursion that merits a load and motion review. No '
                          f'validated joint-specific fault was associated with it; the trace is not a diagnosis of a '
                          f'failed joint.')
        status.recommendations = [f'Check the tool/workpiece load, clearance and motion transition where {joint} '
                                  f'current crosses the recorded bound; verify timing before connecting it to a '
                                  f'logged stop.']
    elif logged:
        status.status = 'Limited evidence'
        status.summary = (f'{joint} appears in controller messages that this review cannot reliably classify. Confirm '
                          f'the full message and software-specific meaning before assigning a condition.')
        status.recommendations = ['Interpret the original controller message using the applicable UR manual or '
                                  'service support.']
    elif measured and report.log_source_count and not report.warnings and all(_is_complete(evidence) for _incident,
                                                                              evidence in measured):
        status.status = 'No recorded concern'
        status.summary = (f'No mapped joint-specific warning or recorded current-bound excursion was identified for '
                          f'{joint} in the supplied evidence. Motion and current channels were available; this does '
                          f'not establish present mechanical condition or future reliability.')
    elif measured:
        status.status = 'Limited evidence'
        status.summary = (f'Some {joint} measurements are available, but they do not provide enough coverage to '
                          f'characterize its condition. No mapped joint-specific warning was found in the supplied '
                          f'evidence.')
    elif report.log_source_count:
        status.status = 'Limited evidence'
        status.summary = (f'No mapped warning naming {joint} was found in the supplied logs. Without usable joint '
                          f'telemetry or inspection evidence, its mechanical condition remains unassessed.')
    else:
        status.summary = (f'No usable measurements or mapped controller records were available for {joint}. Its '
                          f'condition cannot be determined from this dataset.')
    return status


def _is_complete(evidence):
    return ({'position', 'velocity', 'current'}.issubset(evidence.channels) and not evidence.has_gaps
            and evidence.current_both_bound_samples == evidence.sample_count > 0)


def _logged_warnings(status, known, codes, measured):
    """A joint the controller named. The warnings are reported as warnings, never as a failed joint."""
    joint = status.joint
    status.status = 'Needs attention'
    associated = [(incident, evidence) for incident, evidence in measured if any(incident is one for one in known)]
    text = [f'The controller recorded {_fault_reason(codes)} for {joint}.']
    if any(not incident.association_verified for incident, _evidence in associated):
        text.append('The recording link is provisional because source robot identity is unverified.')
    if any(evidence.current_excursion_samples for _incident, evidence in associated):
        text.append('The associated recording also contains current outside recorded bounds; review the load and '
                    'motion context.')
    elif not associated:
        text.append('No matched joint telemetry was available to corroborate the warnings.')
    elif any(evidence.current_both_bound_samples for _incident, evidence in associated):
        text.append('No current-bound excursion was found in the associated measurements; incomplete coverage can '
                    'still conceal a transient.')
    else:
        text.append('Associated motion readings provide context, but comparable current bounds are unavailable.')
    text.append('These findings do not establish that the joint is damaged.')
    if len(known) > 1:
        text.append('The concern recurs; confirm whether corrective work has addressed it.')
    status.summary = ' '.join(text)
    if {code_family(code) for code in codes} & (COLLISION | {'C163', 'C174'}):
        status.needs_motion_review = True
        status.recommendations.append(MOTION_REVIEW.format(joints=joint))
    if any(_health_rule(code) and code_family(code) not in ('C163', 'C174') for code in codes):
        status.recommendations.append(f'Have qualified service personnel review {joint} with the complete controller '
                                      f'message, robot model/software and original support files; a fault code alone '
                                      f'cannot establish the required repair.')
    if not measured:
        status.limitations.insert(0, 'No corresponding usable joint telemetry was available to examine the motion '
                                     'around these warnings.')


def _fault_reason(codes):
    families = {code_family(code) for code in codes}
    reasons = []
    if families & COLLISION:
        reasons.append('collision detection or path-following warnings')
    if families & {'C173', 'C174'}:
        reasons.append('abrupt torque-demand warnings')
    if 'C163' in families:
        reasons.append('repeated protective stops')
    reasons += [_health_rule(code)[0].lower() for code in codes if _health_rule(code)
                and code_family(code) not in ('C163', 'C174')]
    return ', '.join(unique(reasons)) or 'joint-specific controller warnings'


def _limitations(report, measured):
    limits = []
    if not measured:
        limits.append('Joint telemetry unavailable.')
    elif any(evidence.scope == 'Recording-level' for _incident, evidence in measured):
        limits.append('Some measurements describe an entire recording; an exact fault sample was not established.')
    if any(evidence.has_gaps for _incident, evidence in measured):
        limits.append('Reviewed measurements contain gaps; short transients may be missing.')
    if any(incident.codes and not incident.association_verified for incident, _evidence in measured):
        limits.append('A log-to-recording match is provisional because source robot identity could not be verified in '
                      'both files.')
    if not any(evidence.current_comparable_samples for _incident, evidence in measured):
        limits.append('No comparable recorded current bounds were available; no current-limit check was made.')
    if not report.log_source_count:
        limits.append('Controller log coverage is unavailable.')
    return limits


# The whole robot ----------------------------------------------------------------------------
def _grade_joints(status, report):
    """Severity and recurrence grade a joint's concern; the evidence decides whether it can be assessed at all."""
    evidence = {joint.joint: 'Monitor' if joint.status == 'Review motion evidence' else joint.status
                for joint in status.joints}
    status.health = build_arm_health(report, evidence)
    graded = {row.joint: row.status for row in status.health.joints}
    for joint in status.joints:
        if joint.status in ('Needs attention', 'Review motion evidence', 'No recorded concern'):
            joint.status = graded[joint.joint]


def _joints_with(status, *names):
    return [joint.joint for joint in status.joints if joint.status in names]


def _assess(status, report):
    critical, attention = _joints_with(status, 'Critical'), _joints_with(status, 'Critical', 'Attention required')
    monitor, unassessed = _joints_with(status, 'Monitor'), _joints_with(status, 'Not assessed', 'Limited evidence')
    if attention:
        status.overall_status = 'Critical' if critical else 'Attention required'
        repeated = all(row.events > 1 for row in status.health.joints if row.joint in attention)
        status.assessment = [f'Controller warnings {"recur on" if repeated else "were logged for"} '
                             + ', '.join(attention) +
            '. These are the first areas to investigate; the evidence does not establish that the joints need '
            'replacement.',
                             'Start with the active payload and centre of gravity, physical clearance at the stopping '
                             'stage and the motion leading into it, before suspecting the joint hardware.']
    elif monitor:
        status.overall_status = 'Monitor'
        status.assessment = ['Isolated warnings or recorded current outside its bounds were found for '
                             + ', '.join(monitor) +
            '. Watch for recurrence; the evidence does not confirm contact or a component defect.']
    elif any(incident.codes for incident in report.incidents):
        status.overall_status = 'Controller review required'
        status.assessment = ['Controller messages require review, but the available evidence does not reliably assign '
                             'them to a specific joint condition. Use the program context and complete messages to '
                             'decide the next investigation.']
    elif report.log_source_count or any(incident.joint_evidence for incident in report.incidents):
        status.overall_status = 'Limited condition assessment' if unassessed or report.warnings else 'Good'
        status.assessment = ['No mapped joint-specific warning or recorded current-bound excursion was identified in '
                             'the reviewed evidence. This is a statement about these records, not confirmation of '
                             'present mechanical health.']
    else:
        status.assessment = ['The available files do not contain enough usable robot evidence to assess condition. '
                             'Collect controller logs and flight recordings before issuing a condition conclusion.']
    if unassessed:
        status.assessment.append('Evidence is insufficient to characterize ' + ', '.join(unassessed) +
            '. These joints remain unassessed or only partly observed; absence of a recorded fault is not a clean '
            'bill of health.')
    if report.warnings:
        status.assessment.append('Source coverage has qualifications. Resolve missing or omitted evidence before '
                                 'drawing conclusions about fault-free operation.')


def _actions(status):
    """Next steps without repetition: one shared motion review for all joints that need it, then the specific steps."""
    shared = [joint.joint for joint in status.joints if joint.needs_motion_review]
    actions = [MOTION_REVIEW.format(joints=', '.join(shared))] if shared else []
    actions += [action for joint in status.joints for action in joint.recommendations
                if action != MOTION_REVIEW.format(joints=joint.joint)]
    actions += [action for area in status.program_areas for action in area.recommendations]
    if _joints_with(status, 'Not assessed', 'Limited evidence'):
        actions.append('Collect representative controller logs and joint motion recordings for the insufficiently '
                       'covered joints, and confirm current condition with the maintenance history and physical '
                       'inspection.')
    return unique(actions) or ['Retain this review as a baseline and compare it with future records and the normal '
                               'maintenance inspection; no corrective repair is justified by these records alone.']
