"""RTDE outputs and the flight-report CSV columns they are recorded in, in file order."""


def _joints(template):
    return tuple(template.format(j=joint) for joint in range(6))


CLOCK_RESTART = 1.  # seconds; controller uptime that jumps back further than this means the robot restarted
_AXES = ('x', 'y', 'z', 'rx', 'ry', 'rz')
# RTDE output -> flight-report CSV headers, in file order.
CHANNELS = (
    ('timestamp', ('Timestamp [s]',)),
    ('target_q', _joints('Target position j{j} [rad]')),
    ('target_qd', _joints('Target velocity j{j} [rad/s]')),
    ('target_qdd', _joints('Target acceleration j{j} [rad/s^2]')),
    ('target_current', _joints('Target current j{j} [A]')),
    ('target_moment', _joints('Target moment j{j} [Nm]')),
    ('actual_q', _joints('Actual position j{j} [rad]')),
    ('actual_qd', _joints('Actual velocity j{j} [rad/s]')),
    ('actual_current', _joints('Actual current j{j} [A]')),
    ('actual_current_as_torque', _joints('Actual current as torque j{j} [Nm]')),
    ('actual_TCP_pose', tuple(f'Actual TCP pose {axis} [{"m" if len(axis) == 1 else "rad"}]' for axis in _AXES)),
    ('actual_TCP_speed', tuple(f'Actual TCP velocity {axis} [{"m/s" if len(axis) == 1 else "rad/s"}]' for axis in _AXES)),
    ('actual_TCP_force', tuple(f'TCP force {axis} [{"N" if len(axis) == 1 else "Nm"}]' for axis in _AXES)),
    ('joint_temperatures', _joints('Temperature j{j} [C]')),
    ('actual_joint_voltage', _joints('Voltage j{j} [V]')),
    ('joint_mode', _joints('Control mode j{j}')),
    ('actual_execution_time', ('Realtime thread execution time [ms]',)),
    ('robot_mode', ('Robot mode',)),
    ('safety_mode', ('Safety mode',)),
    ('safety_status', ('Safety status',)),
    ('runtime_state', ('Program state',)),
    ('script_control_line', ('Script control line',)),
    ('speed_scaling', ('Speed scaling',)),
    ('actual_main_voltage', ('Main voltage [V]',)),
    ('actual_robot_voltage', ('Arm voltage [V]',)),
    ('actual_robot_current', ('Arm current [A]',)),
    ('actual_digital_input_bits', ('Digital inputs',)),
    ('actual_digital_output_bits', ('Digital outputs',)),
    ('payload', ('Payload mass [kg]',)),
    ('payload_cog', ('CoG x [m]', 'CoG y [m]', 'CoG z [m]')),
)
HEADERS = tuple(header for _field, headers in CHANNELS for header in headers)
COLUMN = {header: index for index, header in enumerate(HEADERS)}
TIMESTAMP = 'Timestamp [s]'
