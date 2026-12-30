import gzip
import time
from types import MappingProxyType
import unittest
from unittest.mock import patch


from armchair.application import live_stream
from armchair.application.jobs import Refused
from armchair.application.live_stream import RobotSample
from armchair.application.mountings import LIVE
from armchair.application.robot_link import InvalidField, make_settings
from armchair.domain.robots import forward_kinematics
from tests.rebuild.fakes import PASSWORD, FakeClient, FakeRemote, FakeRobotFiles, settle, temporary_services
from tests.spec import proves

INSTALLATION = gzip.compress(b'<Installation><TCPSettings><availablePoses><tcp name="Tool" pose="0,0,0.1,0,0,0"/>'
                             b'</availablePoses></TCPSettings></Installation>')


def sample(uptime=1., *, model='UR10e', joints=(.1, -1.2, 1.4, -.8, 1.5, .3)):
    pose = tuple(forward_kinematics(model, joints)[-1][:3, 3]) + (0., 0., 0.)
    telemetry = MappingProxyType({'timestamp': uptime, 'actual_q': joints, 'tcp_offset': (0.,) * 6})
    return RobotSample(uptime, joints, pose, time.monotonic(), telemetry)


class SettingsTests(unittest.TestCase):
    @proves('CON-02')
    def test_blank_fields_mean_the_documented_defaults(self):
        settings = make_settings(' 192.0.2.5 ', password=PASSWORD)
        self.assertEqual((settings.username, settings.installation_path), ('root', '/programs/default.installation'))
        self.assertEqual(make_settings('::1', installation='cell.installation').installation_path, '/programs/cell.installation')
        self.assertNotIn(PASSWORD, repr(settings))

    @proves('CON-03')
    def test_invalid_details_name_the_field(self):
        for values, field, message in ((dict(ip='robot.local'), 'ip', 'Enter a valid robot IP address'),
                                       (dict(installation='a/b'), 'installation', 'Enter a filename'),
                                       (dict(directory='programs'), 'directory', 'must be an absolute robot path')):
            with self.subTest(values), self.assertRaisesRegex(InvalidField, message) as caught:
                make_settings(**{'ip': '192.0.2.5', **values})
            self.assertEqual(caught.exception.name, field)


class RobotLinkTests(unittest.TestCase):
    def services(self, clients, remote=None):
        clients = iter(clients)
        context = temporary_services(FakeRobotFiles(remote), lambda ip, rate: next(clients))
        self.addCleanup(context.__exit__, None, None, None)
        return context.__enter__()

    @proves('CON-01', 'VIEW-11')
    def test_an_address_is_enough_for_live_data(self):
        services = self.services([FakeClient([sample()])])
        services.link.connect(make_settings('192.0.2.5', model='UR10e'))
        self.assertEqual(services.link.state, 'connecting')
        self.assertTrue(settle(services, lambda: services.link.state == 'live'))
        self.assertIn('without an SSH password', services.link.installation_note)
        self.assertEqual(services.preferences.addresses, ('192.0.2.5',))
        self.assertRegex(services.link.describe(), r'^Live · RTDE · ')
        services.link._clock = lambda: time.monotonic() + 5
        self.assertEqual(services.link.state, 'slow')
        self.assertIn('Still connected', services.link.describe())

    @proves('CON-02')
    def test_the_installation_follows_the_first_sample(self):
        services = self.services([FakeClient([sample()])], FakeRemote({'/programs/default.installation': INSTALLATION}))
        services.link.connect(make_settings('192.0.2.5', password=PASSWORD))
        self.assertTrue(settle(services, lambda: services.link.installation is not None))
        self.assertEqual(services.robot_files.credentials[0].username, 'root')
        self.assertEqual(services.link.installation_note, '')

    @proves('CON-05')
    def test_an_installation_problem_keeps_the_stream(self):
        services = self.services([FakeClient([sample()])], FakeRemote())
        services.link.connect(make_settings('192.0.2.5', password=PASSWORD))
        self.assertTrue(settle(services, lambda: 'not loaded' in services.link.installation_note))
        self.assertEqual(services.link.state, 'live')

    @proves('CON-04')
    def test_live_geometry_sets_the_model(self):
        services = self.services([FakeClient([sample(model='UR10e')]), FakeClient([sample(model='UR12e')])])
        services.link.connect(make_settings('192.0.2.5', model='UR15'))
        self.assertTrue(settle(services, lambda: services.link.sample is not None))
        self.assertEqual((services.link.settings.model, services.link.model_was), ('UR10e', 'UR15'))
        services.link.disconnect()
        # UR10e and UR12e share dimensions, so the selection among them is kept.
        services.link.connect(make_settings('192.0.2.5', model='UR12e'))
        self.assertTrue(settle(services, lambda: services.link.sample is not None))
        self.assertEqual((services.link.settings.model, services.link.model_was), ('UR12e', ''))

    @proves('CON-06', 'CON-07', 'CON-08')
    def test_pages_get_the_chosen_robot_connected_or_not(self):
        services = self.services([FakeClient([sample()])])
        link = services.link
        with self.assertRaisesRegex(Refused, 'Choose a robot'):
            link.credentials()
        link.choose(make_settings('192.0.2.5', username='me', password=PASSWORD))
        self.assertEqual((link.credentials().ip, link.credentials().username), ('192.0.2.5', 'me'))
        self.assertEqual((link.state, link.active), ('offline', False))
        self.assertEqual(services.preferences.addresses, ('192.0.2.5',))
        link.connect(make_settings('192.0.2.6'))
        with self.assertRaisesRegex(Refused, 'Enter the SSH password'):
            link.credentials()
        self.assertEqual(link.known['192.0.2.5'].password, PASSWORD)

    @proves('CON-07', 'CON-15')
    def test_adding_the_password_does_not_interrupt_live_data(self):
        services = self.services([FakeClient([sample(model='UR10e')])],
                                 FakeRemote({'/programs/default.installation': INSTALLATION}))
        link = services.link
        link.connect(make_settings('192.0.2.5'))
        settle(services, lambda: link.sample is not None)
        recording, job = services.capture.start_recording(), link._job
        link.connect(make_settings('192.0.2.5', password=PASSWORD, model='UR15'))
        self.assertTrue(settle(services, lambda: link.installation is not None), link.installation_note)
        self.assertTrue(recording.active and link._job is job)
        self.assertEqual((link.credentials().password, link.settings.model), (PASSWORD, 'UR10e'))

    @proves('CON-15')
    def test_changing_robot_ends_the_old_stream(self):
        first, second = FakeClient([sample()]), FakeClient([sample()])
        services = self.services([first, second])
        services.link.connect(make_settings('192.0.2.5'))
        settle(services, lambda: services.link.sample is not None)
        recording = services.capture.start_recording()
        services.link.connect(make_settings('192.0.2.6'))
        self.assertTrue(settle(services, lambda: services.link.state == 'live' and services.link.sample is not None))
        self.assertEqual((first.closed, second.closed, services.link.settings.ip), (True, False, '192.0.2.6'))
        self.assertFalse(recording.active)
        self.assertIs(services.capture.recording, recording)

    @proves('CON-09', 'MON-08')
    def test_disconnecting_keeps_the_pose_and_the_recording(self):
        services = self.services([FakeClient([sample(1.), sample(1.1)]), FakeClient([sample(5.)])])
        services.link.connect(make_settings('192.0.2.5'))
        settle(services, lambda: services.link.sample is not None)
        recording = services.capture.start_recording()
        services.link.disconnect()
        self.assertEqual(services.link.state, 'disconnected')
        self.assertIsNotNone(services.link.sample)
        self.assertFalse(recording.active)
        self.assertIn('Save it to keep it', recording.stop_reason)
        self.assertIs(services.capture.recording, recording)
        services.link.reconnect()
        self.assertIsNone(services.link.sample)

    @proves('VIEW-08')
    def test_another_robot_clears_the_live_mounting_correction(self):
        services = self.services([FakeClient([sample()]) for _ in range(3)])
        services.link.connect(make_settings('192.0.2.5'))
        services.mountings.set(LIVE, (0., .5))
        services.mountings.set('recording:a', (1., 0.))
        services.link.disconnect()
        services.link.reconnect()
        self.assertEqual(services.mountings.get(LIVE), (0., .5))
        services.link.disconnect()
        services.link.connect(make_settings('192.0.2.6'))
        self.assertIsNone(services.mountings.get(LIVE))
        self.assertEqual(services.mountings.get('recording:a'), (1., 0.))


class StreamTests(unittest.TestCase):
    """The reconnect policy, on a clock that only advances while the stream waits."""

    def run_stream(self, *clients, steady=0.):
        rates, waits, now = [], [], [100.]
        clients = list(clients)

        class Job:
            events = []
            def check(self): pass
            def on_cancel(self, close): pass
            def emit(self, *event): self.events.append(event)
            def wait(self, seconds):
                waits.append(seconds)
                now[0] += seconds

        def open_client(_ip, rate):
            rates.append(rate)
            now[0] += steady
            return clients.pop(0) if len(clients) > 1 else clients[0]
        stream = live_stream.LiveStream('192.0.2.5', open_client, lambda sample: None)
        with patch.object(live_stream.time, 'monotonic', lambda: now[0]), self.assertRaises(OSError) as caught:
            stream.run(Job())
        return stream, rates, waits, str(caught.exception)

    @proves('VIEW-12')
    def test_a_dropped_stream_reopens_and_slows_down_when_it_drops_again(self):
        drop = ConnectionError('Robot closed the RTDE connection.')
        _stream, rates, _waits, message = self.run_stream(
            *(FakeClient([sample()], then=drop) for _ in range(5)), FakeClient([], refuse=OSError('unreachable')))
        self.assertEqual(rates[:5], [125., 125., 50., 25., 10.])
        self.assertIn('Reconnecting failed for 60 s', message)

    @proves('VIEW-12')
    def test_a_robot_that_accepts_and_drops_is_not_hammered(self):
        drop = ConnectionError('dropped')
        _stream, rates, waits, _message = self.run_stream(FakeClient([sample()], then=drop), FakeClient([], then=drop))
        self.assertTrue(all(wait >= 2. for wait in waits))
        self.assertLessEqual(len(rates), 32)  # 60 seconds, at most one attempt every 2 seconds

    @proves('VIEW-12')
    def test_a_robot_that_never_streamed_fails_at_once(self):
        _stream, rates, waits, message = self.run_stream(FakeClient([], then=ConnectionError('no RTDE v2')))
        self.assertEqual((rates, waits, message), ([125.], [], 'no RTDE v2'))

    @proves('VIEW-11')
    def test_silence_for_the_data_timeout_is_a_lost_connection(self):
        *_, message = self.run_stream(FakeClient([sample()], then=TimeoutError('No RTDE data from the robot for 60 s.')))
        self.assertIn('60 s', message)
