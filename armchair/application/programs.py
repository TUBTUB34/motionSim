"""Pulls a snapshot of the saved programs from a robot. Nothing on the robot is changed."""
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import threading
import time

from armchair.application.ports import MIB
from armchair.application.transfer_progress import REPORT_SECONDS
from armchair.domain.program_sources import MAX_SOURCE_BYTES, SOURCE_SUFFIXES

ROOTS = ('/programs', '/program')
MAX_FILES = 4000
MAX_TOTAL_BYTES = 128 * MIB
MAX_ENTRIES = 100_000
MAX_FOLDERS = 4096
MAX_DEPTH = 32
WINDOWS_DEVICE_NAMES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} | {
    f'{prefix}{number}' for prefix in ('COM', 'LPT') for number in '123456789¹²³'}


def pull_programs(robot_files, credentials, job, destination):
    """Download every URP, script and installation into a new folder in ``destination``; returns that folder.

    The snapshot is one moment on the robot: a source that changes before the last check discards all of it.
    """
    destination = Path(destination)
    job.status('Connecting to robot to retrieve program sources…')
    with robot_files.connect(credentials, job) as remote:
        root = _programs_folder(remote)
        files = _list_sources(remote, job, root)
        if not any(path.suffix.lower() == '.urp' for path in files):
            raise ValueError(f'No URP files found in {root}. Choose a local folder or save the program on the robot.')
        staging = Path(tempfile.mkdtemp(prefix=f'.robot-programs-{credentials.ip.replace(":", "-")}-', dir=destination))
        try:
            _download(remote, job, files, root, staging)
            job.check()
            # Published under its random name, so an earlier download is never replaced.
            return staging.rename(staging.with_name(staging.name[1:]))
        finally:
            shutil.rmtree(staging, ignore_errors=True)  # gone already when it was published


def _programs_folder(remote):
    for root in ROOTS:
        try:
            attributes = remote.stat(root)
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(attributes.st_mode):
            raise ValueError(f'Robot source path is not a directory: {root}')
        return root
    raise FileNotFoundError('Robot programs folder not found: /programs or /program.')


def _list_sources(remote, job, root):
    """{path: listed attributes} of the program files below ``root``, within fixed limits. Links are not followed."""
    pending = [(PurePosixPath(root), 0)]
    files, total, entries, folders, links = {}, 0, 0, 0, 0
    while pending:
        folder, depth = pending.pop()
        folders += 1
        if depth > MAX_DEPTH:
            raise ValueError('Robot programs folder nesting exceeds the supported limit.')
        if folders > MAX_FOLDERS:
            raise ValueError('Too many robot program folders to download.')
        if depth and not stat.S_ISDIR(remote.lstat(str(folder)).st_mode):
            raise OSError(f'Robot program folder changed during listing: {folder}')
        job.status(f'Finding saved programs in {folder}…')
        names = set()
        for entry in remote.listdir(str(folder)):
            job.check()
            entries += 1
            if entries > MAX_ENTRIES:
                raise ValueError('Too many entries in the robot programs folder.')
            path = folder / entry.filename
            is_folder = stat.S_ISDIR(entry.st_mode)
            links += stat.S_ISLNK(entry.st_mode)
            if not is_folder and not (stat.S_ISREG(entry.st_mode) and path.suffix.lower() in SOURCE_SUFFIXES):
                continue
            name = storable_name(entry.filename)
            if name.casefold() in names:
                raise ValueError(f'Ambiguous Windows filename in {folder}: {name}')
            names.add(name.casefold())
            if is_folder:
                pending.append((path, depth + 1))
                continue
            if not 0 <= entry.st_size <= MAX_SOURCE_BYTES:
                raise ValueError(f'Robot source exceeds the 16 MiB file limit: {path}')
            files[path] = entry
            total += entry.st_size
            if len(files) > MAX_FILES or total > MAX_TOTAL_BYTES:
                raise ValueError('Robot program sources exceed the 4,000 file / 128 MiB snapshot limit.')
    if links:
        job.status(f'Skipped {links} symbolic links; only regular program sources are downloaded.')
    return dict(sorted(files.items(), key=lambda item: str(item[0])))


def storable_name(name):
    """The name, when Windows can store it unchanged; program sources are matched by their exact names."""
    if (name in ('', '.', '..') or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name) or name.endswith((' ', '.'))
            or name.partition('.')[0].rstrip(' ').upper() in WINDOWS_DEVICE_NAMES):
        raise ValueError(f'Robot filename cannot be saved safely: {name!r}')
    return name


def _download(remote, job, files, root, staging):
    progress = _Progress(remote, job, files)

    def unchanged(path, when):
        """The size and time must still be those of the listing."""
        now, listed = remote.lstat(str(path)), files[path]
        if not stat.S_ISREG(now.st_mode) or (now.st_size, now.st_mtime) != (listed.st_size, listed.st_mtime):
            raise OSError(f'Robot source changed {when}; retry: {path}')

    def copy(path):
        unchanged(path, 'before download')
        local = staging / PurePosixPath(root).name / path.relative_to(root)
        local.parent.mkdir(parents=True, exist_ok=True)
        with local.open('xb') as stream:
            remote.download(str(path), stream, files[path].st_size,
                            progress=lambda count: progress.received(path, count))
            stream.flush()
            os.fsync(stream.fileno())
        unchanged(path, 'during download')
        progress.finished()

    remote.each(copy, files)
    # Saving a program replaces its URP, script and installation, perhaps after the first of them was copied.
    remote.each(lambda path: unchanged(path, 'while downloading the snapshot'), files)


class _Progress:
    """One status line for files that may arrive side by side, each reporting its own count."""

    def __init__(self, remote, job, files):
        self._remote, self._job, self._files = remote, job, files
        self._total = sum(entry.st_size for entry in files.values())
        self._lock = threading.Lock()
        self._counts, self._done, self._reported = {}, 0, 0.

    def received(self, path, count):
        with self._lock:
            self._counts[path] = count
            now = time.monotonic()
            if now - self._reported < REPORT_SECONDS and count < self._files[path].st_size:
                return
            self._reported = now
            self._job.status(f'Downloading program sources · {self._done}/{len(self._files)} files · '
                             f'{sum(self._counts.values()) / MIB:.2f}/{self._total / MIB:.2f} MiB · {path.name} · '
                             f'{self._remote.engine}')

    def finished(self):
        with self._lock:
            self._done += 1
