"""Archive robot data in one TAR. The robot's temporary copy is removed only after a complete local save."""
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
from uuid import uuid4

from armchair.application.jobs import Cancelled
from armchair.application.logs import log_pair
from armchair.application.ports import absolute_robot_path
from armchair.application.transfer_progress import download_progress

CONTENTS = ('programs', 'apps', 'logs', 'flights')


def backup_filename(project, date=None):
    """A portable name with the UTC date; see ``unique_destination`` for names already taken."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', '-', project.strip()).strip(' .-')
    if not name:
        raise ValueError('Enter a project name for this backup.')
    # Leave room for the date and collision suffix under common filename limits.
    while len(name.encode('utf-8')) > 140:
        name = name[:-1]
    return f'{name}-{date or datetime.now(timezone.utc).date().isoformat()}.tar'


def unique_destination(folder, filename):
    destination = Path(folder) / filename
    while destination.exists():
        destination = Path(folder) / f'{Path(filename).stem}-{uuid4().hex[:8]}.tar'
    return destination


def backup_sources(contents, *, log_path, flight_folder):
    """Robot paths for the chosen CONTENTS, as (path, 'directory' or 'file'). Unused paths are not validated."""
    if not contents or not set(contents) <= set(CONTENTS):
        raise ValueError('Select at least one of programs, apps, logs or flight reports.')
    sources = []
    if 'programs' in contents:
        sources.append(('/programs', 'directory'))
    if 'apps' in contents:
        sources += [('/apps', 'directory'), ('/data/apps', 'directory')]
    if 'logs' in contents:
        sources += [(path, 'file') for path in log_pair(log_path)]
    if 'flights' in contents:
        folder = posixpath.normpath(absolute_robot_path(flight_folder, 'Enter an absolute robot flight-report folder.'))
        if not PurePosixPath(folder).name:
            raise ValueError('Choose the flight-report folder, not the robot filesystem root.')
        sources.append((folder, 'directory'))
    return list(dict.fromkeys(sources))


def back_up(robot_files, credentials, job, *, sources, destination, atomic_file):
    """Back up what exists of ``sources``. Returns what happened; failures are raised with the same detail."""
    skipped = []
    try:
        job.status('Connecting to robot for backup…')
        with robot_files.connect(credentials, job) as remote:
            available = _available(remote, sources, skipped)
            left_behind, changed = archive_to_file(remote, job, available, destination, atomic_file=atomic_file)
        rest = f', but {left_behind}' if left_behind else ' · Robot copy removed'
        if changed:
            rest += ' · Changed while the robot read it, so its last lines may be missing: ' + ', '.join(changed)
        return f'Saved backup to {destination}{rest}' + _skipped_text(skipped)
    except Exception as error:
        kind, detail = (Cancelled if job.stopping else OSError), error or type(error).__name__
        if job.stopping and not isinstance(error, Cancelled):
            detail = 'Backup cancelled.'
        raise kind(job.redact(f'Backup not saved · {detail}') + _skipped_text(skipped)) from error


def archive_to_file(remote, job, sources, destination, *, atomic_file):
    """Archive ``sources`` on the robot, download and verify the archive, publish it, then remove the robot's copy.

    A failure or cancellation keeps the robot's copy and names its path. Returns what a failed clean-up left on the
    robot, or '', and the files that changed while they were archived. ``atomic_file`` is
    ``services.adapters.atomic_file``.
    """
    folder = f'/tmp/ur-backup-{uuid4().hex}'
    path = f'{folder}/backup.tar'
    try:
        job.status(f'Creating backup of {" and ".join(sources)} on robot…')
        changed = remote.make_archive(sources, folder)
        job.check()
        size = remote.stat(path).st_size
        if size <= 0:
            raise OSError('Robot produced an empty archive.')
        with atomic_file(destination, check=job.check) as stream:
            # tar output is uncompressed, so compression on the wire helps slow links most here.
            remote.download(path, stream, size, compress=True, progress=download_progress(remote, job, 'backup', size))
            if remote.stat(path).st_size != size:
                raise OSError('Robot archive changed during download. Please retry.')
    except Exception as error:
        # Cancelling closes the connection, so the error itself may only say that it is gone.
        kind, detail = (Cancelled, 'Backup cancelled.') if job.stopping else (OSError, error or type(error).__name__)
        raise kind(f'{detail} · Check robot archive at {path} (may be incomplete if creation was '
                   'interrupted).') from error
    try:
        job.status('Backup saved · Removing temporary robot archive…')
        remote.remove_archive(path)
    except Exception as error:
        return (job.redact(f'robot cleanup failed: {error or type(error).__name__} · Check robot archive at {path}.'),
                changed)
    return '', changed


def _available(remote, sources, skipped):
    """Existing sources. Absent ones are listed in ``skipped``; access, type and I/O errors are never hidden."""
    available = []
    for path, kind in sources:
        try:
            mode = remote.stat(path).st_mode
        except FileNotFoundError:
            skipped.append(path)
            continue
        if not (stat.S_ISDIR if kind == 'directory' else stat.S_ISREG)(mode):
            raise OSError(f'Backup source is not a {kind}: {path}')
        available.append(path)
    if not available:
        raise OSError('No backup sources found; all requested paths are missing.')
    return available


def _skipped_text(skipped):
    return ' · Skipped missing sources: ' + ', '.join(skipped) if skipped else ''
