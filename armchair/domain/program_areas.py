"""Program areas to review, from the codes an incident logged. Only a matching recording names the program."""
from dataclasses import dataclass, field

from armchair.domain.event_classes import code_family
from armchair.domain.incidents import unique

NOT_IDENTIFIED = 'Program not identified'
FIND_PROGRAM = ('Obtain the matching flight recording, captured script and installation before assigning this concern '
                'to a specific program area or line.')
# Code families, area, why it is relevant, what to do.
TOPICS = (
    ({'C153', 'C157', 'C158', 'C159'}, 'Approach path and clearance',
     'The controller reported collision detection or a path-following discrepancy. The approach, retract path and '
     'external cabling are relevant review areas, together with the active load model.',
     'Inspect the real cell at the recorded approach/retract stage and compare fixture, workpiece and cable clearance '
     'with the intended path.'),
    ({'C158', 'C159', 'C162'}, 'Payload changes at pickup and release',
     'The controller warning makes payload configuration relevant. Verify the configured tool and carried part rather '
     'than assuming a zero or changed payload is incorrect.',
     'Check payload mass and centre-of-gravity updates at pickup/release against the tool and workpiece actually '
     'attached at that stage.'),
    ({'C173', 'C174'}, 'Move transitions and blending',
     'The controller reported abrupt or excessive torque demand. Review the transition between moves and commanded '
     'acceleration before treating this as a hardware problem.',
     'Inspect acceleration changes, blend settings and required stops around the recorded motion. Validate any change '
     'against clearance and process requirements.'),
    ({'C171'}, 'Blend configuration and waypoint continuity',
     'The controller reported a blend issue. Use the full subtype: some C171 messages report a blend that is too '
     'small, while others report skipped waypoints.',
     'Review the named waypoint, neighboring radii and executed branch using the complete C171 message. Adjust radius '
     'or spacing only after checking the required process path and clearance.'),
    ({'C150', 'C151', 'C152'}, 'Path margin to configured limits',
     'The controller reported proximity to a joint, tool-orientation or safety-plane limit. This is application '
     'context, not proof of a component defect.',
     'Compare the recorded pose and path against the validated installation limits and provide suitable margin. '
     'Preserve the limits established by the application risk assessment.'),
    ({'C154'}, 'Path near singular configurations',
     'The controller reported a singularity. The path and tool orientation need review in the recorded configuration.',
     'Review the path near extended reach, the base axis and wrist alignment; assess whether the process permits a '
     'different tool orientation or trajectory.'),
    ({'C163'}, 'Recurring stopping stage',
     'Repeated protective stops were reported. Identify whether the same process stage, load or physical interaction '
     'recurs before selecting a repair.',
     'Resolve the repeated-stop cause and retain original evidence; if application checks do not explain the '
     'recurrence, arrange a qualified service review.'))
EXCURSION = ('Recorded motion and load state',
             'A recorded current-bound excursion warrants checking the motion and load context. It does not by itself '
             'identify a faulty program command or a damaged component.',
             'Review the load state and physical clearance at the recorded excursion, using the matching captured '
             'program and installation.')
UNKNOWN_CODE = ('Program context for controller review',
                'The controller message needs interpretation in its operating context. There is not enough evidence '
                'to attribute it to a particular program statement.',
                'Retain the program and installation used at the incident and review the complete controller message '
                'with the applicable UR guidance.')


@dataclass
class ProgramArea:
    program: str = ''
    area: str = ''
    summary: str = ''
    recommendations: list[str] = field(default_factory=list)
    script_lines: list[int] = field(default_factory=list)


def _topics(incident):
    families = {code_family(code) for code in incident.codes}
    topics = [topic for codes, *topic in TOPICS if families & codes]
    if topics:
        return topics
    if any(evidence.current_excursion_samples for evidence in incident.joint_evidence):
        return [EXCURSION]
    return [UNKNOWN_CODE] if incident.codes else []


def program_areas(incidents):
    """One entry per program and topic, with the lines its recordings ran."""
    areas = {}
    for incident in incidents:
        for title, summary, action in _topics(incident):
            for evidence in incident.program_evidence or [None]:
                program = evidence.program if evidence and evidence.program else NOT_IDENTIFIED
                area = areas.setdefault((program, title), ProgramArea(program, title, summary))
                area.recommendations.append(action)
                if evidence is None:
                    area.recommendations.append(FIND_PROGRAM)
                else:
                    area.script_lines += evidence.script_lines
    for area in areas.values():
        area.recommendations = unique(area.recommendations)
        area.script_lines = sorted(set(area.script_lines))
    return list(areas.values())
