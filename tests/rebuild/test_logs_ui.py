from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.application.logs import fetch_logs
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH
from armchair.application.robot_pull import RobotPaths
from tests.rebuild.fakes import DirectJob, FakeRemote, FakeRobotFiles, choose_robot, needs_window, open_shell, run_window
from tests.rebuild.test_log_events import line
from tests.spec import proves

FILES = 'armchair.desktop.pages.logs.filedialog'


@needs_window
class LogsPageTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.remote = FakeRemote({'/root/log_history.txt': line('C171A10:6', message='Small blend').encode()
                                  + line('C157A1:6', time='2026-04-03 12:00:00', uptime='2s',
                                         message='=Bumped').encode()})
        self.shell = self.enterContext(open_shell(FakeRobotFiles(self.remote)))
        self.page = self.shell.show('logs')
        self.shell.root.update()

    def finish(self):
        self.assertTrue(run_window(self.shell, lambda: self.page.job is None))
        self.shell.root.update()

    def open_log(self, text):
        path = self.folder / 'log.txt'
        path.write_text(text)
        with patch(f'{FILES}.askopenfilename', return_value=str(path)):
            self.page.open_file()
        self.finish()

    def fetch(self):
        choose_robot(self.shell.services)
        self.page.fetch()
        self.finish()

    def codes(self):
        return [event['code'] for event in self.page.selected]

    @proves('LOG-01', 'LOG-02', 'LOG-03')
    def test_fetching_shows_the_log_says_what_is_missing_and_keeps_it(self):
        self.fetch()
        self.assertEqual(self.codes(), ['C157A1', 'C171A10'])
        self.assertIn('Backup not found · Current log only', self.page.coverage.cget('text'))
        path, = self.shell.services.archives.folder.iterdir()
        self.assertEqual(self.page.status.get(), f'Graph loaded · Logs saved in {path.name}')
        self.assertIn('2 incidents', self.shell.services.summaries['Logs'])

    @proves('LOG-02', 'NFR-06')
    def test_a_failed_or_cancelled_fetch_keeps_the_previous_analysis(self):
        self.open_log(line())
        del self.remote.files['/root/log_history.txt']
        self.fetch()
        self.assertTrue(self.page.status.get().startswith('Log not loaded'))
        self.assertEqual(self.codes(), ['C153A0'])
        self.page.fetch()
        self.assertEqual(str(self.page.fetch_button.cget('state')), 'disabled')
        self.page.cancel()
        self.finish()
        self.assertEqual(self.page.status.get(), 'Cancelled · Previous log retained')
        self.assertEqual((self.codes(), str(self.page.fetch_button.cget('state'))), (['C153A0'], 'normal'))

    @proves('LOG-03')
    def test_the_newest_saved_log_opens_by_itself_and_never_replaces_another(self):
        services = self.shell.services
        choose_robot(services)
        fetch_logs(services.robot_files, services.archives, services.link.credentials(), DirectJob(),
                   paths=RobotPaths(LOG_PATH, FLIGHT_FOLDER), load_logs=services.adapters.load_logs)
        services.archives.changed.emit()
        self.assertTrue(run_window(self.shell, lambda: self.page.data is not None and self.page.job is None))
        self.assertIn('192.0.2.5', self.page.saved.get())
        self.assertEqual(self.codes(), ['C157A1', 'C171A10'])
        self.open_log(line())
        services.archives.changed.emit()
        run_window(self.shell, lambda: not services.jobs._running)
        self.assertEqual(self.codes(), ['C153A0'])
        self.page.saved.current(0)
        self.page.saved.event_generate('<<ComboboxSelected>>')
        self.finish()
        self.assertEqual(self.codes(), ['C157A1', 'C171A10'])

    @proves('LOG-01', 'CON-07')
    def test_without_a_robot_the_panel_opens_and_nothing_starts(self):
        self.page.fetch()
        self.assertTrue(self.shell.robot_panel.shown)
        self.assertIn('Choose a robot', self.page.status.get())
        self.assertEqual((self.page.job, self.remote.connections), (None, 0))

    @proves('LOG-04')
    def test_malformed_records_are_reported(self):
        self.open_log(line() + 'x :: broken\n')
        self.assertIn('1 malformed records skipped', self.page.status.get())

    @proves('LOG-05', 'LOG-06')
    def test_every_chart_kind_and_the_running_total_follow_the_filters(self):
        days = [('01', 5), ('02', 10)]
        self.open_log(''.join(line(time=f'2026-04-{day} 12:00:00', uptime=f'{day}-{number}') for day, count in days
                              for number in range(count)) + line('C157A1:6', time='2026-04-04 12:00:00', uptime='x'))
        axes = self.page.chart.axes
        self.assertEqual([patch.get_height() for patch in axes.patches], [5, 10, 1])
        self.page.kind.set('Scatter')
        self.page.refresh()
        self.assertEqual(len(axes.collections), 2)
        self.page.kind.set('Line')
        self.page.refresh()
        self.assertEqual([list(line.get_ydata()) for line in axes.lines], [[5, 10, 0, 0], [0, 0, 0, 1]])
        self.page.aggregate.set(True)
        self.page.joint.set('Base')
        self.page.refresh()
        self.assertEqual([list(line.get_ydata()) for line in axes.lines], [[5, 15]])
        self.assertIn('Cumulative', axes.get_title(loc='left'))
        self.page.start_date.set('invalid')
        self.page.refresh()
        self.assertIn('YYYY-MM-DD', self.page.status.get())
        self.assertEqual(len(self.page.selected), 15)
        self.page.reset()
        self.assertEqual(len(self.page.selected), 16)

    @proves('LOG-07', 'LOG-08')
    def test_details_list_the_latest_and_joint_totals_ignore_filters(self):
        self.open_log(''.join(line(uptime=str(number)) for number in range(600)) + line('C171A10:6',
                                                                                        time='2026-05-01 12:00:00',
                                                                                        message='Small blend'))
        page = self.page
        self.assertEqual(len(page.incidents.tree.get_children()), 500)
        self.assertIn('500 of 601', page.message.cget('text'))
        self.assertIn('1 joints', page.totals.cget('text'))
        self.assertIn('1 controller signals', page.totals.cget('text'))
        page.tabs.select(1)
        self.shell.root.update()
        page.incidents.tree.selection_set('0')
        self.shell.root.update()
        self.assertIn('MoveP blend radius is too small\nSmall blend', page.message.cget('text'))
        page.joint.set('Controller')
        page.refresh()
        self.assertEqual(self.codes(), ['C171A10'])
        self.assertEqual(page.joints.tree.item('0', 'values')[:3], ('Base', 'Investigate repeated stops', '600'))

    @proves('LOG-08')
    def test_the_export_holds_every_filtered_incident(self):
        self.fetch()
        self.page.joint.set('Shoulder')
        self.page.refresh()
        path = self.folder / 'events.csv'
        with patch(f'{FILES}.asksaveasfilename', return_value=str(path)):
            self.page.export()
        self.finish()
        header, *rows = path.read_text(encoding='utf-8-sig').splitlines()
        self.assertEqual(header, 'time,joint,code,category,description,message')
        self.assertEqual(rows, ["2026-04-03 12:00:00,Shoulder,C157A1,Collision,Collision detected by joint,'=Bumped"])
        self.assertIn('Saved 1 incidents', self.page.status.get())

    @proves('NFR-08')
    def test_a_hidden_chart_is_drawn_when_it_comes_into_view(self):
        self.page.tabs.select(1)
        self.shell.root.update()
        with patch.object(self.page.chart.canvas, 'draw', wraps=self.page.chart.canvas.draw) as draw:
            self.open_log(line())
            draw.assert_not_called()
            self.page.tabs.select(0)
            self.assertTrue(run_window(self.shell, lambda: draw.called, 3))

    @proves('NFR-11')
    def test_all_actions_fit_the_minimum_window(self):
        self.shell.root.geometry('1120x740')
        self.shell.root.update()
        button, sidebar = self.page.export_button, self.page.export_button.master.master
        self.assertLessEqual(button.winfo_rooty() + button.winfo_reqheight(),
                             sidebar.winfo_rooty() + sidebar.winfo_height())
        self.assertGreater(self.page.chart.canvas.get_tk_widget().winfo_height(), 120)
        self.shell.services.preferences.set_text_scale(150)
        self.page.export_button.configure(state='normal')
        self.shell.root.update()
        button.focus_force()
        self.shell.root.update()
        self.assertGreaterEqual(button.winfo_rooty(), sidebar.winfo_rooty())
        self.assertLessEqual(button.winfo_rooty() + button.winfo_reqheight(),
                             sidebar.winfo_rooty() + sidebar.winfo_height())
