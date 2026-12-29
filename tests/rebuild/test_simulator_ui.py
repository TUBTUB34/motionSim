"""Connecting, watching and replaying in the Simulator, against a robot on the loopback interface."""
from dataclasses import replace
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import numpy as np

from armchair.application.mountings import LIVE, recording_key
from armchair.desktop.viewer.simulator_panel import LIVE_ROBOT, RECORDING
from armchair.domain.installation import InstallationData
from armchair.domain.robots import MODELS
from tests.rebuild.fakes import PASSWORD, FakeRobotFiles, needs_window, open_shell, run_window, widgets
from tests.rebuild.mock_robot import mock_robot
from tests.rebuild.recordings import flight
from tests.spec import proves


def button(parent, text):
    return next(widget for widget in widgets(parent, ttk.Button) if widget.cget('text') == text)


def installation_text(panel):
    return next(widgets(panel.installation, tk.Text)).get('1.0', 'end')


def long_flight(name='long.csv'):
    """Two seconds of recorded motion with a script line and a wall mounting."""
    report = flight(name)
    times = np.linspace(10., 12., 5)
    return replace(report, timestamps=times, time=times - times[0],
                   installation=InstallationData(mounting=(0., 1.5708)),
                   columns={**report.columns, 'Script control line': np.full(5, 7.)})


@needs_window
class SimulatorCase(unittest.TestCase):
    def setUp(self):
        self.robot = self.enterContext(mock_robot('UR10e'))
        self.files = FakeRobotFiles()
        self.shell = self.enterContext(open_shell(self.files, self.robot.client))
        self.services, self.link = self.shell.services, self.shell.services.link
        self.page = self.shell.show('simulator', connection=True)

    def wait(self, condition, timeout=10.):
        self.assertTrue(run_window(self.shell, condition, timeout), 'timed out')

    def connect(self, **values):
        for name, value in {'ip': '127.0.0.1', 'model': 'UR10e', **values}.items():
            self.page.setup.values[name].set(value)
        button(self.page.setup, 'Connect to robot').invoke()

    def connected(self, **values):
        self.connect(**values)
        self.wait(lambda: self.link.sample is not None)

    @property
    def view(self):
        return self.page.simulator.live.view


class ConnectionTests(SimulatorCase):
    @proves('CON-01', 'VIEW-01')
    def test_an_address_and_a_model_are_enough(self):
        self.assertIn('Payload info will not be loaded', self.page.setup.password_notice.cget('text'))
        self.robot.silent = True
        self.connect()
        self.wait(lambda: self.view is not None and self.view.winfo_viewable())
        self.assertTrue(any('Waiting for live joint positions' in self.view.itemcget(item, 'text')
                            for item in self.view.find_withtag('scene') if self.view.type(item) == 'text'))
        self.assertEqual((self.view.rendered_triangles, self.view.itemcget('mesh', 'state')), (0, 'hidden'))
        self.robot.silent = False
        self.wait(lambda: self.view.rendered_triangles > 1000)
        first = self.view.sample.joints
        self.wait(lambda: self.view.sample.joints != first)
        self.assertEqual((self.view.model, self.view.itemcget('mesh', 'state')), ('UR10e', 'normal'))
        panel = self.page.simulator.live
        self.wait(lambda: panel.joints.cget('text').count('°') == 6)
        self.assertIn('Payload info will not be loaded', installation_text(panel))
        self.assertEqual(self.files.credentials, [])
        self.assertEqual(tuple(self.services.preferences.addresses), ('127.0.0.1',))
        self.assertIn('UR10e  ·  127.0.0.1', self.page.robot_label.cget('text'))

    @proves('CON-03')
    def test_an_invalid_field_is_named_and_marked_before_any_connection(self):
        form = self.page.setup
        for field, value, message in (('ip', 'robot.local', 'Enter a valid robot IP address'),
                                      ('installation', 'a/b', 'Enter a filename'),
                                      ('directory', 'programs', 'must be an absolute robot path')):
            with self.subTest(field):
                self.connect(**{field: value})
                self.assertIn(message, form.error.cget('text'))
                self.assertEqual([name for name, entry in form.fields.items() if entry.instate(['invalid'])], [field])
                form.values[field].set('')
                self.assertFalse(form.fields[field].instate(['invalid']))
        self.assertEqual((self.link.state, self.robot.connections), ('offline', 0))
        self.assertFalse(self.services.preferences.addresses)

    @proves('CON-05')
    def test_an_installation_problem_is_explained_beside_live_data(self):
        self.files.refuse = ConnectionError(f'login {PASSWORD} refused')
        self.connected(password=PASSWORD)
        panel = self.page.simulator.live
        self.wait(lambda: 'Installation not loaded' in installation_text(panel))
        text = installation_text(panel)
        self.assertIn('login [redacted] refused', text)
        self.assertIn('Showing robot base coordinates', text)
        self.wait(lambda: self.link.fresh and self.view.rendered_triangles > 0)
        self.services.capture.start_recording()
        self.wait(lambda: self.services.capture.recording.samples > 3)

    @proves('CON-09', 'VIEW-11')
    def test_disconnecting_keeps_the_labelled_pose_and_reconnecting_starts_afresh(self):
        self.connected()
        recording = self.services.capture.start_recording()
        self.wait(lambda: recording.samples > 3 and self.view.rendered_triangles > 0)
        self.page.connect_button.invoke()
        pose = self.view.sample
        self.assertFalse(recording.active)
        self.assertIs(self.services.capture.recording, recording)
        self.wait(lambda: self.view.stream_state == 'Disconnected · Last received pose')
        self.assertGreater(self.view.rendered_triangles, 0)
        self.wait(lambda: 'Last received pose retained' in self.page.status_label.cget('text'))
        self.assertEqual(self.page.connect_button.cget('text'), 'Reconnect')
        self.page.connect_button.invoke()
        self.assertIsNone(self.view.sample)  # nothing of the earlier session is shown as this one's
        self.wait(lambda: self.link.state == 'live' and self.view.sample is not None)
        self.assertGreater(self.view.sample.timestamp, pose.timestamp)
        self.assertEqual(self.robot.connections, 2)

    @proves('CON-14')
    def test_saved_addresses(self):
        form, preferences = self.page.setup, self.services.preferences
        logs = self.shell.page('logs')
        for typed in ('2001:DB8:0::1', ' 2001:db8::1 '):
            form.values['ip'].set(typed)
            button(form, 'Save IP').invoke()
        self.assertEqual((list(preferences.addresses), form.values['ip'].get()), (['2001:db8::1'], '2001:db8::1'))
        lists = [field for field in widgets(self.shell.root, ttk.Combobox) if '2001:db8::1' in field.cget('values')]
        self.assertTrue(any(str(field).startswith(str(logs)) for field in lists))
        self.connected()
        self.assertEqual(set(preferences.addresses), {'2001:db8::1', '127.0.0.1'})
        button(form, 'Forget').invoke()
        self.assertEqual((list(preferences.addresses), self.link.active), (['2001:db8::1'], True))
        self.assertTrue(form.forget_button.instate(['disabled']))
        for number in range(1, 50):
            preferences.add_address(f'192.0.2.{number}')
        full = list(preferences.addresses)
        form.values['ip'].set('192.0.2.200')
        button(form, 'Save IP').invoke()
        self.assertEqual((list(preferences.addresses), len(full)), (full, 50))
        self.assertIn('50', form.address_notice.cget('text'))
        # A full list is explained, and does not stop a connection.
        self.link.disconnect()
        self.connected()
        self.assertEqual(list(preferences.addresses), full)

    @proves('CON-04')
    def test_a_model_corrected_from_live_data_is_shown(self):
        self.connected(model='UR5e')
        self.wait(lambda: self.view.model in ('UR10e', 'UR12e'))
        self.assertIn('model set from live data (was UR5e)', self.page.robot_label.cget('text'))
        self.assertEqual(self.page.setup.values['model'].get(), self.view.model)


class ModelTests(SimulatorCase):
    @proves('VIEW-03')
    def test_the_size_comparison_offers_only_models_with_geometry(self):
        catalog = self.page.setup.compare_sizes()
        rows = {name: catalog.tree.item(name, 'values') for name in catalog.tree.get_children()}
        self.assertEqual(len(rows), 22)
        self.assertEqual({name for name, row in rows.items() if row[4] == 'Available'}, set(MODELS))
        self.assertEqual((rows['UR18'][2], rows['UR3e'][3]), ('950 mm', '3 kg'))
        catalog.tree.selection_set('UR3e-540')
        self.shell.root.update()
        self.assertTrue(catalog.use_button.instate(['disabled']))
        self.assertIn('reference only', catalog.details.cget('text'))
        catalog.use()
        self.assertEqual(self.page.setup.values['model'].get(), 'UR15')
        catalog.tree.selection_set('UR18')
        self.shell.root.update()
        catalog.use_button.invoke()
        self.assertEqual(self.page.setup.values['model'].get(), 'UR18')
        self.assertIn('950 mm reach', self.page.setup.model_details.cget('text'))


class ReadingTests(SimulatorCase):
    def reading(self, name):
        return self.page.readings.tree.item(name, 'values')[0]

    @proves('VIEW-09')
    def test_grouped_readings_with_units_unknown_codes_and_gaps(self):
        self.robot.values = {'safety_mode': 99, 'actual_robot_voltage': 48.5}
        self.connected()
        self.page.tabs.select(self.page.readings)
        self.assertEqual(self.page.readings.tree.get_children(), ('Controller', 'Safety', 'Motion', 'Joints', 'TCP',
                                                                  'Electrical', 'I/O', 'Tool', 'Payload'))
        self.wait(lambda: self.reading('payload') == '2.500 kg')
        self.assertEqual((self.reading('safety_mode'), self.reading('actual_robot_voltage')),
                         ('Unknown (99)', '48.500 V'))
        self.assertEqual(self.page.readings.summary['robot_mode'].cget('text'), 'Running')
        with patch.object(self.link, 'sample', replace(self.link.sample, telemetry={'payload': 0.})):
            self.page.readings.refresh()
        self.assertEqual((self.reading('payload'), self.reading('safety_status'), self.reading('safety_status_bits.2')),
                         ('0.000 kg', 'Unavailable on this controller', 'Unavailable'))
        self.assertEqual(self.page.readings.summary['safety_status'].cget('text'), 'Unavailable')

    @proves('VIEW-10')
    def test_the_program_line(self):
        self.connected()
        panel = self.page.simulator.live
        for line, expected in ((42, 'Running  ·  URScript line 42'), (0, 'No thread currently controls robot motion')):
            self.robot.values = {'script_control_line': line}
            self.wait(lambda: expected in panel.program.cget('text'))
        with patch.object(self.link, 'sample', replace(self.link.sample, telemetry={'runtime_state': 1})):
            panel.refresh()
            self.assertIn('Stopped  ·  URScript line unavailable on this controller', panel.program.cget('text'))
        self.assertTrue(any('Different from the PolyScope program-tree line' in label.cget('text')
                            for label in widgets(panel, ttk.Label)))

    @proves('VIEW-11')
    def test_received_rate_and_a_slow_link(self):
        self.connected()
        status = self.page.status_label
        self.wait(lambda: ' fps' in status.cget('text') and 'measuring' not in status.cget('text'))
        self.assertTrue(5 < self.link.fps < 60, self.link.fps)  # about 40 Hz sent, though 125 Hz was requested
        self.robot.silent = True
        self.wait(lambda: 'Slow link' in status.cget('text'))
        self.assertIn('Still connected', status.cget('text'))
        self.wait(lambda: self.view.stream_state == 'Slow link · Last received pose')
        self.assertTrue(self.page.simulator.live.program.cget('text').startswith('Last received · '))
        self.robot.silent = False
        self.wait(lambda: self.view.stream_state == 'Live joint geometry')
        self.assertEqual(self.robot.connections, 1)

    @proves('VIEW-12')
    def test_a_dropped_stream_is_reopened_and_said(self):
        self.connected()
        self.robot.drop()
        status = self.page.status_label
        self.wait(lambda: 'The robot closed the data stream' in status.cget('text'))
        self.wait(lambda: 'Stream reopened 1×' in status.cget('text'))
        self.assertEqual((self.link.state, self.robot.connections), ('live', 2))


class PlaybackTests(SimulatorCase):
    def setUp(self):
        super().setUp()
        self.report, self.playback = long_flight(), self.services.playback
        self.playback.load(self.report)

    @proves('FLT-10')
    def test_full_size_playback_shares_the_playhead_while_live_data_continues(self):
        self.connected()
        self.playback.seek(.5)
        self.shell.show('simulator', playback=True)
        panel = self.page.simulator.recorded
        self.assertEqual(self.page.simulator.source.get(), RECORDING)
        self.wait(lambda: panel.view.rendered_triangles > 0)
        self.assertIn('long.csv', panel.caption.cget('text'))
        self.assertEqual((panel.controls.clock.cget('text'), panel.script_line.cget('text')),
                         ('0.500 / 2.000 s', 'Script line 7'))
        self.assertEqual(panel.view.sample.joints, self.playback.sample().joints)
        received, live = self.services.capture.received, self.view.sample
        panel.controls.play.invoke()
        self.wait(lambda: self.playback.elapsed > .8)
        self.assertGreater(float(panel.controls.scrubber.get()), .8)
        self.assertGreater(self.services.capture.received, received)
        self.assertIsNot(self.view.sample, live)
        panel.controls.scrubber.set(1.25)
        self.wait(lambda: abs(self.playback.elapsed - 1.25) < .01)
        self.playback.play()
        self.page.simulator.source.set(LIVE_ROBOT)
        self.page.simulator.source.event_generate('<<ComboboxSelected>>')
        paused = self.playback.elapsed
        self.assertFalse(self.playback.playing)
        self.wait(lambda: self.view.winfo_viewable() and not self.view._stale)
        self.assertEqual(self.playback.elapsed, paused)
        self.assertAlmostEqual(paused, 1.25, delta=.2)

    @proves('FLT-10')
    def test_a_gap_or_an_unknown_model_is_said_instead_of_drawn(self):
        self.shell.show('simulator', playback=True)
        panel = self.page.simulator.recorded
        self.shell.root.update()
        with patch.object(self.playback, 'sample', return_value=None):
            self.playback.seek(1.)
        self.assertIn('recording gap', panel.notice.cget('text'))
        self.assertFalse(panel.view.winfo_manager())
        self.playback.seek(.5)
        self.assertTrue(panel.view.winfo_manager())
        self.playback.load(replace(self.report, model=None))
        self.assertIn('geometry cannot be inferred', panel.notice.cget('text'))
        self.assertIsNone(panel.view)

    @proves('VIEW-14')
    def test_the_separate_window_shares_connection_and_playhead(self):
        self.connected()
        self.page.open_window()
        window = self.page.window
        self.wait(lambda: window.panel.live.view.rendered_triangles > 0)
        self.assertEqual(self.robot.connections, 1)
        self.wait(lambda: '127.0.0.1' in window.panel.live.caption.cget('text'))
        self.shell.show('logs')  # other work in the main window
        shown = window.panel.live.view.sample
        self.wait(lambda: window.panel.live.view.sample is not shown)
        window.panel.show(RECORDING)
        self.playback.seek(1.5)
        self.wait(lambda: window.panel.recorded.view.rendered_triangles > 0)
        self.assertEqual(window.panel.recorded.controls.clock.cget('text'), '1.500 / 2.000 s')
        self.assertEqual(self.page.simulator.recorded.controls.clock.cget('text'), '1.500 / 2.000 s')
        window.panel.recorded.controls.scrubber.set(.25)
        self.wait(lambda: self.playback.elapsed == .25)
        self.page.open_window()
        self.assertIs(self.page.window, window)

    @proves('VIEW-08')
    def test_the_mounting_controls_follow_the_robot_that_is_shown(self):
        self.connected()
        controls = self.page.simulator.mounting
        controls.step(0, 45)
        self.assertEqual(controls.key, LIVE)
        self.page.simulator.show(RECORDING)
        saved = controls.angles[1].get()
        self.assertEqual((controls.angles[0].get(), round(float(saved))), ('0', 90))
        controls.step(1, 45)
        self.assertIsNotNone(self.services.mountings.get(recording_key(self.report)))
        self.playback.load(long_flight('other.csv'))
        self.assertEqual(controls.angles[1].get(), saved)
        self.assertAlmostEqual(self.services.mountings.get(LIVE)[0], np.pi / 4)
