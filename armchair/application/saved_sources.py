"""Robot files the project already holds: in backup archives, the flight library, earlier datasets and Logs.

A copy is offered only when it matches the robot's file in size and time, or for a saved log, which has no recorded
time, in size and final bytes.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import tarfile

from armchair.application.flights import read_manifest, registered_path, robot_folder_name

DATASET_MANIFEST = 'diagnostic_manifest.json'
MAX_MANIFEST_BYTES = 1024 * 1024
TAIL_BYTES = 64 * 1024
MAX_ARCHIVES = 20  # newest backups searched


@dataclass(frozen=True)
class Source:
    """A log or recording on the robot. ``size`` is None when it could not be read there."""
    kind: str  # 'log' or 'flight'
    path: str
    local_name: str
    size: int | None = None
    mtime: int = 0

    @property
    def name(self):
        return PurePosixPath(self.path).name

    @property
    def local_path(self):
        """Where a dataset keeps it."""
        return f'{self.kind}s/{self.local_name}'


def archive_members(path):
    """Regular files of a robot backup by absolute robot path (tar -P keeps it)."""
    with tarfile.open(path, 'r:') as archive:
        return {'/' + member.name.lstrip('/'): member for member in archive if member.isfile()}


class SavedSources:
    """``datasets`` is the folder this collection is saved in, which may lie outside the project."""

    def __init__(self, workspace, datasets, fingerprint, serial, check):
        self._workspace, self._check = workspace, check
        self._fingerprint, self._serial = fingerprint, serial
        self._archives = []  # (path, members) of the archives opened so far, newest first
        self._unopened = _newest_archives(workspace.path('backups'))
        self._datasets = list(self._earlier_datasets(datasets))
        self._library = workspace.path('flights') / robot_folder_name(fingerprint, serial)
        self._downloads = read_manifest(self._library)['files']

    def use_archive(self, path):
        """Search only this archive, which was just made of the robot's current files. Returns its members."""
        self._archives, self._unopened, self._datasets, self._downloads = [(path, archive_members(path))], [], [], {}
        return self._archives[0][1]

    def candidates(self, source, read_tail):
        """(where it is, function that opens it, expected SHA-256 or None), backups first.

        ``read_tail(source, count)`` reads the end of the robot's file.
        """
        identity = source.size, source.mtime
        for path, members in self._opened_archives():
            member = members.get(source.path)
            if member is not None and (member.size, int(member.mtime)) == identity:
                yield f'backup {path.name}', lambda: _open_member(path, member), None
        record = self._downloads.get(source.path, {})
        local = registered_path(self._library, record) if source.kind == 'flight' else None
        if local and record.get('fingerprint') == self._fingerprint and (record.get('size'),
                                                                         record.get('mtime')) == identity:
            yield 'Flight reports library', lambda: local.open('rb'), record.get('sha256')
        for folder, records in self._datasets:
            record = records.get(source.path)
            if record and (record.get('size'), record.get('mtime')) == identity:
                copy = folder / record['path']
                # Resolve both sides: OneDrive and mapped drives can change a path's spelling.
                if copy.is_file() and folder.resolve() in copy.resolve().parents:
                    yield f'earlier Robot Status dataset {folder.name}', lambda: copy.open('rb'), record.get('sha256')
        if source.kind == 'log':
            saved = self._workspace.path('logs') / source.name
            if self._ends_like(saved, source, read_tail):
                yield 'Logs folder', lambda: saved.open('rb'), None

    def _opened_archives(self):
        """Opens one more archive only when the search gets that far: older backups may still be in the cloud."""
        yield from list(self._archives)
        while self._unopened:
            path = self._unopened.pop(0)
            self._check()
            try:
                self._archives.append((path, archive_members(path)))
            except (OSError, tarfile.TarError, EOFError):
                continue  # not a readable backup
            yield self._archives[-1]

    def _earlier_datasets(self, datasets):
        """(folder, {robot path: record}) of earlier collections from this robot."""
        status = self._workspace.path('status')
        roots = {Path(datasets), *(folder for folder in (status.iterdir() if status.is_dir() else ())
                                   if folder.is_dir())}
        for manifest in sorted(path for root in roots for path in root.glob(f'robot-diagnostics-*/{DATASET_MANIFEST}')):
            try:
                with manifest.open(encoding='utf-8') as stream:
                    data = json.loads(stream.read(MAX_MANIFEST_BYTES))
                if (data['fingerprint'], data['serial']) == (self._fingerprint, self._serial):
                    yield manifest.parent, {record['remote_path']: record for record in data['files']
                                            if record['status'] in ('downloaded',
                                                                    'reused') and isinstance(record['path'], str)}
            except (OSError, ValueError, KeyError, TypeError):
                continue  # not one of ours

    def _ends_like(self, saved, source, read_tail):
        try:
            if not source.size or saved.stat().st_size != source.size:
                return False
            count = min(source.size, TAIL_BYTES)
            with saved.open('rb') as stream:
                stream.seek(source.size - count)
                return stream.read() == read_tail(source, count)
        except Exception:  # also whatever the connection raises: the download then reports it
            self._check()
            return False


def _newest_archives(folder):
    try:
        archives = [path for path in folder.glob('*.tar') if path.is_file() and not path.is_symlink()]
        return sorted(archives, key=lambda path: path.stat().st_mtime, reverse=True)[:MAX_ARCHIVES]
    except OSError:
        return []


@contextmanager
def _open_member(path, member):
    with tarfile.open(path, 'r:') as archive, closing(archive.extractfile(member)) as stream:
        yield stream
