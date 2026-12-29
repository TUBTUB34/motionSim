import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters.preferences_file import MAX_FILE_BYTES, PreferencesFile, default_path
from armchair.application.preferences import MAX_ADDRESSES, Preferences
from tests.spec import proves


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / 'settings' / 'preferences.json'

    def open(self):
        return Preferences(PreferencesFile(self.path))

    @proves('NFR-14', 'WRK-08', 'CON-01')
    def test_version_2_settings_open_and_every_choice_survives_a_restart(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'version': 1, 'theme': 'light', 'addresses': ['2001:0DB8::1', '2001:db8::1'],
                                         'workspace': str(self.folder), 'project': 'Cell 4', 'text_scale': 130}))
        preferences = self.open()
        self.assertEqual((preferences.theme, preferences.addresses, preferences.workspace, preferences.project,
                          preferences.text_scale), ('light', ('2001:db8::1',), self.folder, 'Cell 4', 130))
        preferences.add_address(' 192.168.0.10 ')
        preferences.set_theme('dark')
        preferences.set_text_scale(90)
        preferences.remove_address('2001:db8::1')
        reopened = self.open()
        self.assertEqual((reopened.theme, reopened.addresses, reopened.project, reopened.text_scale),
                         ('dark', ('192.168.0.10',), 'Cell 4', 90))

    @proves('NFR-02')
    def test_only_known_fields_are_ever_written(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'version': 1, 'password': 'not-accepted'}))
        self.open().set_theme('light')
        self.assertEqual(set(json.loads(self.path.read_text())),
                         {'version', 'theme', 'addresses', 'workspace', 'project', 'text_scale'})

    @proves('CON-02')
    def test_unusable_values_are_refused_without_touching_the_file(self):
        preferences = self.open()
        preferences.add_address('192.168.0.10')
        before = self.path.read_bytes()
        for value in ('', 'robot.local', 'ssh://192.168.0.1', '192.168.0.1:22', '999.2.3.4', '192.168.0.01', 1234, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                preferences.add_address(value)
        for change in (lambda: preferences.set_theme('neon'), lambda: preferences.set_text_scale(120),
                       lambda: preferences.set_project('relative', 'Cell'), lambda: preferences.set_project(self.folder, 'a/b')):
            with self.assertRaises(ValueError):
                change()
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_full_list_never_forgets_a_robot(self):
        preferences = self.open()
        for index in range(MAX_ADDRESSES):
            preferences.add_address(f'192.168.0.{index + 1}')
        preferences.add_address('192.168.0.1')
        with self.assertRaisesRegex(ValueError, 'Remove one'):
            preferences.add_address('192.168.1.1')
        self.assertEqual(len(self.open().addresses), MAX_ADDRESSES)

    @proves('WRK-09')
    def test_a_damaged_file_gives_defaults_and_is_kept_until_a_setting_changes(self):
        self.path.parent.mkdir()
        for raw in (b'not JSON', b'\xff', b' ' * (MAX_FILE_BYTES + 1), b'[]', b'[' * 2000 + b']' * 2000,
                    b'{"version":true}', b'{"version":2}', b'{"version":1,"theme":"neon"}', b'{"version":1,"addresses":["x"]}'):
            with self.subTest(raw=raw[:40]):
                self.path.write_bytes(raw)
                preferences = self.open()
                self.assertEqual((preferences.addresses, preferences.theme), ((), 'dark'))
                self.assertIn('Could not read saved preferences', preferences.load_error)
                self.assertEqual(self.path.read_bytes(), raw)
                preferences.add_address('192.168.0.10')
                self.assertEqual(preferences.load_error, '')
                self.assertEqual(self.open().addresses, ('192.168.0.10',))

    @proves('WRK-09')
    def test_one_unusable_optional_value_falls_back_alone(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'version': 1, 'theme': 'light', 'addresses': ['192.168.0.10'],
                                         'workspace': 'relative', 'project': 'CON', 'text_scale': True}))
        preferences = self.open()
        self.assertEqual((preferences.load_error, preferences.theme, preferences.addresses), ('', 'light', ('192.168.0.10',)))
        self.assertEqual((preferences.workspace, preferences.project, preferences.text_scale), (None, None, 100))

    @proves('WRK-09', 'NFR-05')
    def test_a_failed_save_leaves_the_file_and_the_settings_as_they_were(self):
        preferences = self.open()
        preferences.add_address('192.168.0.10')
        before, changes = self.path.read_bytes(), []
        preferences.changed.connect(lambda: changes.append(1))
        with patch('armchair.adapters.files.os.replace', side_effect=PermissionError('read-only')):
            for change in (lambda: preferences.set_theme('light'), lambda: preferences.remove_address('192.168.0.10')):
                with self.assertRaisesRegex(OSError, 'previous saved settings are unchanged'):
                    change()
        self.assertEqual((preferences.theme, preferences.addresses, changes), ('dark', ('192.168.0.10',), []))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    @proves('NFR-14')
    def test_the_settings_file_stays_where_version_2_put_it(self):
        module = 'armchair.adapters.preferences_file'
        with patch(f'{module}.Path.home', return_value=self.folder):
            for platform, variables, expected in (
                    ('linux', {'XDG_CONFIG_HOME': 'relative'}, '.config'), ('linux', {'XDG_CONFIG_HOME': str(self.folder / 'c')}, 'c'),
                    ('darwin', {}, 'Library/Application Support'), ('win32', {'LOCALAPPDATA': ''}, 'AppData/Local'),
                    ('win32', {'LOCALAPPDATA': str(self.folder / 'l')}, 'l')):
                with (self.subTest(platform=platform, variables=variables), patch(f'{module}.sys.platform', platform),
                      patch.dict('os.environ', {'MOTIONSIM_PREFERENCES_PATH': '', **variables})):
                    self.assertEqual(default_path(), self.folder / expected / 'URMotionStudio' / 'preferences.json')
            with patch.dict('os.environ', {'MOTIONSIM_PREFERENCES_PATH': str(self.path)}):
                self.assertEqual(default_path(), self.path)
