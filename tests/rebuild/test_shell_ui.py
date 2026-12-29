from tkinter import ttk
import unittest
from unittest.mock import patch

from armchair.application.jobs import Question
from armchair.application.ports import HostKeyQuestion
from armchair.desktop.kit import dialogs, theme
from tests.rebuild.fakes import needs_window, open_shell, run_window, widgets
from tests.spec import proves


@needs_window
class ShellTests(unittest.TestCase):
    def setUp(self):
        self.shell = self.enterContext(open_shell())
        self.services = self.shell.services

    @proves('WRK-02', 'WRK-07')
    def test_home_starts_tasks_and_creates_no_folders(self):
        home = self.shell.page('home')
        self.assertEqual(self.shell.active, 'home')
        self.assertEqual(home.facts['Robot'].cget('text'), 'Not connected')
        self.assertEqual({home.facts[name].cget('text') for name in ('Logs', 'Backups')}, {'Not opened'})
        self.shell.show('settings')
        self.assertFalse(self.services.workspace.root.exists())

    @proves('WRK-01', 'WRK-03')
    def test_projects_are_created_switched_and_guarded(self):
        settings = self.shell.show('settings')
        settings.new_name.insert(0, 'Cell 7')
        settings.create_project()
        self.assertIn('Cell 7', self.shell.project_label.cget('text'))
        self.services.workspace.busy = lambda: ['Backup']
        with patch('armchair.desktop.pages.settings.dialogs.showwarning') as warning:
            settings.select_project('General')
        self.assertIn('Backup', warning.call_args.args[1])
        self.assertEqual((settings.project.get(), self.services.workspace.project), ('Cell 7', 'Cell 7'))

    @proves('WRK-08')
    def test_appearance_changes_open_pages_at_once(self):
        settings = self.shell.show('settings')
        for mode in ('light', 'dark'):
            settings.theme.set(mode)
            settings._save(self.services.preferences.set_theme, mode)
            self.assertEqual(theme.MODE, mode)
        before = self.shell.connection_label.winfo_reqheight()
        self.services.preferences.set_text_scale(150)
        self.shell.root.update()
        self.assertGreater(self.shell.connection_label.winfo_reqheight(), before)

    @proves('WRK-09')
    def test_a_failed_save_keeps_the_earlier_appearance(self):
        settings = self.shell.show('settings')
        with (patch.object(self.services.preferences._store, 'save', side_effect=OSError('disk full')),
              patch('armchair.desktop.pages.settings.dialogs.showwarning') as warning):
            settings.theme.set('light')
            settings._save(self.services.preferences.set_theme, 'light')
        self.assertIn('disk full', warning.call_args.args[1])
        self.assertEqual((theme.MODE, settings.theme.get()), ('dark', 'dark'))

    @proves('WRK-06')
    def test_shortcuts_switch_pages_but_wait_for_a_confirmation(self):
        self.shell.root.focus_force()
        self.shell.root.event_generate('<Control-comma>')
        self.assertTrue(run_window(self.shell, lambda: self.shell.active == 'settings'))
        self.shell.root.grab_set()
        self.shell.root.event_generate('<Control-Key-0>')
        self.shell.root.update()
        self.assertEqual(self.shell.active, 'settings')
        self.shell.root.grab_release()

    @proves('WRK-10')
    def test_help_searches_offline(self):
        self.shell.show_help('Backups')
        guide = self.shell._help
        self.assertEqual(guide.topic.get(), 'Backups')
        guide.query.set('fingerprint')
        self.assertTrue(guide.topics.get_children())
        guide.query.set('zzz-nothing')
        self.assertEqual(guide.topic.get(), 'No matching topics')

    @proves('CON-11', 'CON-12')
    def test_trust_questions_default_to_no(self):
        with patch('armchair.desktop.shell.dialogs.askyesno', return_value=False) as ask:
            self.assertFalse(self.shell.answer(Question('host_key', HostKeyQuestion('192.0.2.5', 'SHA256:new', 'SHA256:old'))))
        self.assertEqual(ask.call_args.kwargs['default'], 'no')
        self.assertIn('SHA256:old', ask.call_args.args[1])
        self.assertIn('SHA256:new', ask.call_args.args[1])

    @proves('CON-13')
    def test_an_unanswered_trust_question_closes_while_the_window_keeps_running(self):
        ticks, results = [], []
        self.services.ticked.connect(lambda: ticks.append(1))
        with patch('armchair.application.jobs.QUESTION_TIMEOUT', 1.):
            self.services.jobs.start('Backup', lambda job: job.ask('host_key', HostKeyQuestion('192.0.2.5', 'SHA256:new'),
                                                                   False), ask=self.shell.answer, done=results.append)
            self.assertTrue(run_window(self.shell, lambda: results))
        self.assertEqual(results, [False])
        self.assertGreater(len(ticks), 5, 'live data kept moving')
        self.assertFalse([child for child in self.shell.root.winfo_children() if isinstance(child, dialogs.MessageDialog)])

    @proves('CON-13')
    def test_a_dialog_can_open_over_an_open_list(self):
        page = self.shell.show('settings')
        combo = next(widgets(page, ttk.Combobox))
        run_window(self.shell, combo.winfo_viewable)
        combo.tk.call('ttk::combobox::Post', combo)
        self.shell.root.update()
        self.shell._shortcut(lambda: self.fail('the list has the keyboard'))
        self.shell.root.after(300, lambda: next(widget for widget in self.shell.root.winfo_children()
                                                if isinstance(widget, dialogs.MessageDialog)).accept('ok'))
        self.assertEqual(dialogs.showinfo('Note', 'Finished', parent=self.shell.root), 'ok')

    def test_an_error_on_a_page_does_not_stop_the_timer(self):
        errors, ticks = [], []
        self.shell.root.report_callback_exception = lambda *error: errors.append(error)
        self.services.ticked.connect(lambda: ticks.append(1))
        with patch.object(self.shell.pages['home'], 'tick', side_effect=RuntimeError('page error')):
            self.assertTrue(run_window(self.shell, lambda: len(errors) > 1))
        ticks.clear()
        self.assertTrue(run_window(self.shell, lambda: len(ticks) > 1))

    @proves('WRK-11')
    def test_closing_asks_about_unsaved_work_before_stopping_anything(self):
        self.shell.pages['home'].unsaved = lambda: 'Unsaved checklist.'
        with patch('armchair.desktop.shell.dialogs.askyesno', return_value=False):
            self.shell.close()
        self.assertFalse(self.shell.closing)
        self.assertTrue(self.shell.root.winfo_exists())
        with patch('armchair.desktop.shell.dialogs.askyesno', return_value=True):
            self.shell.close()
        self.assertTrue(self.shell.closing)
