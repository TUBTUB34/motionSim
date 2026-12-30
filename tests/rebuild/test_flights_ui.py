import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from armchair.application.robot_link import make_settings
from armchair.domain.installation import InstallationData
from tests.rebuild.fakes import needs_window, open_shell, run_window
from tests.rebuild.recordings import flight, recording_zip
from tests.spec import proves

PAGE = 'armchair.desktop.pages.flights.filedialog'


def stopped():
    """A recording with a script, a TCP path and a protective stop from 20 ms on."""
    report = flight()
    report.columns['Safety mode'] = np.array([1., 1., 3., 3., 3.])
    report.columns['Script control line'] = np.array([20., 21., 20., 80., np.nan])
    for axis, value in zip('xyz', (.3, -.2, .5)):
        report.columns[f'Actual TCP pose {axis} [m]'] = np.linspace(value, value + .01, 5)
    report.script = '\n'.join(f'statement_{number}()' for number in range(1, 91))
    return report


@needs_window
class FlightsPageTests(unittest.TestCase):
    def setUp(self):
        self.shell = self.enterContext(open_shell())
        self.services = self.shell.services
        self.playback = self.services.playback
        self.folder = self.services.workspace.path('flights')

    def open(self, report=None):
        self.page = self.shell.show('flights')
        self.wait()
        if report is not None:
            self.playback.load(report)
            self.follow()
        return self.page

    def wait(self):
        self.assertTrue(run_window(self.shell, lambda: self.page._scan is None and self.page._load is None))
        self.follow()

    def follow(self):
        run_window(self.shell, lambda: not self.page._new_report and not self.page._moved)
        self.shell.root.update()

    def save(self, name, **options):
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / name
        path.write_bytes(recording_zip(**options))
        return path

    def seek(self, elapsed):
        self.playback.seek(elapsed)
        self.follow()

    def pick(self, combo, value):
        combo.set(value)
        combo.event_generate('<<ComboboxSelected>>')
        self.follow()

    def listed(self):
        tree = self.page.list.tree
        return {tree.item(day, 'text'): [tree.item(row, 'text') for row in tree.get_children(day)]
                for day in tree.get_children()}

    def chosen(self):
        """The text of the marked recording."""
        tree = self.page.list.tree
        return ''.join(tree.item(row, 'text') for row in tree.selection())

    def current_script(self):
        ranges = self.page.script.text.tag_ranges('current')
        return self.page.script.text.get(*ranges).split()[-1] if ranges else None

    @proves('FLT-01', 'WRK-06')
    def test_an_empty_project_says_what_to_do_and_creates_nothing(self):
        page = self.open()
        self.assertIn('No flight recordings in this project yet', page.status.get())
        self.assertEqual(page.list.title.cget('text'), '0 IN THIS PROJECT')
        self.assertEqual([str(control.cget('state')) for control in (page.export_button, page.controls.play)],
                         ['disabled'] * 2)
        self.assertFalse(self.folder.exists())
        page.open_simulator()
        self.assertIn('Load a flight recording', page.status.get())

    @proves('FLT-01', 'FLT-02')
    def test_choosing_a_recording_switches_everything_to_it(self):
        self.save('recording20260402_10_00_00.zip')
        self.save('recording20260401_09_30_00.zip', headers=['Timestamp [s]', *(f'Actual position j{joint} [rad]' for joint in range(6))],
                  rows=[[1, *[.5] * 6], [1.002, *[.6] * 6]],
                  context={'metadata.json': '{"model": "UR5e"}',
                           'summary.log': 'Current Program Name: App_Dough\n',
                           'files/polyscope.in.memory.program.script': 'def second():\nend'})
        page = self.open()
        self.assertEqual(self.listed(), {'Thursday 2 April 2026': ['10:00:00'],
                                         'Wednesday 1 April 2026': ['09:30:00 · App_Dough']})
        self.assertEqual(self.playback.report.name, 'recording20260402_10_00_00.zip')
        self.seek(.001)
        page.list.tree.selection_set(str(page.list.recordings[1].path))
        self.assertTrue(run_window(self.shell, lambda: self.playback.report.name.startswith('recording20260401')))
        self.wait()
        report = self.playback.report
        self.assertEqual((report.name, self.playback.elapsed, self.chosen()), ('recording20260401_09_30_00.zip', 0.,
                                                                               '09:30:00 · App_Dough'))
        self.assertIs(page.charts.charts.report, report)
        self.assertIn('second', page.script.text.get('1.0', 'end'))
        self.assertIn('UR5e', page.headline.get())
        self.assertEqual(page.recording.robot.model, 'UR5e')
        self.assertIn('Sample 1 of 2', page.recording.sample.cget('text'))
        self.assertIn(report.name, self.services.summaries['Flight reports'])

    @proves('FLT-02', 'FLT-03')
    def test_an_unreadable_file_says_why_and_keeps_the_previous_recording(self):
        self.save('a.zip')
        page = self.open()
        report = self.playback.report
        bad = self.save('bad.zip', headers=['Timestamp [s]', 'x', 'x'], rows=[[1, 2, 3]])
        with patch(f'{PAGE}.askopenfilename', return_value=str(bad)):
            page.open_file()
        self.assertEqual(str(page.export_button.cget('state')), 'disabled')
        self.wait()
        self.assertEqual(page.status.get(), 'Could not load recording: Telemetry contains duplicate named columns. '
                                            '· Previous flight retained.')
        self.assertIs(self.playback.report, report)
        self.assertEqual((self.chosen()[-1:], str(page.export_button.cget('state'))), ('a', 'normal'))
        self.assertIs(page.charts.charts.report, report)

    @proves('FLT-02', 'FLT-16')
    def test_only_the_last_choice_loads_and_another_project_starts_empty(self):
        first, second = self.save('a.zip'), self.save('b.zip')
        page = self.open()
        page.open_recording(first)
        page.open_recording(second)
        self.wait()
        self.assertEqual(self.playback.report.name, 'b.zip')
        page.open_recording(first)
        self.services.workspace.switch('Cell 7', create=True)
        self.wait()
        self.assertIsNone(self.playback.report)
        self.assertEqual((page.list.recordings, self.chosen(), page.charts.charts.axes), ([], '', []))

    @proves('FLT-13', 'FLT-01')
    def test_a_new_download_is_listed_without_interrupting_playback(self):
        self.save('a.zip')
        page = self.open(flight())
        self.playback.seek(.01)
        report, drawn = self.playback.report, page.charts.charts.axes
        self.playback.set_speed(.25)
        self.playback.play()
        self.save('downloaded.zip')
        with patch.object(self.playback, 'tick'):  # 40 ms of recording would end before the scan does
            self.services.archives.changed.emit()
            self.wait()
        self.assertEqual({row.split(' · ')[-1] for row in sum(self.listed().values(), [])}, {'a', 'downloaded'})
        self.assertEqual(self.chosen(), '', 'the open recording is from elsewhere')
        self.assertEqual((self.playback.report, self.playback.playing, page.charts.charts.axes), (report, True, drawn))

    @proves('FLT-07')
    def test_a_stop_can_be_chosen_and_shows_what_was_recorded(self):
        page = self.open(stopped())
        self.assertEqual(page.file_note.get(), 'example.csv')  # loaded elsewhere, for example in the simulator
        self.assertIn('1 recorded protective stop ·', page.status.get())
        panel = page.recording
        self.assertEqual(panel.events_title.cget('text'), 'Protective stop evidence')
        self.assertEqual(panel.events['values'][0], 'Protective stop · 0.020 s')
        self.playback.play()
        panel.events.current(0)
        panel.events.event_generate('<<ComboboxSelected>>')
        self.follow()
        self.assertFalse(self.playback.playing)
        self.assertAlmostEqual(self.playback.elapsed, .02)
        self.assertIn('Highest current', panel.evidence.cget('text'))
        self.assertIn('Sample 3 of 5 · 10.020 s', panel.sample.cget('text'))
        self.assertEqual({line.get_xdata()[0] for line in page.charts.charts.playheads}, {10.02})

    @proves('FLT-04', 'FLT-06')
    def test_tabs_zoom_axis_and_degrees(self):
        page = self.open(stopped())
        panel, charts = page.charts, page.charts.charts
        panel.tabs['Current'].invoke()
        self.assertEqual(panel.tabs['Current'].cget('style'), 'TabActive.TButton')
        self.assertEqual([text for text, _color, _dashed in charts.legend], ['Actual Current'])
        self.seek(.02)
        panel.navigate(lambda: charts.zoom(.5))
        np.testing.assert_allclose(charts.window(), (10.01, 10.03))
        self.shell.root.update()
        self.assertEqual(panel.view_info.get(), 'Showing 0.01–0.03 s of 0.04 s')
        buttons = [child for child in panel.winfo_children()[-1].winfo_children() if 'text' in child.keys()]
        next(button for button in buttons if button.cget('text') == 'Reset zoom').invoke()
        self.assertEqual(charts.window(), (10., 10.04))
        panel.tabs['Position'].invoke()
        panel.degrees.set(True)
        panel.redraw()
        self.follow()
        self.assertAlmostEqual(charts.axes[0].lines[0].get_ydata()[-1], math.degrees(.01))
        self.assertEqual(page.recording.joints.heading('actual')['text'], 'Actual °')
        self.assertEqual(page.recording.joints.set('Base', 'actual'), '0.2865')
        panel.bands['Safety mode'].invoke()
        self.assertEqual(panel.state_band.get(), '')
        self.assertEqual({line.get_xdata()[0] for line in charts.playheads}, {10.02})  # kept through every redraw

    @proves('FLT-06')
    def test_clicking_and_hovering_move_the_playhead(self):
        page = self.open(flight())
        axis = page.charts.charts.axes[0]
        self.playback.play()
        page.charts._hover(SimpleNamespace(inaxes=axis, xdata=10.03))
        self.assertTrue(self.playback.playing)  # hovering does not disturb replay
        page.charts._click(SimpleNamespace(inaxes=axis, xdata=10.02, button=1))
        self.assertFalse(self.playback.playing)
        self.assertAlmostEqual(self.playback.elapsed, .02)
        page.charts._last_hover = 0
        page.charts._hover(SimpleNamespace(inaxes=axis, xdata=10.01))
        self.assertAlmostEqual(self.playback.elapsed, .01)
        page.charts._last_hover = 0
        page.charts._hover(SimpleNamespace(inaxes=None, xdata=None))
        self.assertAlmostEqual(self.playback.elapsed, .01)

    @proves('FLT-05')
    def test_comparing_joints_keeps_selection_and_time(self):
        page = self.open(flight())
        panel, charts = page.charts, page.charts.charts
        self.seek(.02)
        self.pick(panel.mode_choice, 'Compare joints')
        self.assertTrue(panel.comparison.winfo_ismapped())
        self.assertTrue(panel.tabs['All readings'].instate(['disabled']))
        panel.tabs['Torque'].invoke()
        panel.series.set('Target')
        panel.compared[2].set(False)
        panel.redraw()
        self.follow()
        self.assertEqual(len(charts.axes), 1)
        self.assertIn('Wrist 3 — 52 Nm', page.recording.reading.cget('text'))
        self.assertNotIn('Elbow', page.recording.reading.cget('text'))
        self.assertTrue(panel.scale_choice.instate(['disabled']))
        panel.layout.set('Separate joints')
        panel.redraw()
        self.follow()
        self.assertEqual(len(charts.axes), 5)
        self.assertFalse(panel.compared[2].get())
        self.assertAlmostEqual(self.playback.elapsed, .02)
        self.assertEqual({line.get_xdata()[0] for line in charts.playheads}, {10.02})
        self.assertLess(panel.plot.yview()[1], 1)  # five charts scroll instead of shrinking
        self.pick(panel.mode_choice, 'Joint · Elbow')
        self.assertFalse(panel.comparison.winfo_ismapped())
        self.assertEqual((panel.focus.get(), len(charts.axes)), ('Position', 1))
        self.assertIn('Elbow', charts.axes[0].get_title(loc='left'))

    @proves('FLT-08')
    def test_replay_moves_robot_readouts_and_script_together(self):
        page = self.open(stopped())
        self.assertEqual(self.current_script(), 'statement_20()')
        page.controls.scrubber.set(.03)
        self.follow()
        self.shell.root.update()
        self.assertAlmostEqual(self.playback.elapsed, .03)
        self.assertEqual((page.script.position.cget('text'), self.current_script()),
                         ('Script line 80', 'statement_80()'))
        self.assertIsNotNone(page.script.text.bbox('80.0'))  # scrolled into view
        self.assertIn('Sample 4 of 5', page.recording.sample.cget('text'))
        self.assertAlmostEqual(page.recording.robot.sample.joints[0], .0075)
        self.assertEqual(page.controls.clock.cget('text'), '0.030 / 0.040 s')
        self.seek(.04)
        self.assertEqual((page.script.position.cget('text'), self.current_script()), ('Script line unavailable', None))
        page.controls.restart.invoke()
        self.pick(page.controls.speed, '0.25×')
        self.assertEqual(self.playback.timeline.speed, .25)
        page.controls.play.invoke()
        self.assertTrue(run_window(self.shell, lambda: self.playback.elapsed > 0 and not self.playback.playing))
        self.follow()
        self.assertEqual((self.playback.elapsed, page.controls.play.cget('text')),
                         (self.playback.report.duration, 'Play'))

    @proves('FLT-08')
    def test_a_gap_shows_no_robot(self):
        report = flight()
        report.break_before[2] = True
        page = self.open(report)
        self.seek(.015)
        self.assertFalse(page.recording.robot.winfo_ismapped())
        self.assertIn('No valid recorded motion', page.recording.notice.cget('text'))
        self.seek(.02)
        self.assertTrue(page.recording.robot.winfo_ismapped())

    @proves('FLT-08')
    def test_target_overlay_and_trail(self):
        page = self.open(stopped())
        panel = page.recording
        self.assertIsNone(panel.robot.ghost_joints)
        panel.target.set(True)
        panel._overlays_changed()
        self.pick(panel.trail, 'Whole recording')
        self.assertEqual((len(panel.robot.ghost_joints), len(panel.robot.trail)), (6, 5))
        self.seek(.02)
        self.pick(panel.trail, 'Last 5 s')
        self.assertEqual(len(panel.robot.trail), 3)

    @proves('FLT-09')
    def test_model_and_mounting_are_the_recordings_own(self):
        self.services.link.connect(make_settings('192.0.2.5', model='UR5e'))
        report = flight()
        report.installation = InstallationData(mounting=(.3, 1.2))
        page = self.open(report)
        self.assertEqual(page.recording.robot.model, 'UR10e')
        self.assertIn('Mounting: base 17.2°, tilt 68.8°', page.recording.details.cget('text'))
        report = flight()
        report.model = None
        self.playback.load(report)
        self.follow()
        self.assertIsNone(page.recording.robot)
        self.assertIn('geometry cannot be inferred', page.recording.notice.cget('text'))

    @proves('FLT-10')
    def test_full_size_playback_opens_the_same_recording_at_the_same_time(self):
        page = self.open(flight())
        self.seek(.02)
        page.open_simulator()
        self.shell.root.update()
        self.assertEqual(self.shell.active, 'simulator')
        self.assertAlmostEqual(self.playback.elapsed, .02)
        self.playback.seek(.03)
        self.shell.show('flights')
        self.follow()
        self.assertEqual({line.get_xdata()[0] for line in page.charts.charts.playheads}, {10.03})

    @proves('FLT-11')
    def test_export_covers_the_whole_recording_and_can_be_cancelled(self):
        page = self.open(flight())
        page.charts.charts.set_window(10.01, 10.02)
        target = Path(self.enterContext(TemporaryDirectory())) / 'report.pdf'
        with patch(f'{PAGE}.asksaveasfilename', return_value=str(target)) as ask:
            page.export_button.invoke()
            self.assertEqual(ask.call_args.kwargs['initialfile'], 'example_report.pdf')
            self.assertEqual(page.export_button.cget('text'), 'Cancel export')
            page.export_button.invoke()
            self.assertTrue(run_window(self.shell, lambda: page.job is None, timeout=30))
            self.assertEqual((page.status.get(), target.exists()), ('Flight PDF export cancelled.', False))
            page.export_button.invoke()
            self.assertTrue(run_window(self.shell, lambda: page.job is None, timeout=60))
        self.assertEqual((page.status.get(), page.export_button.cget('text')), (f'PDF saved: {target}', 'Export PDF…'))
        self.assertEqual(target.read_bytes().count(b'/Type /Page\n') or target.read_bytes().count(b'/Type /Page '), 9)

    @proves('NFR-08')
    def test_scrolling_moves_the_picture_without_drawing_it_again(self):
        page = self.open(stopped())
        page.charts.tabs['All readings'].invoke()
        self.follow()
        self.shell.root.update()
        plot, script_at = page.charts.plot, page.script.winfo_rooty()
        with patch.object(page.charts.canvas, 'draw', wraps=page.charts.canvas.draw) as draw:
            for _ in range(4):
                page.charts._wheel(SimpleNamespace(delta=-120))
            self.shell.root.update()
            self.assertEqual(draw.call_count, 0)
        self.assertGreater(plot.yview()[0], 0)
        self.assertEqual(page.script.winfo_rooty(), script_at)
        plot.yview_moveto(0)
        for _ in range(3):
            page.charts._wheel(SimpleNamespace(delta=-1))  # a trackpad: fractions add up
        self.assertGreater(plot.canvasy(0), 0)

    @proves('NFR-11')
    def test_everything_stays_reachable_at_the_minimum_window_size(self):
        root = self.shell.root
        root.geometry('1120x740')
        page = self.open(stopped())
        self.pick(page.charts.mode_choice, 'Compare joints')
        run_window(self.shell, lambda: root.winfo_width() == 1120, timeout=3)
        for control in (page.list_button, page.export_button, *page.charts.tabs.values(), page.charts.scale_choice,
                        page.charts.plot, page.script, page.controls.play, page.controls.scrubber):
            with self.subTest(str(control)):
                self.assertTrue(control.winfo_ismapped())
                left, top = control.winfo_rootx() - root.winfo_rootx(), control.winfo_rooty() - root.winfo_rooty()
                self.assertLessEqual(left + control.winfo_width(), root.winfo_width())
                self.assertLessEqual(top + control.winfo_height(), root.winfo_height())
        self.assertGreater(page.charts.plot.winfo_height(), 100)
        self.assertFalse(page.list.winfo_ismapped())
        page.list_button.invoke()
        root.update()
        self.assertTrue(page.list.winfo_ismapped())
        root.geometry('1121x740')
        run_window(self.shell, lambda: root.winfo_width() == 1121, timeout=3)
        self.assertTrue(page.list.winfo_ismapped(), 'the user asked for it')
        page.list_button.invoke()
        root.update()
        label = page.charts.charts.axes[-1].xaxis.label.get_window_extent(page.charts.canvas.get_renderer())
        self.assertGreaterEqual(label.y0, 0)
