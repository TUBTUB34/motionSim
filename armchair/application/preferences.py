"""Saved robot addresses, appearance and the active project. Credentials are never part of this state."""
from ipaddress import ip_address
from pathlib import Path

from armchair.application.signals import Signal
from armchair.application.workspace import validate_project_name

MAX_ADDRESSES = 50
THEMES = ('dark', 'light')
TEXT_SCALES = (90, 100, 115, 130, 150)  # percent of the designed text size
DEFAULTS = {'theme': 'dark', 'addresses': (), 'workspace': None, 'project': None, 'text_scale': 100}


def normalize_address(value):
    """Canonical IPv4/IPv6 text; host names, URLs and anything else are refused."""
    try:
        if len(value) > 128 or any(c.isspace() for c in value.strip()):
            raise ValueError
        return str(ip_address(value.strip()))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Enter a valid robot IP address, for example 192.168.0.10.') from None


def parse_preferences(value):
    """State from version 1 JSON. A damaged file raises; an unusable optional value falls back alone."""
    if not isinstance(value, dict) or type(value.get('version')) is not int or value['version'] != 1:
        raise ValueError('unsupported settings format')
    theme, addresses = value.get('theme', 'dark'), value.get('addresses', [])
    if theme not in THEMES or not isinstance(addresses, list):
        raise ValueError('invalid display theme or address list')
    addresses = tuple(dict.fromkeys(normalize_address(address) for address in addresses))
    if len(addresses) > MAX_ADDRESSES:
        raise ValueError(f'more than {MAX_ADDRESSES} saved addresses')
    state = {**DEFAULTS, 'theme': theme, 'addresses': addresses}
    workspace, scale = value.get('workspace'), value.get('text_scale')
    if isinstance(workspace, str) and '\x00' not in workspace and Path(workspace).is_absolute():
        state['workspace'] = workspace
    if type(scale) is int and scale in TEXT_SCALES:
        state['text_scale'] = scale
    try:
        state['project'] = validate_project_name(value.get('project'))
    except ValueError:
        pass
    return state


class Preferences:
    """``store`` has ``load()`` (a dict, or None when nothing is saved) and ``save(dict)``.

    A change is saved before it takes effect, so a failed save leaves the earlier settings in force.
    """
    def __init__(self, store):
        self._store = store
        self._state = dict(DEFAULTS)
        self.load_error = ''
        self.changed = Signal()
        try:
            saved = store.load()
            if saved is not None:
                self._state = parse_preferences(saved)
        except (OSError, ValueError, RecursionError) as error:
            self.load_error = (f'Could not read saved preferences: {error}. Using default settings. '
                               'Save an address or choose a theme to create new preferences.')

    addresses = property(lambda self: self._state['addresses'])
    theme = property(lambda self: self._state['theme'])
    project = property(lambda self: self._state['project'])
    text_scale = property(lambda self: self._state['text_scale'])

    @property
    def workspace(self):
        return Path(self._state['workspace']) if self._state['workspace'] else None

    def add_address(self, address):
        address = normalize_address(address)
        if address not in self.addresses:
            if len(self.addresses) >= MAX_ADDRESSES:
                raise ValueError(f'You have {MAX_ADDRESSES} saved addresses. Remove one before adding another.')
            self._commit(addresses=(*self.addresses, address))
        return address

    def remove_address(self, address):
        address = normalize_address(address)
        if address not in self.addresses:
            return False
        self._commit(addresses=tuple(item for item in self.addresses if item != address))
        return True

    def set_theme(self, theme):
        if theme not in THEMES:
            raise ValueError('Choose dark or light mode.')
        self._commit(theme=theme)

    def set_text_scale(self, scale):
        if scale not in TEXT_SCALES:
            raise ValueError('Choose one of the listed text sizes.')
        self._commit(text_scale=scale)

    def set_project(self, workspace, project):
        workspace = Path(workspace)
        if not workspace.is_absolute():
            raise ValueError('Choose a working folder with a full path.')
        self._commit(workspace=str(workspace), project=validate_project_name(project))

    def _commit(self, **changes):
        state = {**self._state, **changes}
        self._store.save({'version': 1, **state, 'addresses': list(state['addresses'])})
        self._state, self.load_error = state, ''
        self.changed.emit()
