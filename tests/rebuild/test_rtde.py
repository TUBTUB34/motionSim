from dataclasses import replace
import struct
import unittest

from armchair.adapters.rtde import RTDEClient
from armchair.domain.telemetry import (BASE_FIELDS, SAFETY_MODES, STATUS_FIELDS, enum_text, format_value,
                                       script_line_text)
from tests.rebuild.mock_robot import FIELDS, ScriptedSocket, data_packet, mock_robot, packet, recipe
from tests.spec import proves


def client(setup, data=b'', chunk=2):
    """A client and its socket, after the robot accepted protocol v2 and sent ``setup``."""
    sock = ScriptedSocket(packet(86, b'\1') + setup + packet(83, b'\1') + data, chunk)
    return RTDEClient('mock', socket_factory=lambda *_args, **_options: sock), sock


def connected(data, chunk=2):
    stream, _sock = client(recipe(FIELDS), data, chunk)
    stream.connect()
    return stream


class StreamTests(unittest.TestCase):
    @proves('NFR-01')
    def test_a_loopback_robot_is_read_and_never_commanded(self):
        with mock_robot(payload=3.25) as robot:
            stream = robot.client('127.0.0.1', 50.)
            self.addCleanup(stream.close)
            stream.connect()
            first, second = stream.receive(), stream.receive()
        self.assertGreater(second.timestamp, first.timestamp)
        self.assertEqual((first.telemetry['payload'], first.telemetry['script_control_line']), (3.25, 42))
        self.assertEqual(first.joints, first.telemetry['actual_q'])
        # Protocol version, output recipe and start: no input recipe (73) and no input data (85).
        self.assertEqual([kind for kind, _data in robot.requests], [86, 79, 83])
        self.assertEqual(struct.unpack('!d', robot.requests[1][1][:8]), (50.,))

    def test_mixed_types_survive_fragmented_packets(self):
        values = {'robot_mode': -1, 'actual_q': (1., 2., 3., 4., 5., 6.), 'joint_mode': (253,) * 6,
                  'script_control_line': 419, 'actual_digital_input_bits': (1 << 63) | (1 << 17),
                  'payload_cog': (.1, .2, .3)}
        sample = connected(data_packet(FIELDS, values)).receive()
        for name, value in values.items():
            self.assertEqual(sample.telemetry[name], value)
        with self.assertRaises(TypeError):
            sample.telemetry['payload'] = 4

    def test_every_packet_of_one_read_is_delivered_in_order(self):
        packets = b''.join(data_packet(FIELDS, {'timestamp': float(number)}) for number in range(1, 6))
        stream = connected(packet(77, b'notice') + packets, chunk=65536)
        self.assertEqual([stream.receive().timestamp for _ in range(5)], [1., 2., 3., 4., 5.])
        with self.assertRaisesRegex(ConnectionError, 'Robot closed'):
            stream.receive()

    def test_a_silent_robot_is_a_timeout(self):
        stream = connected(b'')
        stream.sock.recv = lambda _size: (_ for _ in ()).throw(TimeoutError('timed out'))
        with self.assertRaises(TimeoutError):
            stream.receive()

    def test_damaged_packets_are_refused(self):
        good = data_packet(FIELDS)
        for name, data in (('not a number', data_packet(FIELDS, {'payload': float('nan')})),
                           ('short', packet(85, b'\7short')), 
                           ('wrong recipe', good.replace(b'\x55\x07', b'\x55\x08', 1)),
                           ('invalid length', struct.pack('!HB', 2, 85))):
            with self.subTest(name), self.assertRaises(ConnectionError):
                connected(data).receive()


class NegotiationTests(unittest.TestCase):
    @proves('VIEW-13')
    def test_rejected_optional_fields_are_left_out(self):
        missing = ('script_control_line', 'payload_cog', 'safety_status')
        supported = tuple(field for field in FIELDS if field.name not in missing)
        stream, sock = client(recipe(FIELDS, missing) + recipe(supported), data_packet(supported))
        stream.connect()
        sample = stream.receive()
        self.assertFalse(set(missing) & set(sample.telemetry))
        self.assertIn('safety_mode', sample.telemetry)
        self.assertNotIn(b'script_control_line', sock.sent[2])
        # A controller that knows only the required fields still streams the pose.
        stream, _sock = client(recipe(FIELDS, [field.name for field in STATUS_FIELDS]) + recipe(BASE_FIELDS),
                               data_packet(BASE_FIELDS))
        stream.connect()
        self.assertEqual(stream.receive().joints, (0,) * 6)

    @proves('VIEW-13')
    def test_a_missing_required_field_or_wrong_type_closes_with_a_reason(self):
        wrong = tuple(replace(field, kind='UINT32') if field.name == 'payload' else field for field in FIELDS)
        for setup, reason in ((recipe(FIELDS, ('actual_q',)), 'actual_q: NOT_FOUND'),
                              (recipe(wrong), 'payload: UINT32'),
                              (packet(79, b'\7DOUBLE'), 'incomplete'), (packet(79), 'Empty')):
            stream, sock = client(setup)
            with self.subTest(reason), self.assertRaisesRegex(ConnectionError, reason):
                stream.connect()
            self.assertTrue(sock.closed)

    def test_a_robot_that_refuses_the_protocol_or_the_start_is_closed(self):
        for incoming, reason in ((packet(86, b'\0'), 'protocol v2'),
                                 (packet(86, b'\1') + recipe(FIELDS) + packet(83, b'\0'), 'refused to start')):
            sock = ScriptedSocket(incoming)
            with self.subTest(reason), self.assertRaisesRegex(ConnectionError, reason):
                RTDEClient('mock', socket_factory=lambda *_args, sock=sock, **_options: sock).connect()
            self.assertTrue(sock.closed)


class ReadingTests(unittest.TestCase):
    @proves('VIEW-10')
    def test_no_line_line_zero_and_an_active_line_differ(self):
        self.assertIn('unavailable', script_line_text({}))
        self.assertIn('No thread', script_line_text({'script_control_line': 0}))
        self.assertEqual(script_line_text({'script_control_line': 81}), 'URScript line 81')

    @proves('VIEW-09')
    def test_units_flags_and_unknown_codes(self):
        fields = {field.name: field for field in FIELDS}
        for name, value, others, expected in (
                ('safety_status_bits', 4, {}, 'Protective stopped'),
                ('safety_status_bits', 1 << 31, {}, 'Unknown bits'),
                ('safety_mode', None, {}, 'Unavailable on this controller'), ('safety_mode', 99, {}, 'Unknown (99)'),
                ('payload', None, {}, 'Unavailable on this controller'), ('payload', 0., {}, '0.000 kg'),
                ('standard_analog_input0', 4., {'analog_io_types': 0}, '4.000 mA'),
                ('standard_analog_output1', 4., {'analog_io_types': 8}, '4.000 V'),
                ('standard_analog_input0', 4., {}, '4.000 (unit unavailable)'), ('speed_scaling', .25, {}, '25.000 %')):
            with self.subTest(name, value=value):
                self.assertIn(expected, format_value(fields[name], value, others))
        self.assertEqual(enum_text(99, SAFETY_MODES), 'Unknown (99)')
