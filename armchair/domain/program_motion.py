"""Checks of the motion commands: acceleration, velocity, blends and move distances."""
import ast
from dataclasses import dataclass, field
import math

from armchair.domain.program_checks import (ACCELERATION, BLEND_OVERLAP, DISTANCE, MANUAL, OBSERVED, REVIEW, VELOCITY,
                                            WITHIN, Ref, finding)
from armchair.domain.program_sources import argument
from armchair.domain.program_values import (Pose, definition_estimate, resolve, scalar, source_contexts,
                                            source_definitions)

# UR suggested starting values (REFERENCES[0]).
JOINT_ACCELERATION_GUIDANCE = math.radians(800)
TCP_ACCELERATION_GUIDANCE = 2.5


@dataclass(frozen=True)
class Command:
    """Where a motion command keeps its arguments, as (name, position) or (name, position, default)."""
    acceleration: tuple
    velocity: tuple | None = None
    joint: bool = False
    target: tuple | None = None
    radius: tuple | None = None
    vector: tuple | None = None     # speedj/speedl: the speed itself
    timed: bool = False             # an optional duration replaces a and v
    reference: Ref = Ref.DEPLOYMENT


COMMANDS = {
    'movej': Command(('a', 1, '1.4'), ('v', 2, '1.05'), True, ('q', 0), ('r', 4, '0'), timed=True),
    'movel': Command(('a', 1, '1.2'), ('v', 2, '0.25'), False, ('pose', 0), ('r', 4, '0'), timed=True),
    'movep': Command(('a', 1, '1.2'), ('v', 2, '0.25'), False, ('pose', 0), ('r', 3, '0')),
    'movec': Command(('a', 2, '1.2'), ('v', 3, '0.25'), False, ('pose_to', 1), ('r', 4, '0'), reference=Ref.MOVEC),
    'optimovej': Command(('a', 1, '0.3'), ('v', 2, '0.3'), True, ('goal', 0), ('r', 3, '0'), reference=Ref.OPTIMOVE),
    'optimovel': Command(('a', 1, '0.3'), ('v', 2, '0.3'), False, ('goal', 0), ('r', 3, '0'), reference=Ref.OPTIMOVE),
    'servoj': Command(('a', 1), ('v', 2), True, reference=Ref.SERVOJ),
    'speedj': Command(('a', 1), joint=True, vector=('qd', 0), reference=Ref.SPEEDL),
    'speedl': Command(('a', 1), vector=('xd', 0), reference=Ref.SPEEDL),
}


class Inputs:
    """The arguments of one call. A value that needed an initial value from elsewhere has a note saying which."""

    def __init__(self, call, values, definitions):
        self.call, self.values, self._definitions = call, values, definitions
        self.notes = {}

    def text(self, name, position, default=None):
        return argument(self.call, name, position, default)

    def read(self, name, position, default=None):
        expression = self.text(name, position, default)
        value = resolve(expression, self.values)
        if value is None:
            estimate, note = definition_estimate(expression, self._definitions)
            if note:
                self.notes[name] = note
                return estimate
        return value


@dataclass
class Waypoint:
    """A move with a target, compared with the move before it."""
    inputs: Inputs
    block: int
    target: object
    target_text: str
    via: object
    radius: object
    distance: float | None = None       # to here from the previous waypoint
    outgoing: float | None = None
    previous: object = field(default=None, repr=False)
    relative: bool = False              # the distance is a rigid offset of a named pose

    @property
    def call(self):
        return self.inputs.call


def review_motion(script, calls, supported, limits):
    """(findings, calls whose blend radius is not zero). ``supported`` allows the general UR acceleration guidance."""
    contexts, definitions = source_contexts(script, calls), source_definitions(script)
    motions = [call for call in calls if call.name in COMMANDS]
    findings, waypoints = [], []
    for index, call in enumerate(motions):
        values, block = contexts.get(call, ({}, -index - 1))
        inputs = Inputs(call, values, definitions)
        findings += _speed_findings(inputs, supported, limits)
        command = COMMANDS[call.name]
        if command.target:
            waypoints.append(Waypoint(inputs, block, inputs.read(*command.target), inputs.text(*command.target, ''),
                                      inputs.read('pose_via', 0) if call.name == 'movec' else None,
                                      inputs.read(*command.radius)))
    _measure(waypoints)
    for waypoint in waypoints:
        findings += [_distance_finding(waypoint), _blend_finding(waypoint)]
    known = [waypoint.distance for waypoint in waypoints if waypoint.distance is not None]
    findings.append(finding(DISTANCE, OBSERVED if known else MANUAL,
        f'Known source path distance={sum(known):.6g} m across {len(known)} of {len(waypoints)} move(s). '
        'This sums resolvable unblended translational segments only; unknown segments, first approach, rotations, '
        'branches and repetitions are excluded. It is not total executed travel.', reference=Ref.BLENDS))
    if not motions:
        findings += [finding(category, MANUAL, 'No supported motion calls found. External code and generated motions '
                                               'are not resolved.')
                     for category in (ACCELERATION, VELOCITY)]
    return findings, [waypoint.call for waypoint in waypoints if not scalar(waypoint.radius) or waypoint.radius != 0]


# Velocity and acceleration ---------------------------------------------------------------
def _speed_findings(inputs, supported, limits):
    call, command = inputs.call, COMMANDS[inputs.call.name]
    findings = []
    acceleration = inputs.read(*command.acceleration)
    duration = inputs.read('t', 3, '0') if command.timed else 0.
    if command.vector:
        velocity, rotation = _vector_speed(inputs.read(*command.vector), command.joint)
        velocity_note = inputs.notes.get(command.vector[0], '')
        if rotation is not None:
            findings.append(finding(VELOCITY, MANUAL, f'Configured rotational velocity magnitude={rotation:g} rad/s; '
                                    'no TCP rotational velocity specification supplied.', call, Ref.SPEEDL))
    else:
        velocity = inputs.read(*command.velocity)
        velocity_note = inputs.notes.get('v', '')
    for name, value, category, note in (('a', acceleration, ACCELERATION, inputs.notes.get('a', '')),
                                        ('v', velocity, VELOCITY, velocity_note)):
        status, detail = _grade(call.name, name, value, duration, supported, limits)
        if note:
            status = MANUAL if status in (WITHIN, OBSERVED) else status  # an estimate never passes a check
            detail += ' ' + note
        findings.append(finding(category, status, detail, call, command.reference))
    if call.name == 'speedl':
        findings.append(_rotational_acceleration(inputs))
    return findings


def _vector_speed(vector, joint):
    """(largest joint or linear speed, rotational speed) of a speedj/speedl vector."""
    if not isinstance(vector, tuple) or len(vector) != 6:
        return None, None
    if joint:
        return max(map(abs, vector)), None
    return math.sqrt(sum(x * x for x in vector[:3])), math.sqrt(sum(x * x for x in vector[3:]))


def _grade(command_name, name, value, duration, supported, limits):
    """(status, detail) of one configured acceleration ('a') or velocity ('v')."""
    command = COMMANDS[command_name]
    optimized = command.reference == Ref.OPTIMOVE
    quantity = 'acceleration' if name == 'a' else 'velocity'
    unit = 'fraction' if optimized else ('rad/s' if command.joint else 'm/s') + ('²' if name == 'a' else '')
    prefix = (f'Configured {name}={value:g} {unit}. ' if scalar(value) else
              f'{quantity.capitalize()} is unresolved or invalid. ')
    if command_name == 'servoj':
        return MANUAL, prefix + ('ServoJ a/v are unused in this controller API; target timing, gain and runtime '
                                 'trajectory determine motion.')
    if not scalar(value):
        return MANUAL, prefix + ('Runtime input, unsupported expression or uncertain control flow prevents a '
                                 'numeric check.')
    if not scalar(duration) or duration < 0:
        return MANUAL, prefix + 'Duration is unresolved or invalid; cannot determine whether a/v are used.'
    if duration > 0:
        return MANUAL, prefix + (f'Duration t={duration:g} s overrides a/v; actual velocity and acceleration require '
                                 'trajectory timing.')
    if value < 0 or (value == 0 and not (command.vector and name == 'v')):
        return REVIEW, prefix + f'Non-positive {quantity}; check the generated command.'
    if optimized:
        return (REVIEW if value > 1 else MANUAL), (
            prefix + f'{"Exceeds" if value > 1 else "Within"} the documented OptiMove fraction range (0, 1]. '
            'Absolute velocity/acceleration varies with the trajectory; physical limits are not established.')
    limit = limits.get(('joint_' if command.joint else 'tcp_') + quantity)
    guideline = limit is None and name == 'a' and supported
    if guideline:
        limit = JOINT_ACCELERATION_GUIDANCE if command.joint else TCP_ACCELERATION_GUIDANCE
    if limit is None:
        return MANUAL, prefix + (f'Enter the applicable {"joint" if command.joint else "TCP"} {quantity} specification '
                                 'to check this value.')
    basis = 'UR suggested starting value' if guideline else 'user-supplied specification'
    return (REVIEW if value > limit else WITHIN if guideline else OBSERVED), (
        prefix + f'{"Exceeds" if value > limit else "Within"} {basis} ≤{limit:.6g} {unit}. ' +
        ('This is not a safety limit or measured acceleration.' if guideline else
         'Configured source value only; runtime motion is not certified.'))


def _rotational_acceleration(inputs):
    value = inputs.read('aRot', 3, inputs.text('a', 1))
    return finding(ACCELERATION, REVIEW if scalar(value) and value <= 0 else MANUAL,
                   (f'Configured aRot={value:g} rad/s². ' if scalar(value)
                    else 'Rotational acceleration is unresolved. ') +
                   'TCP rotational acceleration needs a separate applicable specification. ' +
                   inputs.notes.get('aRot', ''),
                   inputs.call, Ref.SPEEDL)


# Geometry ----------------------------------------------------------------------------------
def distance(start, end, via=None):
    """Unblended translational length (metres), including a three-point circle."""
    if not isinstance(start, Pose) or not isinstance(end, Pose):
        return None
    a, c = start.values[:3], end.values[:3]
    if via is None:
        return math.dist(a, c)
    if not isinstance(via, Pose):
        return None
    b = via.values[:3]
    u, v = [a[i] - b[i] for i in range(3)], [c[i] - b[i] for i in range(3)]
    ab, bc, ac = math.dist(a, b), math.dist(b, c), math.dist(a, c)
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    area2 = math.hypot(*cross)
    if min(ab, bc, ac) < 1e-12 or area2 < 1e-12:
        return None
    radius = ab * bc * ac / (2 * area2)
    angle = math.atan2(area2, sum(x * y for x, y in zip(u, v)))
    length = radius * 2 * (math.pi - angle)
    return length if math.isfinite(length) and length > 0 else None


def relative_distance(start_text, end_text, values):
    """Translation between a named pose and its own rigid offset, whatever the pose is.

    Repeated get_actual_tcp_pose() calls or arbitrary expressions are never taken to be equal.
    """
    try:
        start, end = (ast.parse(text.strip(), mode='eval').body for text in (start_text, end_text))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    match start, end:
        case ast.Name(id=name), ast.Call(func=ast.Name(id='pose_add' | 'pose_trans' as function),
                                         args=[ast.Name(id=base), offset], keywords=[]):
            offset = resolve(ast.unparse(offset), values) if name == base and function not in values else None
            return math.hypot(*offset.values[:3]) if isinstance(offset, Pose) else None
    return None


def _measure(waypoints):
    """Fill in the distances between neighbours that certainly follow each other. Joint-space paths stay unknown."""
    for previous, waypoint in zip(waypoints, waypoints[1:]):
        circular = waypoint.call.name == 'movec'
        if (previous.block != waypoint.block or COMMANDS[waypoint.call.name].joint
                or circular and not isinstance(waypoint.via, Pose)):
            continue
        length = distance(previous.target, waypoint.target, waypoint.via)
        if length is None and not circular:
            length = relative_distance(previous.target_text, waypoint.target_text, waypoint.inputs.values)
            waypoint.relative = length is not None
        waypoint.distance = previous.outgoing = length
        waypoint.previous = previous


def _distance_finding(waypoint):
    if waypoint.distance is None:
        detail = ('Move distance unresolved: initial pose, joint-space trajectory, target/frame expression or '
                  'intervening control flow is unknown.')
    else:
        detail = f'Unblended move distance={waypoint.distance:.6g} m from preceding source waypoint (translation only).'
        if waypoint.relative:
            detail += (' Derived from a rigid offset of the same named pose; runtime pose stability and execution '
                       'require verification.')
        if waypoint.inputs.notes or waypoint.previous.inputs.notes:
            detail += ' Source-definition substitution is conditional on initialization and unchanged values.'
    return finding(DISTANCE, MANUAL if waypoint.distance is None else OBSERVED, detail, waypoint.call,
                   Ref.MOVEC if waypoint.call.name == 'movec' else Ref.BLENDS)


def _blend_finding(waypoint):
    radius, incoming, previous = waypoint.radius, waypoint.distance, waypoint.previous
    if not scalar(radius):
        return finding(BLEND_OVERLAP, MANUAL, 'Blend radius is unresolved; no geometric pass is inferred.',
                       waypoint.call, Ref.BLENDS)
    detail = f'Configured radius r={radius:g} m. ' + waypoint.inputs.notes.get('r', '')
    issues = ['Negative radius requires correction.'] if radius < 0 else []
    for direction, length in (('incoming', incoming), ('outgoing', waypoint.outgoing)):
        if length is not None:
            detail += f'{direction.capitalize()} move distance={length:.6g} m. '
            if radius > length:
                issues.append(f'Radius exceeds {direction} move distance.')
    if incoming is not None and scalar(previous.radius) and radius > 0 and previous.radius > 0:
        total = radius + previous.radius
        detail += f'Adjacent radii total={total:.6g} m. '
        if total > incoming:
            issues.append('Adjacent radii exceed connecting move distance; potential geometric overlap.')
    detail += ''.join(issue + ' ' for issue in issues)
    detail += ('Source geometry does not prove a skipped waypoint; controller planning and execution require '
               'verification.')
    return finding(BLEND_OVERLAP, REVIEW if issues else OBSERVED if radius == 0 else MANUAL, detail, waypoint.call,
                   Ref.BLENDS)
