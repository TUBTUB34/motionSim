"""Preferences as version 1 JSON in the user's configuration folder."""
import json
import os
from pathlib import Path
import sys

from armchair.adapters.files import read_bounded, write_text

MAX_FILE_BYTES = 64 * 1024


def default_path():
    override = os.environ.get('MOTIONSIM_PREFERENCES_PATH')
    if override:
        return Path(override).expanduser()
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        configured = os.environ.get('XDG_CONFIG_HOME', '')
        base = Path(configured) if configured and Path(configured).is_absolute() else Path.home() / '.config'
    return base / 'URMotionStudio' / 'preferences.json'


class PreferencesFile:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_path()

    def load(self):
        try:
            return json.loads(read_bounded(self.path, MAX_FILE_BYTES, 'settings file exceeds 64 KiB'))
        except FileNotFoundError:
            return None

    def save(self, state):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text(self.path, json.dumps(state, indent=2) + '\n')
        except OSError as error:
            raise OSError(f'Could not save preferences at {self.path}. Check folder permissions and available disk '
                          'space. Your previous saved settings are unchanged.') from error
