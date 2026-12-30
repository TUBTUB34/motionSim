"""The Live monitor against a robot on the loopback interface: charts, recording and leaving with unsaved work."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from armchair.adapters.recordings import load_recording
from armchair.application.robot_link import make_settings
from armchair.desktop.pages import live as live_page
from armchair.desktop.pages.live import PER_JOINT, VIEWS
from armchair.desktop.viewer import live_readouts
from armchair.domain.live_channels import TIMESTAMP
from armchair.domain.live_signals import SIGNALS, TCP_SIGNALS
from tests.rebuild.fakes import FakeRobotFiles, needs_window, open_shell, run_window
from tests.rebuild.mock_robot import mock_robot
from tests.spec import proves


@needs_window
class LiveCase(unittest.TestCase):
    def setUp(self):
        self.robot = self.enterContext(mock_robot('UR10e'))
        self.shell = self.enterContext(open_shell(FakeRobotFiles(), self.robot.client))
        self.services, self.link = self.shell.services, self.shell.services.link
        self.capture = self.services.capture
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.page = self.shell.show('live')

    def wait(self, condition, timeout=10.):
        self.assertTrue(run_window(self.shell, condition, timeout), 'timed out')

    def connect(self):
        self.link.connect(make_settings('127.0.0.1', model='UR10e'))
        self.wait(lambda: self.link.sample is not None and self.page.record_button.instate(['!disabled']))

    def record(self, samples=5):
        self.page.record_button.invoke()
        recording = self.capture.recording
        self.wait(lambda: recording.samples >= samples)
        return recording

    def shown_until(self):
        """The newest charted base positions."""
        _header, line = self.page.charts.charts.panels[0].lines[0]
        return tuple(line.get_ydata()[-3:])


class ChartTests(LiveCase):
    def setUp(self):
        super().setUp()
        self.connect()

    @proves('MON-01')
    def test_charts_follow_the_stream_for_the_chosen_signals_joints_and_window(self):
        page, charts = self.page, self.page.charts.charts
        self.wait(lambda: page.state_label.cget('text').startswith('Live · UR10e · 127.0.0.1'))
        self.assertEqual([panel.metric for panel in charts.panels], [*SIGNALS, *TCP_SIGNALS])
        self.wait(lambda: len(charts.panels[0].lines[0][1].get_xdata()) > 5)
        shown = self.shown_until()
        self.wait(lambda: self.shown_until() != shown)
        for name, seconds in (('10 s', 10.), ('120 s', 120.)):
            page.window.set(name)
            page._show_window()
            self.assertEqual(charts.axes[0].get_xlim(), (-seconds, 0.))
        for joint in (0, 1, 3, 4, 5):
            page.joints[joint].set(False)
        for name, metrics in VIEWS.items():
            page.view.set(name)
            page.rebuild_charts()
            self.assertEqual([(panel.metric, panel.joints) for panel in charts.panels],
                             [(metric, None if metric in TCP_SIGNALS else (2,)) for metric in metrics])

    @proves('MON-02')
    def test_the_selection_survives_every_arrangement(self):
        page, charts = self.page, self.page.charts.charts
        page.joints[0].set(False)
        self.assertTrue(page.scale_check.instate(['disabled']))
        for layout, count in ((PER_JOINT, 5 * 5 + 2), ('Combined', 7)):
            page.layout.set(layout)
            page.shared_scale.set(layout == PER_JOINT)
            page.rebuild_charts()
            self.assertEqual(len(charts.axes), count)
            self.assertEqual({joint for panel in charts.panels for joint in panel.joints or ()}, {1, 2, 3, 4, 5})
            self.assertEqual(page.scale_check.instate(['disabled']), layout != PER_JOINT)
        page.layout.set(PER_JOINT)
        page.rebuild_charts()
        self.shell.root.update()
        self.assertLess(page.charts.plot.yview()[1], 1)  # panels keep a readable height and scroll
        page.charts.scroll('moveto', 1)
        self.wait(lambda: charts.axes[-1].get_visible() and charts.panels[-1].background is not None)
        page.view.set('Position')
        page.rebuild_charts()
        self.assertEqual([panel.joints for panel in charts.panels], [(1,), (2,), (3,), (4,), (5,)])

    @proves('MON-03')
    def test_freezing_holds_the_charts_while_data_and_recording_continue(self):
        self.wait(lambda: self.capture.received > 10)
        recording = self.record()
        self.page.freeze_button.invoke()
        self.assertEqual(self.page.freeze_button.cget('text'), 'Resume')
        frozen, received, recorded = self.shown_until(), self.capture.received, recording.samples
        newest = self.page.frozen[TIMESTAMP][-1]
        self.wait(lambda: self.capture.received > received + 20 and recording.samples > recorded + 20)
        self.assertEqual(self.shown_until(), frozen)
        self.page.rebuild_charts()  # another arrangement shows the same moment
        self.assertEqual((self.shown_until(), self.page.frozen[TIMESTAMP][-1]), (frozen, newest))
        self.page.freeze_button.invoke()
        self.wait(lambda: self.shown_until() != frozen)

    @proves('MON-04', 'NFR-10')
    def test_tiles_show_tcp_values_or_say_what_is_missing(self):
        page, tiles = self.page, self.page.readouts.tiles
        self.wait(lambda: tiles['tcp_acceleration'].cget('text').endswith(' m/s²'))
        self.assertEqual(tiles['tcp_speed'].cget('text'), '0.500 m/s')
        self.assertIn('derived', page.charts.charts.axes[-1].get_title(loc='left'))
        page.tcp_buttons['rotation'].invoke()
        self.wait(lambda: tiles['tcp_speed'].cget('text') == '57.3 °/s')
        page.readouts.show_values(('Unavailable', 'Unavailable'), True)
        self.assertEqual(tiles['tcp_speed'].cget('text'), 'Unavailable')
        self.link.disconnect()
        self.robot.silent = True
        self.link.reconnect()  # nothing of the earlier session is shown as this one's
        self.wait(lambda: tiles['tcp_speed'].cget('text') == '—' and tiles['robot'].cget('text') == '—')
        self.assertEqual(set(page.readouts.table.item('Base', 'values')), {'—'})

    @proves('NFR-08')
    def test_readouts_refresh_at_5_hz_while_every_sample_is_received(self):
        shown = []
        with patch.object(live_readouts.LiveReadouts, 'show_values',
                          lambda *_args: shown.append(self.capture.received)):
            start, started = self.capture.received, time.monotonic()
            self.wait(lambda: self.capture.received >= start + 80)
            seconds = time.monotonic() - started  # about two; many more on a busy computer
        self.assertGreaterEqual(len(shown), 5)
        self.assertLess(len(shown) / seconds, 6.5)
        self.assertGreaterEqual(self.link.sample.timestamp, self.capture.snapshot(1., ())[TIMESTAMP][0])


class RecordingTests(LiveCase):
    @proves('MON-09')
    def test_recording_before_any_data_is_refused_with_a_reason(self):
        self.assertTrue(self.page.record_button.instate(['disabled']))
        self.page.toggle_recording()
        self.assertIn('No live data yet', self.page.status.get())
        self.assertIsNone(self.capture.recording)

    @proves('MON-05', 'MON-06')
    def test_record_across_pages_save_and_open(self):
        self.connect()
        page = self.page
        self.assertFalse(page.save_button.winfo_manager())
        recording = self.record()
        self.shell.show('logs')
        samples = recording.samples
        self.wait(lambda: recording.samples > samples + 20)
        self.shell.show('live')
        page.record_button.invoke()
        self.assertFalse(recording.active)
        self.assertTrue(page.save_button.winfo_manager() and page.discard_button.winfo_manager())
        page.note.set('Cycle after gripper change')
        target = self.folder / 'cell2-live.zip'
        with patch.object(live_page.filedialog, 'asksaveasfilename', return_value=str(target)) as ask:
            page.save_button.invoke()
        self.assertEqual(Path(ask.call_args.kwargs['initialdir']), self.services.workspace.path('flights'))
        self.wait(lambda: page.saved_path is not None)
        report = load_recording(target)
        self.assertEqual((report.model, report.sample_count), ('UR10e', recording.samples))
        self.assertEqual((report.metadata['notes'], report.metadata['robot_address']),
                         ('Cycle after gripper change', '127.0.0.1'))
        self.assertFalse([name for name in report.columns if 'TCP acceleration' in name])
        self.assertEqual((self.capture.recording, page.note.get()), (None, ''))
        self.assertFalse(recording.path.exists())
        self.assertIn('Saved · cell2-live.zip', page.record_label.cget('text'))
        page.open_button.invoke()
        self.assertEqual(self.shell.active, 'flights')
        self.wait(lambda: self.services.playback.report is not None)
        self.assertEqual(self.services.playback.report.path, target.resolve())

    @proves('MON-06')
    def test_a_failed_save_keeps_the_recording(self):
        self.connect()
        recording = self.record()
        self.page.toggle_recording()
        target = self.folder / 'missing' / 'x.zip'
        with (patch.object(live_page.filedialog, 'asksaveasfilename', return_value=str(target)),
              patch.object(type(recording), 'save', side_effect=OSError('disk full'))):
            self.page.save_recording()
            self.wait(lambda: 'disk full' in self.page.status.get())
        self.assertIs(self.capture.recording, recording)
        self.assertTrue(self.page.save_button.instate(['!disabled']))

    @proves('MON-06')
    def test_a_recording_keeps_the_robot_it_came_from(self):
        self.connect()
        self.record()
        self.link.disconnect()
        with patch.object(self.services.link, 'settings', make_settings('192.0.2.7', model='UR3e')):
            target = self.folder / 'first.zip'
            with patch.object(live_page.filedialog, 'asksaveasfilename', return_value=str(target)):
                self.page.save_recording()
            self.wait(lambda: self.page.saved_path is not None)
        report = load_recording(target)
        self.assertEqual((report.model, report.metadata['robot_address']), ('UR10e', '127.0.0.1'))

    @proves('MON-08')
    def test_a_recording_spans_a_reopened_stream_and_ends_with_the_connection(self):
        self.connect()
        recording = self.record()
        self.link._stream._connected_at = time.monotonic()  # a stream this young waits 2 s before it reopens
        self.robot.drop()
        self.wait(lambda: 'Reconnecting · UR10e' in self.page.state_label.cget('text'))
        samples = recording.samples
        self.wait(lambda: recording.samples > samples + 10)
        self.assertEqual((recording.active, self.robot.connections), (True, 2))
        self.link.disconnect()
        self.wait(lambda: 'connection ended' in self.page.status.get())
        self.assertFalse(recording.active)
        self.assertTrue(self.page.save_button.winfo_manager())
        self.assertIn('not saved', self.page.record_label.cget('text'))

    @proves('MON-07')
    def test_a_full_recording_says_why_it_stopped(self):
        self.connect()
        with patch('armchair.adapters.recording_file.MAX_SAMPLES', 15):
            self.page.record_button.invoke()
            self.wait(lambda: not self.capture.is_recording)
        self.wait(lambda: 'size limit' in self.page.status.get())
        self.assertTrue(self.page.save_button.winfo_manager())

    @proves('MON-09')
    def test_discarding_and_closing_ask_first(self):
        self.connect()
        recording = self.record()
        self.page.toggle_recording()
        with patch.object(live_page.dialogs, 'askyesno', return_value=False) as ask:
            for action in (self.page.discard_recording, self.page.toggle_recording, self.shell.close):
                action()
                self.assertIn('has not been saved', ask.call_args.args[1])
                self.assertIs(self.capture.recording, recording)
            self.assertEqual(ask.call_count, 3)
            self.assertFalse(self.shell.closing)
        self.assertTrue(recording.path.exists())
        with patch.object(live_page.dialogs, 'askyesno', return_value=True):
            self.page.discard_button.invoke()
        self.assertIsNone(self.capture.recording)
        self.assertFalse(recording.path.exists())
