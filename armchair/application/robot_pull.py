"""Downloads robot files one by one into the robot's archive in the project. The robot is only read.

Files that the project already holds are not downloaded again. When the connection is lost for good, or the job is
cancelled, what arrived is packed all the same, so the next run continues from there.
"""
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path, PurePosixPath
import posixpath
import stat
from tempfile import TemporaryDirectory
import threading
import time
from uuid import uuid4

from armchair.application.archives import RobotFile, is_recording_name
from armchair.application.jobs import Cancelled
from armchair.application.ports import MIB, absolute_robot_path

CONTENTS = ('programs', 'apps', 'logs', 'flights')
RECORDINGS = ('.zip', '.csv')
IN_MEMORY = 4 * MIB       # larger files wait in a temporary file until they are whole
GROWTH = 64 * MIB         # a log or data file may grow this much while it is read
MAX_ENTRIES = 200_000
REPORT_SECONDS = .2


@dataclass(frozen=True)
class RobotPaths:
    """Where the robot keeps what can be pulled."""
    log_path: str
    flight_folder: str

    def __post_init__(self):
        log = PurePosixPath(absolute_robot_path(self.log_path, 'Enter an absolute robot log path.'))
        folder = posixpath.normpath(absolute_robot_path(self.flight_folder,
                                                        'Enter an absolute robot flight-report folder.'))
        if '..' in PurePosixPath(self.flight_folder.strip()).parts:
            raise ValueError('Enter an absolute robot flight-report folder.')
        if not PurePosixPath(folder).name:
            raise ValueError('Choose the flight-report folder, not the robot filesystem root.')
        object.__setattr__(self, 'log_path', str(log.with_suffix('.txt') if log.suffix.lower() == '.bak' else log))
        object.__setattr__(self, 'flight_folder', folder)

    @property
    def logs(self):
        """The rotated log and the current one; together they are one history."""
        return str(PurePosixPath(self.log_path).with_suffix('.bak')), self.log_path

    def roots(self, contents):
        """Robot paths of the chosen CONTENTS."""
        if not contents or not set(contents) <= set(CONTENTS):
            raise ValueError('Select at least one of programs, apps, logs or flight reports.')
        paths = {'programs': ('/programs',), 'apps': ('/apps', '/data/apps'), 'logs': self.logs,
                 'flights': (self.flight_folder,)}
        return [path for name in CONTENTS if name in contents for path in paths[name]]


@dataclass
class Listing:
    files: list = field(default_factory=list)     # RobotFile
    missing: list = field(default_factory=list)   # chosen paths that the robot does not have
    problems: dict = field(default_factory=dict)  # robot path -> why it could not be read


@dataclass(frozen=True)
class PullProgress:
    name: str      # the file that is arriving
    done: int
    count: int
    received: int
    size: int
    rate: float    # bytes per second

    @property
    def fraction(self):
        return min(1., self.received / self.size) if self.size else self.done / max(self.count, 1)

    @property
    def text(self):
        return (f'{self.name} · {self.done:,} of {self.count:,} files · {size_text(self.received)} of '
                f'{size_text(self.size)} · {size_text(self.rate)}/s')


def size_text(value):
    if value >= MIB:
        return f'{value / MIB:.1f} MiB'
    return f'{value / 1024:.1f} KiB' if value >= 1024 else f'{value:.0f} B'


@dataclass
class PullResult:
    path: Path | None = None  # the archive, or None when nothing arrived
    downloaded: int = 0
    reused: int = 0
    problems: dict = field(default_factory=dict)
    stopped: Exception | None = None  # why the rest was not downloaded

    @property
    def complete(self):
        return self.stopped is None and not self.problems


def list_files(remote, job, roots):
    """Everything below the chosen paths, in one Listing. Links are kept as links and not followed."""
    listing, seen, folders = Listing(), {}, []

    def look(root):
        try:
            seen[root] = remote.stat(root), remote.lstat(root)
        except (FileNotFoundError, PermissionError) as error:
            seen[root] = error
    remote.each(look, roots)
    for root in roots:
        if isinstance(seen[root], FileNotFoundError):
            listing.missing.append(root)
            continue
        if isinstance(seen[root], PermissionError):
            listing.problems[root] = str(seen[root])
            continue
        found, link = seen[root]
        if stat.S_ISLNK(link.st_mode):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(root), remote.readlink(root)))
            if target in roots:
                listing.files.append(RobotFile(root, mtime=int(link.st_mtime or 0), kind='link', target=target))
                continue
        if stat.S_ISDIR(found.st_mode):
            folders.append((root, found))
        else:
            listing.files.append(_file(root, found))
    _walk(remote, job, folders, listing)
    return listing


def list_recordings(remote, folder, suffixes='.zip'):
    """RobotFiles of the recordings directly in ``folder``: regular files with a plain name."""
    return [_file(posixpath.join(folder, item.filename), item) for item in remote.listdir(folder)
            if is_recording_name(item.filename, suffixes) and stat.S_ISREG(item.st_mode or 0)
            and PurePosixPath(item.filename).name == item.filename and not any(c in item.filename for c in '\\\x00\r\n')]


def _file(path, attributes):
    return RobotFile(path, int(attributes.st_size or 0), int(attributes.st_mtime or 0), attributes.st_mode & 0o7777)


def _walk(remote, job, folders, listing):
    """Level by level, with the folders of a level side by side: every question is a round trip to the robot."""
    while folders:
        entries, targets = {}, {}

        def look(folder):
            job.status(f'Finding files in {folder}…')
            try:
                entries[folder] = list(remote.listdir(folder))
                for entry in entries[folder]:
                    if stat.S_ISLNK(entry.st_mode):
                        path = posixpath.join(folder, entry.filename)
                        targets[path] = remote.readlink(path)
            except (PermissionError, FileNotFoundError) as error:
                listing.problems[folder] = str(error)
        remote.each(look, [folder for folder, _attributes in folders])
        deeper = []
        for folder, attributes in folders:
            listing.files.append(RobotFile(folder, 0, int(attributes.st_mtime or 0), attributes.st_mode & 0o7777,
                                           'folder'))
            for entry in entries.get(folder, ()):
                path = posixpath.join(folder, entry.filename)
                if stat.S_ISDIR(entry.st_mode):
                    deeper.append((path, entry))
                elif stat.S_ISREG(entry.st_mode):
                    listing.files.append(_file(path, entry))
                elif path in targets:
                    listing.files.append(RobotFile(path, mtime=int(entry.st_mtime or 0), kind='link',
                                                   target=targets[path]))
                # Sockets, pipes and devices hold no data.
        if len(listing.files) > MAX_ENTRIES:
            raise ValueError(f'More than {MAX_ENTRIES:,} files; choose selected items instead.')
        folders = deeper


class RobotPull:
    """One download over a RobotSession that is working for ``job``.

    ``report(PullProgress)`` and ``arrived(RobotFile, reason or None)`` are called on worker threads, one at a time.
    ``validate(path, check)`` refuses a damaged recording; without it recordings are saved as they are.
    """
    def __init__(self, archives, session, job, *, transient, ip, paths, validate=None, report=lambda progress: None,
                 arrived=lambda file, reason: None):
        self._archives, self._session, self._job = archives, session, job
        self._transient, self._ip, self._paths = transient, ip, paths
        self._validate, self._report, self._arrived = validate, report, arrived
        self._lock = threading.Lock()

    def list(self, contents):
        return self._session.attempt(lambda remote: list_files(remote, self._job, self._paths.roots(contents)))

    def missing(self, files):
        """The files that the project does not hold in this size and time."""
        find = self._archives.copies(self._session.robot, self._job.check)
        return [file for file in files if file.kind == 'file' and find(file) is None]

    def run(self, listing, contents):
        """Download what is missing and pack it. Raises only when nothing could be kept, or on cancellation."""
        result = PullResult(problems=dict(listing.problems))
        if not listing.files:
            return result
        self._job.status('Checking the project for files already saved…')
        missing = self.missing(listing.files)
        with self._archives.part(self._session.robot) as part:
            wanted = [file for file in missing if not (held := part.held.get(file.path)) or not held.matches(file)]
            result.reused = sum(file.kind == 'file' for file in listing.files) - len(wanted)
            try:
                if wanted:
                    self._download(wanted, part, result)
            except Exception as error:
                result.stopped = error
            if result.downloaded or result.reused or not wanted:
                self._job.status('Saving on this computer…')
                # Only a backup can be incomplete; a log or recording added to one says nothing about the rest.
                details = {'complete': result.complete} if {'programs', 'apps'} & set(contents) else {}
                if 'logs' in contents:
                    details['log_path'] = self._paths.log_path
                if 'flights' in contents:
                    details['flight_folder'] = self._paths.flight_folder
                try:
                    result.path = self._archives.store(
                        self._session.robot, self._ip, listing.files, part, contents=contents, serial=self._session.serial,
                        unreadable=listing.problems, **details)
                except OSError as error:
                    raise OSError(f'Could not pack the downloaded files: {error}. {len(part.held)} of them are kept '
                                  'for the next attempt.') from error
        if isinstance(result.stopped, Cancelled) or result.stopped is not None and result.path is None:
            raise result.stopped
        return result

    def _download(self, files, part, result):
        self._job.status(f'Downloading {len(files)} files…')
        self._pending = {file.path: file for file in files}
        self._counts, self._started, self._reported = {}, time.monotonic(), 0.
        self._count, self._size = len(files), sum(file.size for file in files)
        with TemporaryDirectory(prefix='armchair-pull-') as folder:
            def fetch(remote, file):
                reason = self._fetch(remote, file, part, Path(folder))
                with self._lock:
                    del self._pending[file.path]
                    if reason:
                        result.problems[file.path] = reason
                    else:
                        result.downloaded += 1
                    self._arrived(file, reason)  # one at a time
            while self._pending:
                before = len(self._pending)
                try:
                    self._session.attempt(lambda remote: remote.each(lambda file: fetch(remote, file),
                                                                     list(self._pending.values())))
                except Exception as error:
                    self._job.check()
                    # A poor link is given up only when nothing at all arrives between two drops.
                    if not self._transient(error) or len(self._pending) == before:
                        raise

    def _fetch(self, remote, file, part, folder):
        """Add one file to the part file. Returns why it cannot be read, or None."""
        recording = is_recording_name(file.path, RECORDINGS) and posixpath.dirname(file.path) == self._paths.flight_folder
        in_memory = file.size <= IN_MEMORY and not (recording and self._validate)
        local = None if in_memory else folder / (uuid4().hex + PurePosixPath(file.path).suffix)
        try:
            with BytesIO() if in_memory else local.open('w+b') as stream:
                try:
                    size = remote.download(file.path, stream, file.size, compress=file.path in self._paths.logs,
                                           grow_to=None if recording else file.size + GROWTH,
                                           progress=lambda count: self._progress(file, count))
                    if recording:
                        self._check_recording(remote, file, stream, local)
                except Exception as error:
                    self._job.check()
                    if self._transient(error):
                        raise
                    return self._job.redact(error) or type(error).__name__
                stream.seek(0)
                part.add(file._replace(size=size), stream)
        finally:
            if local is not None:
                local.unlink(missing_ok=True)
        self._progress(file, file.size)
        return None

    def _check_recording(self, remote, file, stream, local):
        now = remote.stat(file.path)
        if (now.st_size, int(now.st_mtime or 0)) != (file.size, file.mtime):
            raise ValueError('The recording changed on the robot during the download.')
        if self._validate:
            stream.flush()
            self._validate(local, self._job.check)

    def _progress(self, file, count):
        with self._lock:
            self._counts[file.path] = count
            now = time.monotonic()
            if now - self._reported < REPORT_SECONDS:
                return
            self._reported = now
            received = sum(self._counts.values())
            self._report(PullProgress(PurePosixPath(file.path).name, self._count - len(self._pending), self._count,
                                      received, max(self._size, received), received / max(now - self._started, .001)))
