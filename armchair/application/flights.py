"""Flight recordings on this computer and on the robot.

Downloads live in ``robot-<id>`` folders, one per verified robot, each with a manifest of what was checked. That
layout is a contract with version 2 (NFR-14). Nothing on the robot is created, changed or removed.
"""
from dataclasses import dataclass, replace
import errno
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import time

from armchair.application.jobs import Refused
from armchair.application.ports import FLIGHT_FOLDER, MIB, absolute_robot_path
from armchair.application.robot_session import RobotSession
from armchair.application.signals import Signal
from armchair.domain.recording import MAX_TELEMETRY_BYTES

RETRIEVAL = 'Flight report retrieval'  # the job name of every request to a robot
MANIFEST = 'manifest.json'
MAX_MANIFEST_BYTES = 16 * MIB
PROGRESS_SECONDS = .15
RATE_AFTER_SECONDS = .25


# The library on disk -------------------------------------------------------------------
def read_manifest(folder):
    """What was downloaded into a robot's folder. A missing or damaged manifest registers nothing."""
    try:
        with (Path(folder) / MANIFEST).open(encoding='utf-8') as stream:
            data = json.loads(stream.read(MAX_MANIFEST_BYTES))
    except (OSError, ValueError):
        data = None
    return data if isinstance(data, dict) and isinstance(data.get('files'), dict) else {'files': {}}


def registered_path(folder, record):
    """The existing file of a manifest record, or None. A record can never point outside its folder."""
    name = record.get('local', '') if isinstance(record, dict) else ''
    if not isinstance(name, str) or not name or Path(name).name != name or name.startswith('.'):
        return None
    path = Path(folder) / name
    return path if path.is_file() and not path.is_symlink() else None


def discover_library(root, check=lambda: None):
    """Every registered download under ``root``; unfinished and unregistered files are left out."""
    folders = [path.parent for path in Path(root).glob(f'robot-*/{MANIFEST}') if not path.parent.is_symlink()]
    paths = set()
    for folder in folders:
        for record in read_manifest(folder)['files'].values():
            check()
            paths.add(registered_path(folder, record))
    return sorted(paths - {None})


class FlightLibrary:
    """The folder that Flight reports and Retrieve from robot share. It follows the project until another is chosen."""

    def __init__(self, workspace, jobs, discover):
        self._jobs, self._discover = jobs, discover
        self.folder = workspace.path('flights')
        self.changed = Signal()  # another folder
        self.added = Signal()    # a recording was saved into the folder
        workspace.changed.connect(lambda: self._move(workspace.path('flights')))

    def require_idle(self):
        if RETRIEVAL in self._jobs.running():
            raise Refused('Wait for retrieval to finish or cancel it before changing the flight-report folder.')

    def choose(self, folder):
        self.require_idle()
        self._move(Path(folder).resolve())

    def _move(self, folder):
        if folder != self.folder:
            self.folder = folder
            self.changed.emit()

    def recordings(self, check=lambda: None):
        """Recordings directly in the folder, then verified downloads. Opens every ZIP: call it from a job."""
        folder = self.folder
        local = [path for path in self._discover(folder, check) if '.part.' not in path.name and not path.is_symlink()]
        return [*local, *discover_library(folder, check)]


# The robot -------------------------------------------------------------------------------
def robot_folder_name(fingerprint, serial):
    """One folder per SSH identity and controller, so equal file names from two robots never meet."""
    return 'robot-' + hashlib.sha256(f'{fingerprint}|{serial}'.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class RemoteFlight:
    name: str
    path: str
    size: int
    mtime: int
    local_path: Path | None = None  # its verified copy in the library

    @property
    def downloaded(self):
        return self.local_path is not None


@dataclass(frozen=True)
class BatchProgress:
    name: str
    index: int
    count: int
    received: int
    size: int
    batch_received: int
    batch_size: int
    rate: float | None  # bytes per second, once it can be measured

    @property
    def seconds_left(self):
        return (self.batch_size - self.batch_received) / self.rate if self.rate else None


class FlightRetrieval:
    """Lists and downloads one robot's recordings over one verified connection that stays open between jobs.

    ``entries``, ``failed`` and ``completed`` stay readable after a job was cancelled. Events: ``identified``,
    ``downloaded`` (entry), ``failed`` (path, reason) and ``progress`` (BatchProgress).
    """

    def __init__(self, robot_files, credentials, library, *, prepare, validate, atomic_file, directory=FLIGHT_FOLDER):
        self.directory = absolute_robot_path(directory, 'Enter an absolute robot report folder.')
        if '..' in PurePosixPath(self.directory).parts:
            raise ValueError('Enter an absolute robot report folder.')
        self.credentials, self.library = credentials, Path(library)
        self._session = RobotSession(robot_files, credentials, opened=self._identified)
        self._prepare, self._validate, self._atomic_file = prepare, validate, atomic_file
        self.entries = []    # RemoteFlight, newest first
        self.failed = []     # robot paths to retry
        self.completed = 0   # recordings of the last batch that are in the library
        self._manifest = {'files': {}}

    fingerprint = property(lambda self: self._session.fingerprint)
    serial = property(lambda self: self._session.serial)

    @property
    def folder(self):
        return self.library / robot_folder_name(self.fingerprint, self.serial)

    def close(self):
        """Drop the connection. Safe while no job of this object is running."""
        self._session.close()

    def refresh(self, job):
        """List the robot's folder again. The old listing is gone even when this fails."""
        self.entries, self.failed = [], []
        if not self._session.is_open:
            self._session.forget()
        with self._session.working(job):
            self._session.attempt(lambda remote: self._list(remote, job))

    def download(self, job, paths=None):
        """Download these robot paths, or everything new or changed. One bad file does not stop the others."""
        self.completed = 0
        with self._session.working(job):
            if not self._session.is_open or not self.entries:
                self.entries = []
                self._session.attempt(lambda remote: self._list(remote, job))
            chosen = self._chosen(job, paths)
            self.failed = []
            progress = _Progress(job, chosen)
            for index, entry in enumerate(chosen):
                progress.begin(index)
                try:
                    path = self._session.attempt(lambda remote: self._fetch(remote, job, entry, progress.received))
                except Exception as error:
                    # Without a connection to the same robot, the rest of the batch cannot succeed either.
                    ends_batch = job.stopping or not self._session.is_open
                    self.failed += [other.path for other in (chosen[index:] if ends_batch else [entry])]
                    if ends_batch:
                        raise
                    job.emit('failed', (entry.path, job.redact(error) or type(error).__name__))
                    continue
                self.completed += 1
                job.status(f'{"Already verified" if entry.local_path == path else "Downloaded"}: {entry.name}')
                updated = replace(entry, local_path=path)
                self.entries = [updated if other.path == entry.path else other for other in self.entries]
                progress.complete()
                job.emit('downloaded', updated)

    def _identified(self, job):
        self._manifest = read_manifest(self.folder)
        job.emit('identified')

    # Listing -------------------------------------------------------------------------------
    def _list(self, remote, job):
        job.status('Loading available flight reports…')
        try:
            found = list(remote.listdir(self.directory))
        except FileNotFoundError:
            raise FileNotFoundError(f'The robot has no folder {self.directory}.') from None
        except PermissionError:
            raise PermissionError(f'The robot does not let this user read {self.directory}.') from None
        entries = [RemoteFlight(item.filename, str(PurePosixPath(self.directory) / item.filename),
                                int(item.st_size or 0), int(item.st_mtime or 0))
                   for item in found if is_recording(item)]
        entries.sort(key=lambda entry: (entry.mtime, entry.name), reverse=True)
        self.entries = [replace(entry, local_path=self._verified_copy(job, entry)) for entry in entries]

    def _chosen(self, job, paths):
        if paths is None:
            return [entry for entry in self.entries if self._verified_copy(job, entry) is None]
        available = {entry.path: entry for entry in self.entries}
        if any(path not in available for path in paths):
            raise ValueError('The report listing changed. Refresh and select reports again.')
        return [available[path] for path in dict.fromkeys(paths)]

    def _verified_copy(self, job, entry):
        """The local file, when the manifest and its content still prove that it equals the robot's."""
        record = self._manifest['files'].get(entry.path, {})
        path = registered_path(self.folder, record)
        if (path is not None and entry.mtime > 0 and record.get('fingerprint') == self.fingerprint
                and (record.get('size'), record.get('mtime')) == (entry.size, entry.mtime)
                and path.stat().st_size == entry.size and file_digest(path, job.check) == record.get('sha256')):
            return path
        return None

    # Download ------------------------------------------------------------------------------
    def _fetch(self, remote, job, entry, received):
        """The library path of ``entry``, downloaded and checked unless an unchanged verified copy exists."""
        job.status('Downloading · Files are added only after integrity checks and parsing finish.')
        self._require_unchanged(remote, entry, 'Remote file changed since listing. Refresh and select it again.')
        local = self._verified_copy(job, entry)
        if local is not None:
            return local
        if not 0 < entry.size <= MAX_TELEMETRY_BYTES:
            raise ValueError('Flight archive must be between 1 byte and 256 MiB.')
        self._prepare(self.library)
        self.folder.mkdir(exist_ok=True)
        if shutil.disk_usage(self.folder).free < entry.size + MIB:
            raise OSError(errno.ENOSPC, 'Not enough free disk space for this flight report.')
        with self._atomic_file(self.folder / 'flight.zip', check=job.check) as stream:
            remote.download(entry.path, stream, entry.size, progress=received)
            self._require_unchanged(remote, entry, 'Remote file changed during download. Refresh and retry.')
            stream.flush()
            job.status('Validating the downloaded report…')
            self._validate(stream.name, job.check)
            digest = file_digest(stream.name, job.check)
            stream.destination = self.folder / _local_name(entry, digest)
            is_new = not stream.destination.exists()
        try:
            self._register(job, entry, stream.destination.name, digest)
        except BaseException:
            if is_new:
                stream.destination.unlink(missing_ok=True)
            raise
        return stream.destination

    @staticmethod
    def _require_unchanged(remote, entry, message):
        now = remote.stat(entry.path)
        if (now.st_size, int(now.st_mtime or 0)) != (entry.size, entry.mtime):
            raise ValueError(message)
        if not stat.S_ISREG(now.st_mode or 0):
            raise ValueError('Remote report is no longer a regular file.')

    def _register(self, job, entry, name, digest):
        record = dict(local=name, fingerprint=self.fingerprint, size=entry.size, mtime=entry.mtime, sha256=digest)
        manifest = {**self._manifest, 'fingerprint': self.fingerprint, 'serial': self.serial,
                    'files': {**self._manifest['files'], entry.path: record}}
        with self._atomic_file(self.folder / MANIFEST, 'w', check=job.check, encoding='utf-8') as stream:
            json.dump(manifest, stream, indent=2)
        self._manifest = manifest


def is_recording(item, suffixes='.zip'):
    """Regular files with a plain name. Configuration archives hold no measured motion."""
    name = item.filename
    return (PurePosixPath(name).name == name and not any(c in name for c in '\\\x00\r\n')
            and name.lower().endswith(suffixes) and not name.lower().startswith('robot_configuration')
            and stat.S_ISREG(item.st_mode or 0))


def _local_name(entry, digest):
    """A readable name that differs for every revision, so a valid older copy survives a changed robot file."""
    revision = hashlib.sha256(f'{entry.path}:{entry.mtime}:{digest}'.encode()).hexdigest()[:12]
    stem = re.sub(r'[^A-Za-z0-9_.-]', '_', Path(entry.name).stem)[:120]
    return f'flight-{stem}-{revision}.zip'


def file_digest(path, check):
    """SHA-256 of a file of any size."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(MIB):
            check()
            digest.update(block)
    return digest.hexdigest()


class _Progress:
    """Turns byte counts of single files into BatchProgress events, a few times a second."""

    def __init__(self, job, entries):
        self._job, self._entries = job, entries
        self._size = sum(entry.size for entry in entries)
        self._before = 0

    def begin(self, index):
        self._index = index
        self._started = self._reported = time.monotonic()

    def received(self, count):
        now = time.monotonic()
        if now - self._reported >= PROGRESS_SECONDS:
            self._reported = now
            elapsed = now - self._started
            self._emit(count, count / elapsed if count and elapsed >= RATE_AFTER_SECONDS else None)

    def complete(self):
        size = self._entries[self._index].size
        self._emit(size, None)
        self._before += size

    def _emit(self, count, rate):
        entry = self._entries[self._index]
        self._job.emit('progress', BatchProgress(entry.name, self._index + 1, len(self._entries), count, entry.size,
                                                 self._before + count, self._size, rate))
