"""A robot's live data port: RTDE packets, a scripted socket and a loopback controller."""
from contextlib import contextmanager
import math
import socket
import struct
import threading
import time
from types import MappingProxyType

from armchair.adapters.rtde import RTDEClient
from armchair.application.live_stream import RobotSample
from armchair.domain.robots import forward_kinematics
from armchair.domain.telemetry import BASE_FIELDS, STATUS_FIELDS, TYPE_FORMATS

FIELDS = BASE_FIELDS + STATUS_FIELDS


def packet(kind, data=b''):
    return struct.pack('!HB', len(data) + 3, kind) + data


def recipe(fields, missing=()):
    kinds = ['NOT_FOUND' if field.name in missing else field.kind for field in fields]
    return packet(79, (b'\0' if missing else b'\7') + ','.join(kinds).encode())


def data_packet(fields, values=None):
    """One sample; fields without a value are zero."""
    data = bytearray(b'\7')
    for field in fields:
        count = int(field.kind[6]) if field.kind.startswith('VECTOR') else 1
        value = (values or {}).get(field.name, (0,) * count if count > 1 else 0)
        data.extend(struct.pack('!' + TYPE_FORMATS[field.kind], *(value if count > 1 else (value,))))
    return packet(85, data)


class ScriptedSocket:
    """Delivers ``incoming`` at most ``chunk`` bytes per read, then end of stream."""

    def __init__(self, incoming, chunk=2):
        self.incoming, self.chunk = bytearray(incoming), chunk
        self.sent = []
        self.closed = False

    def settimeout(self, _seconds):
        pass

    def recv(self, size):
        size = min(size, self.chunk)
        data = bytes(self.incoming[:size])
        del self.incoming[:size]
        return data

    def sendall(self, data):
        self.sent.append(data)

    def shutdown(self, _how):
        pass

    def close(self):
        self.closed = True


class MockRobot:
    """Streams at about 40 Hz: the base joint swings, the TCP sits where ``model`` puts it, program line 42 runs.

    ``values`` overrides streamed fields and may change while running. ``silent`` keeps the link open without data.
    ``drop()`` closes the stream like a controller does. ``requests`` lists everything the client ever sent.
    """

    def __init__(self, model='UR10e', **values):
        self.model, self.values = model, values
        self.silent = False
        self.connections = 0
        self.requests = []
        self._stop, self._drop = threading.Event(), threading.Event()
        self._started = time.monotonic()
        self._listener = socket.create_server(('127.0.0.1', 0))
        self._listener.settimeout(.05)
        self.port = self._listener.getsockname()[1]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def client(self, ip, rate=125.):
        """The ``open_client`` of the application, aimed at this loopback port."""
        assert ip == '127.0.0.1', 'tests never contact a real robot'
        return RTDEClient(ip, port=self.port, frequency=rate)

    def drop(self):
        self._drop.set()

    def close(self):
        self._stop.set()
        self._listener.close()
        self._thread.join(2)

    def _run(self):
        while not self._stop.is_set():
            try:
                connection, _address = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections += 1
            self._drop.clear()
            with connection:
                connection.settimeout(1)
                try:
                    self._serve(connection)
                except OSError:
                    pass

    def _serve(self, connection):
        for response in (packet(86, b'\1'), recipe(FIELDS), packet(83, b'\1')):
            size, kind = struct.unpack('!HB', self._read(connection, 3))
            self.requests.append((kind, self._read(connection, size - 3)))
            connection.sendall(response)
        while not self._stop.wait(.025) and not self._drop.is_set():
            if not self.silent:
                connection.sendall(data_packet(FIELDS, self.telemetry(time.monotonic() - self._started)))

    @staticmethod
    def _read(connection, size):
        data = b''
        while len(data) < size:
            block = connection.recv(size - len(data))
            if not block:
                raise ConnectionError('client closed')
            data += block
        return data

    def telemetry(self, seconds):
        joints = (.4 * math.sin(seconds), -1.2, 1.6, -1.8, -1.57, 0.)
        position = forward_kinematics(self.model, joints)[-1][:3, 3]
        return {'timestamp': 100. + seconds, 'actual_q': joints, 'target_q': joints,
                'actual_TCP_pose': (*position, 0., 0., 0.), 'actual_TCP_speed': (.3, .4, 0., 0., 0., 1.),
                'joint_temperatures': (31.,) * 6, 'actual_current': (1.5,) * 6, 'joint_mode': (253,) * 6,
                'speed_scaling': 1., 'robot_mode': 7, 'safety_mode': 1, 'safety_status': 1, 'runtime_state': 2,
                'script_control_line': 42, 'payload': 2.5, **self.values}


@contextmanager
def mock_robot(model='UR10e', **values):
    robot = MockRobot(model, **values)
    try:
        yield robot
    finally:
        robot.close()


def sample(tick, *, missing=(), **values):
    """Sample number ``tick`` of a 125 Hz stream that starts at controller time 100 s."""
    timestamp = 100. + tick * .008
    joints = tuple(.1 * joint + .01 * tick for joint in range(6))
    telemetry = {
        'timestamp': timestamp, 'actual_q': joints, 'target_q': tuple(angle + .001 for angle in joints),
        'actual_qd': (.5,) * 6, 'target_qd': (.5,) * 6, 'target_qdd': (0.,) * 6,
        'actual_current': tuple(1. + joint for joint in range(6)), 'target_current': (1.,) * 6,
        'target_moment': (10.,) * 6, 'actual_current_as_torque': (9.5,) * 6,
        'actual_TCP_pose': (.3 + .001 * tick, -.2, .5, 0., 3.14, 0.), 'actual_TCP_speed': (.125, 0., 0., 0., 0., 0.),
        'joint_temperatures': (30.,) * 6, 'actual_joint_voltage': (48.,) * 6, 'joint_mode': (253,) * 6,
        'robot_mode': 7, 'safety_mode': 1, 'runtime_state': 2, 'script_control_line': 42, 'speed_scaling': 1.,
        'payload': 2.5, 'payload_cog': (0., 0., .1), 'actual_digital_output_bits': 1026, **values}
    for name in missing:
        del telemetry[name]
    return RobotSample(timestamp, joints, telemetry['actual_TCP_pose'], time.monotonic(), MappingProxyType(telemetry))
