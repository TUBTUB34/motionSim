"""Fetch the robot log and its rotated history, read-only, and analyse them as one timeline."""
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from armchair.application.ports import absolute_robot_path
from armchair.application.transfer_progress import download_progress
from armchair.domain.log_events import MAX_LOG_BYTES

READING = 'Reading log and preparing charts…'


def log_pair(path):
    """(current log, rotated .bak) from the robot path of either one; together they are one history."""
    current = PurePosixPath(absolute_robot_path(path, 'Enter an absolute robot log path.'))
    if current.suffix.lower() == '.bak':
        current = current.with_suffix('.txt')
    return str(current), str(current.with_suffix('.bak'))


def fetch_logs(robot_files, credentials, job, *, remote_path, folder):
    """Download into ``folder``. Returns (paths, oldest first, whether the rotated log was missing).

    Only a missing rotated log is acceptable; any other error fails the fetch rather than show partial history.
    """
    current, rotated = log_pair(remote_path)
    paths, missing_backup = [], False
    job.status('Connecting to robot over SSH…')
    with robot_files.connect(credentials, job) as remote:
        for path in (rotated, current):
            try:
                size = remote.stat(path).st_size
            except FileNotFoundError:
                if path == current:
                    raise
                missing_backup = True
                continue
            if size > MAX_LOG_BYTES:
                raise ValueError('Robot log exceeds 64 MiB per file. Retrieve a smaller log.')
            local = Path(folder) / PurePosixPath(path).name
            with local.open('wb') as stream:
                # The robot keeps writing to its log, so rows appended meanwhile are included.
                remote.download(path, stream, size, compress=True, grow_to=MAX_LOG_BYTES,
                                progress=download_progress(remote, job, local.name, size))
            paths.append(local)
    return paths, missing_backup


def fetch_and_load(robot_files, credentials, job, *, remote_path, save_to, load_logs, save_log_pair):
    """LogData from the robot, with the original files also kept at ``save_to`` when given.

    A failed save is reported in ``metadata['save_error']``: it must not cost the user the analysis.
    """
    with TemporaryDirectory(prefix='ur-log-') as folder:
        paths, missing_backup = fetch_logs(robot_files, credentials, job, remote_path=remote_path, folder=folder)
        job.progress(None)
        job.status(READING)
        data = load_logs(paths, job.check, source=f'{credentials.ip} · ' + ' + '.join(path.name for path in paths))
        if missing_backup:
            data.metadata['warning'] = 'Backup not found · Current log only'
        if save_to:
            try:
                data.metadata['saved_logs'] = [str(path) for path in save_log_pair(paths, save_to, job.check)]
            except (OSError, ValueError) as error:
                data.metadata['save_error'] = job.redact(error)
    return data
