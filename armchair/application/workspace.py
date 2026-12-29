"""The working folder: one folder per project, each with the same subfolders.

Folders are created only when something is saved, never because a page opened.
"""
import os
from pathlib import Path
import shutil
import sys
from uuid import uuid4

from armchair.application.jobs import Refused
from armchair.application.signals import Signal

DEFAULT_PROJECT = 'General'
# Names on disk are a contract with version 2 (NFR-14).
MARKER = '.urmotionstudio-project'
FOLDERS = {'flights': 'Flight reports', 'programs': 'Robot programs', 'status': 'Robot Status',
           'backups': 'Backups', 'logs': 'Logs', 'reports': 'Reports', 'checklists': 'Checklists'}
LEGACY_FOLDERS = {'flightreports': 'flights', 'Robot programs': 'programs', 'Robot Status': 'status'}
RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{n}' for n in range(1, 10)), *(f'LPT{n}' for n in range(1, 10))}


def documents_folder():
    if sys.platform == 'win32':
        import ctypes
        buffer = ctypes.create_unicode_buffer(260)
        # CSIDL_PERSONAL follows a Documents folder moved to OneDrive or another drive.
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)
    documents = Path.home() / 'Documents'
    return documents if documents.is_dir() else Path.home()


def default_root():
    override = os.environ.get('MOTIONSIM_WORKSPACE')
    return Path(override).expanduser() if override else documents_folder() / 'UR Motion Studio'


def legacy_root():
    """The hidden per-user data folder that earlier versions saved into."""
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share'))
    return base / 'URMotionStudio'


def validate_project_name(name):
    name = name.strip() if isinstance(name, str) else ''
    if not name or len(name) > 80:
        raise ValueError('Enter a project name of up to 80 characters.')
    if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name):
        raise ValueError('A project name cannot contain < > : " / \\ | ? or *.')
    if name.endswith('.') or name.split('.')[0].upper() in RESERVED:
        raise ValueError(f'"{name}" cannot be used as a folder name. Choose another name.')
    return name


def list_projects(root):
    """Project folders only, so a working folder can also hold unrelated folders."""
    try:
        children = [child for child in Path(root).iterdir() if child.is_dir()]
    except OSError:
        return []
    return sorted((child.name for child in children
                   if (child / MARKER).is_file() or any((child / name).is_dir() for name in FOLDERS.values())),
                  key=str.casefold)


class Workspace:
    """The active project. ``busy`` returns the names of work that is still saving into it."""

    def __init__(self, preferences, *, root=None, legacy=None, busy=lambda: []):
        self._preferences = preferences
        self._default_root = Path(root) if root is not None else default_root()
        self.root = preferences.workspace or self._default_root
        self.project = preferences.project or DEFAULT_PROJECT
        self.legacy = Path(legacy) if legacy is not None else legacy_root()
        self.busy = busy
        self.changed = Signal()

    @property
    def folder(self):
        return self.root / self.project

    def path(self, kind):
        """A standard subfolder of the project. It may not exist yet."""
        return self.folder / FOLDERS[kind]

    def robot_path(self, kind, ip):
        return self.path(kind) / ip.replace(':', '-')

    def prepare(self, folder):
        """Create a folder that is about to be saved into, but never recreate a missing drive or working folder."""
        folder = Path(folder)
        if not folder.is_dir():
            if self.root not in (folder, *folder.parents):
                raise ValueError(f'Choose an existing folder. {folder} is not available.')
            self._create(folder, self.root)
        return folder

    def _create(self, folder, root):
        if not (root.is_dir() or root == self._default_root):
            raise ValueError(f'Choose an existing folder. {folder} is not available.')
        folder.mkdir(parents=True, exist_ok=True)

    def dialog_start(self, kind, *, saving=False):
        """Where a file dialog opens, or None to let the system choose. Only save dialogs create the folder."""
        folder = self.path(kind)
        try:
            if saving:
                self.prepare(folder)
            return next((str(candidate) for candidate in (folder, folder.parent) if candidate.is_dir()), None)
        except (OSError, ValueError):
            return None  # the save itself reports real errors

    def projects(self):
        return list_projects(self.root)

    def switch(self, project, *, root=None, create=False):
        """Move every page to another project; refused while anything is still saving."""
        busy = self.busy()
        if busy:
            raise Refused('Finish or cancel the work in progress first: ' + ', '.join(busy) + '.')
        root = Path(root) if root is not None else self.root
        project = validate_project_name(project)
        existing = next((name for name in list_projects(root) if name.casefold() == project.casefold()), None)
        if create:
            if existing is not None:
                raise ValueError(f'Project "{existing}" already exists in this working folder.')
            folder = root / project
            self._create(folder, root)
            (folder / MARKER).write_text('UR Motion Studio project folder\n', encoding='utf-8')
        self._preferences.set_project(root, existing or project)
        self.root, self.project = root, existing or project
        self.changed.emit()

    # Files from earlier versions ---------------------------------------------------
    def legacy_folders(self):
        """Earlier-version folders that still hold files, as (folder, kind)."""
        found = []
        for name, kind in LEGACY_FOLDERS.items():
            folder = self.legacy / name
            try:
                if folder.is_dir() and any(folder.iterdir()):
                    found.append((folder, kind))
            except OSError:
                continue
        return found

    def move_legacy(self, job):
        """Move earlier files into the project. Never overwrites. Returns (moved, skipped, failed) names."""
        moved, skipped, failed = [], [], []
        for folder, kind in self.legacy_folders():
            target = self.prepare(self.path(kind))
            for child in sorted(folder.iterdir()):
                job.check()
                name, destination = f'{FOLDERS[kind]}/{child.name}', target / child.name
                if destination.exists():
                    skipped.append(name)
                    continue
                try:
                    _move(child, destination)
                    moved.append(name)
                except OSError as error:
                    failed.append(f'{name}: {error.strerror or error}')
            try:
                folder.rmdir()  # succeeds only when everything moved
            except OSError:
                pass
        return moved, skipped, failed


def _move(source, destination):
    """Rename, or across drives copy under a temporary name first so a partial copy never looks finished."""
    try:
        os.rename(source, destination)
        return
    except OSError:
        if destination.exists() or not source.exists():
            raise
    partial = destination.with_name(f'.{destination.name}.partial-{uuid4().hex[:8]}')
    try:
        if source.is_dir():
            shutil.copytree(source, partial)
        else:
            shutil.copy2(source, partial)
        os.rename(partial, destination)
    except BaseException:
        if partial.is_dir():
            shutil.rmtree(partial, ignore_errors=True)
        else:
            partial.unlink(missing_ok=True)
        raise
    if source.is_dir():
        shutil.rmtree(source)
    else:
        source.unlink()
