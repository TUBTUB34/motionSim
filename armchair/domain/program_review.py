"""The Program check: a static review of one loaded program. Pure, and it never executes URScript."""
from collections import Counter
from dataclasses import dataclass
import math
from pathlib import PurePosixPath

from armchair.domain.program_checks import (BLEND_OVERLAP, CATEGORIES, CONTINUATION, DIAGNOSTICS, MANUAL, OBSERVED,
                                            PAYLOAD, PAYLOAD_CHANGES, PROCESS, REVIEW, STATUSES, TCP, TCP_CHANGES,
                                            TRANSITION, VELOCITY, Ref, finding)
from armchair.domain.program_motion import review_motion
from armchair.domain.program_sources import LoadedProgram, argument, calls_in, literal
from armchair.domain.program_values import Pose, definition_estimate, source_definitions

AUTO, CB_E_SERIES, OTHER = PROFILES = ('Auto (URP version)', 'CB-Series / e-Series', 'Other / unconfirmed')
LIMITS = {'joint_velocity': 'Joint velocity (rad/s)', 'tcp_velocity': 'TCP velocity (m/s)',
          'joint_acceleration': 'Joint acceleration (rad/s²)', 'tcp_acceleration': 'TCP acceleration (m/s²)'}
PAYLOAD_CALLS = ('set_payload', 'set_target_payload', 'set_payload_mass', 'set_payload_cog')
MAX_INERTIA = 133  # kg·m², documented component constraint
SMALL_BLEND = .015  # m, workshop starting point for general paths


@dataclass(frozen=True)
class ProgramReview:
    program: LoadedProgram
    calls: list
    findings: list
    profile: str

    @property
    def name(self):
        return self.program.pair.name

    @property
    def script_lines(self):
        return len(self.program.script.splitlines())

    @property
    def counts(self):
        return Counter(call.name for call in self.calls)

    @property
    def checklist(self):
        """(category, most serious status) for every category; a category without findings still needs a look."""
        return [(category, max((found.status for found in self.findings if found.category == category),
                               key=STATUSES.index, default=MANUAL)) for category in CATEGORIES]


def validate_limits(limits):
    for name, value in limits.items():
        if name not in LIMITS or type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('Motion specifications must be finite positive numbers in the displayed units.')
    return limits


def review_program(program, profile=AUTO, limits=None):
    limits = validate_limits(dict(limits or {}))
    version = program.metadata.get('lastSavedIn', '') or program.installation_version
    supported = profile == CB_E_SERIES or (profile == AUTO and version.split('.')[0] in ('3', '5'))
    guidance = ('CB-Series / e-Series deployment guidance' if supported else
                'Unconfirmed robot family; numeric guidance not graded')
    calls = calls_in(program.script)
    findings = _installation_findings(program)
    if not program.script:
        findings += [finding(category, MANUAL, 'No matching generated .script file. Select the .script saved with this '
                                               'URP to review commands. '
                             'URP metadata alone cannot establish executed behavior.') for category in CATEGORIES]
        return ProgramReview(program, calls, findings, guidance)
    findings += _pairing_findings(program.pair)
    definitions = source_definitions(program.script)
    findings += _configuration_findings(calls, definitions, PAYLOAD_CALLS, PAYLOAD, PAYLOAD_CHANGES,
        'Confirm tool plus workpiece mass, centre of gravity and inertia against the real tool; update payload when '
        'the workpiece changes.')
    findings += _configuration_findings(calls, definitions, ('set_tcp',), TCP, TCP_CHANGES,
        'Confirm the configured TCP against the actual tool and each tool change.')
    motion, blends = review_motion(program.script, calls, supported, limits)
    findings += [*motion, _motion_version_finding(calls),
        finding(CONTINUATION, MANUAL, f'{len(blends)} motion calls have nonzero or unresolved radii. Verify '
                                      f'continuation through branches, waits, stops and helper functions on the '
                                      f'applicable controller. '
                'Static source inspection does not establish the executed path.', reference=Ref.BLENDS),
        *_transition_findings(calls), *(_small_blend_findings(calls) if supported else ()),
        _process_finding(calls), *_diagnostic_findings(calls)]
    return ProgramReview(program, calls, findings, guidance)


# Saved context -----------------------------------------------------------------------------
def _installation_findings(program):
    saved, note = program.installation, program.installation_note
    if saved is None:
        return [finding(PAYLOAD, MANUAL, note)] if note else []
    mass = saved.payload_mass if saved.payload_mass is not None else 'unavailable'
    return [
        finding(PAYLOAD, OBSERVED if saved.payload_mass is not None else MANUAL,
                f'Saved installation payload: {mass} kg; CoG={saved.payload_cog} m. {note}. Saved values do not prove '
                f'the physical tool setup.'),
        finding(TCP, OBSERVED if saved.tcp is not None else MANUAL,
                f'Saved installation TCP {saved.tcp_name or "(unnamed)"}: '
                f'{saved.tcp if saved.tcp is not None else "unavailable"}. '
                'Translation in m, rotation vector in rad. Program set_tcp calls may override this.'),
        *(finding(PAYLOAD if 'Payload' in warning else TCP, MANUAL, 'Installation: ' + warning)
          for warning in saved.warnings),
        finding(VELOCITY, MANUAL, 'Joint and tool speed limits depend on the configured Normal/Reduced safety modes '
                                  'and application. Saved installation safety serialization is not interpreted as an '
                                  'active speed specification. '
                'Advanced overrides can supply verified limits.', reference=Ref.SPEED_LIMITS)]


def _pairing_findings(pair):
    if pair.urp and pair.script and PurePosixPath(pair.urp.name).stem != PurePosixPath(pair.script.name).stem:
        return [finding(PAYLOAD, MANUAL, 'Selected URP and script names differ. Confirm they are from the same saved '
                                         'program; source pairing is not verified.')]
    return []


# Payload and TCP calls -----------------------------------------------------------------------
def _configuration_findings(calls, definitions, names, first_category, changes_category, advice):
    selected = [call for call in calls if call.name in names]
    findings = []
    if not selected:
        findings.append(finding(first_category, MANUAL,
                                'No configuration call found in this source. Installation or external code may supply '
                                'it. ' + advice))
    for index, call in enumerate(selected):
        values, invalid = _describe_configuration(call, definitions)
        findings.append(finding(changes_category if index else first_category, REVIEW if invalid else OBSERVED,
                                f'{"Additional" if index else "First"} source occurrence; execution order and physical '
                                f'correctness are not proven. {values} {advice}',
                                call, Ref.TARGET_PAYLOAD if call.name == 'set_target_payload' else Ref.DEPLOYMENT))
    findings.append(finding(changes_category, MANUAL,
                            f'{len(selected)} configuration call(s) in source, including definitions and branches. '
                            f'Call counts do not prove updates at every pickup, release or tool change. ' + advice))
    return findings


class _Configuration:
    """Describes the arguments of one payload or TCP call, and notes when a value cannot be right."""

    def __init__(self, call, definitions):
        self._call, self._definitions = call, definitions
        self.parts, self.notes, self.invalid = [], [], False

    def _read(self, name, position, default):
        text = argument(self._call, name, position, default)
        value = literal(text[1:] if text.startswith('p[') else text)
        if value is None:
            estimate, note = definition_estimate(text, self._definitions)
            if note:
                value = estimate
                self.notes.append(note.strip())
        value = value.values if isinstance(value, Pose) else value
        return list(value) if isinstance(value, tuple) else value

    def _reject(self, text):
        self.invalid = True
        self.parts.append(text)

    def vector(self, name, position, length, unit, default=''):
        value = self._read(name, position, default)
        if value is None:
            self.parts.append(f'{name}: dynamic or not supplied')
        elif not isinstance(value, list) or len(value) != length:
            self._reject(f'{name}: expected {length} numeric elements')
        else:
            self.parts.append(f'{name}: {value} {unit}')
            if name == 'inertia' and (any(x < 0 for x in value[:3]) or any(abs(x) > MAX_INERTIA for x in value)):
                self._reject('Inertia is outside documented component constraints')

    def amount(self, name, position, unknown, wrong, known, default=''):
        value = self._read(name, position, default)
        if value is None:
            self.parts.append(unknown)
        elif not isinstance(value, (int, float)) or value < 0:
            self._reject(wrong)
        else:
            self.parts.append(known.format(value))


def _describe_configuration(call, definitions):
    """(text, invalid?). Values that come from initializers elsewhere say so."""
    values = _Configuration(call, definitions)
    if call.name == 'set_tcp':
        values.vector('pose', 0, 6, '(XYZ in m; rotation vector in rad)')
    if call.name in ('set_payload', 'set_target_payload', 'set_payload_mass'):
        values.amount('m', 0, 'Mass: dynamic or not supplied', 'Mass must be a non-negative number', 'Mass: {:g} kg')
    if call.name == 'set_payload_cog':
        values.vector('CoG', 0, 3, 'm from tool mount')
    if call.name in ('set_payload', 'set_target_payload'):
        values.vector('cog', 1, 3, 'm from tool mount')
    if call.name == 'set_target_payload':
        values.vector('inertia', 2, 6, 'kg·m²', '[0,0,0,0,0,0]')
        values.amount('transition_time', 3, 'transition_time: dynamic or unresolved',
                      'transition_time must be a non-negative number of seconds', 'transition_time: {:g} s', '0')
    return ' '.join(['; '.join(values.parts) + '.', *dict.fromkeys(values.notes)]), values.invalid


# UR workshop prompts: what to review on the robot, never proof of how the program runs ---------
def _motion_version_finding(calls):
    versions = [call for call in calls if call.name == 'motion_version_set']
    text = '; '.join(f'line {call.line}: {call.excerpt}' for call in versions[:12])
    text = text or 'No explicit motion-version call found.'
    if len(versions) > 12:
        text += f' ({len(versions)} source occurrences in total.)'
    text += (' Version 2 can reduce blend radii during planning. A static geometric overlap must not be presented as a '
             'proven skipped waypoint.')
    return finding(BLEND_OVERLAP, MANUAL, text, reference=Ref.MOTION_VERSION)


def _transition_findings(calls):
    payloads = [call for call in calls if call.name == 'set_target_payload']
    if not payloads:
        return [finding(TRANSITION, MANUAL, 'No set_target_payload call was found. Confirm the controller supports the '
                                            'selected payload API, and review inertia and pickup/release transition '
                                            'settings in the installation or external code. '
                        'A missing call is not proof of an incorrect load model.', reference=Ref.WORKSHOP_PAYLOAD)]
    return [_transition_finding(call) for call in payloads]


def _transition_finding(call):
    transition = literal(argument(call, 'transition_time', 3, '0'))
    inertia = literal(argument(call, 'inertia', 2, '[0,0,0,0,0,0]'))
    detail = ('Review the payload transition against the actual pickup/release. A nonzero transition can help with '
              'heavy parts or vacuum gripping; '
              'the program continues during the transition, so motion timing still needs validation. ')
    if transition == 0:
        detail += 'This call uses an instantaneous transition (0 s). '
    elif isinstance(transition, float) and transition > 0:
        detail += f'This call specifies {transition:g} s. '
    else:
        detail += 'Transition time is unresolved or invalid; review the source value. '
    if inertia == [0] * 6:
        detail += ('Zero/default inertia is present. Check whether a measured or CAD-derived inertia is needed for a '
                   'long or widely distributed load; zero inertia is not automatically a fault.')
    else:
        detail += ('Verify inertia at the combined load CoG in kg·m², with axes aligned to the tool flange; source '
                   'values do not establish the physical load.')
    return finding(TRANSITION, MANUAL, detail, call, Ref.WORKSHOP_PAYLOAD)


def _small_blend_findings(calls):
    """Literal MoveJ/MoveL radii only: zero is a deliberate stop, and MoveP process paths can need smaller radii."""
    for call in calls:
        radius = literal(argument(call, 'r', 4, '0')) if call.name in ('movej', 'movel') else None
        if isinstance(radius, float) and 0 < radius < SMALL_BLEND:
            yield finding(BLEND_OVERLAP, MANUAL, f'Configured blend radius={radius:g} m ({radius * 1000:g} mm). '
                          'The 2024 workshop suggests about 15 mm or more for general paths. Smaller radii can be '
                          'intentional for clearance or process accuracy; review the actual path before increasing '
                          'this value. This is not a safety limit or a proven motion fault.', call, Ref.WORKSHOP_BLENDS)


def _process_finding(calls):
    process = [call for call in calls if call.name == 'movep']
    if process:
        return finding(PROCESS, MANUAL, f'{len(process)} MoveP source call(s). Confirm constant TCP speed is required '
                                        f'by the process. '
                       'Review waits, blocking I/O/gripper calls and operator actions along the executed path; plan a '
                       'controlled stopl before a required wait. '
                       'Source order across definitions and branches does not prove an interrupted blend.', process[0],
                       Ref.INSTALLATION_GUIDE)
    return finding(PROCESS, MANUAL, 'No MoveP call was found. Verify that waits, branches and continuously checked '
                                    'conditions do not interrupt blended motion. '
                   'Use appropriate controlled stops where interruption is required; external helpers and executed '
                   'paths are not resolved by this review.', reference=Ref.INSTALLATION_GUIDE)


def _diagnostic_findings(calls):
    connections = [call for call in calls if call.name in ('socket_open', 'socket_close')]
    if connections:
        yield finding(DIAGNOSTICS, MANUAL, f'{len(connections)} socket open/close source call(s). Review connection '
                                           f'lifetime and reuse where practical. '
                      'Repeated connection setup can burden the controller; source counts do not establish how often '
                      'the calls execute.', connections[0], Ref.INSTALLATION_GUIDE)
    yield finding(DIAGNOSTICS, MANUAL, 'Review thread/event load and busy loops for appropriate yielding (such as sync '
                                       'or a wait). '
                  'A sync or sleep elsewhere in the file does not prove that every executed loop yields. Review '
                  'unnecessary URCaps and interface activity if PolyScope is slow.', reference=Ref.INSTALLATION_GUIDE)
    diagnostics = [call for call in calls if call.name in ('position_deviation_warning', 'pause_on_error_code')]
    for call in diagnostics:
        yield finding(DIAGNOSTICS, OBSERVED, 'Diagnostic command is present in source; execution and runtime settings '
                                             'are not proven. '
                      'Position-deviation thresholds are fractions of the controller stop deviation, not millimetres. '
                      'pause_on_error_code must be re-enabled after a program stop.', call, Ref.WORKSHOP_DIAGNOSTICS)
    if not diagnostics:
        yield finding(DIAGNOSTICS, MANUAL, 'For supervised troubleshooting, consider position_deviation_warning(True, '
                                           '0.4), the workshop starting point, '
                      'or pause_on_error_code for the specific warning. Confirm support in the applicable controller '
                      'manual. These optional diagnostics are not installed or executed by this report.',
                      reference=Ref.WORKSHOP_DIAGNOSTICS)
