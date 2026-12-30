"""Robot logs: fetch the log and its rotated history into the project, and offer the ones already there."""
from armchair.application.robot_pull import RobotPull
from armchair.application.robot_session import RobotSession

READING = 'Reading log and preparing charts…'


def saved_logs(archives, check=lambda: None):
    """[(label, paths oldest first)] of every archive in the project that holds a log, newest first."""
    return [(f'{archive.label} · {archive.path.stem[-10:]}' if archive.robot else archive.label, archive.logs())
            for archive in archives.all(check) if archive.logs()]


def fetch_logs(robot_files, archives, credentials, job, *, paths, load_logs):
    """LogData from the robot; the files themselves are kept in the robot's archive.

    Only a missing rotated log is acceptable; any other error fails the fetch rather than show partial history.
    """
    session = RobotSession(robot_files, credentials)
    with session.working(job):
        pull = RobotPull(archives, session, job, transient=robot_files.transient, ip=credentials.ip, paths=paths,
                         report=lambda progress: _show(job, progress))
        listing = pull.list(['logs'])
        if paths.log_path in listing.missing:
            raise FileNotFoundError(f'The robot has no log at {paths.log_path}.')
        result = pull.run(listing, ['logs'])
        session.close()
    if not result.complete:
        raise result.stopped or OSError('; '.join(f'{path}: {reason}' for path, reason in result.problems.items()))
    job.progress(None)
    job.status(READING)
    saved = [result.path / file.path.lstrip('/') for file in listing.files]
    data = load_logs(saved, job.check, source=f'{credentials.ip} · ' + ' + '.join(path.name for path in saved))
    data.metadata['saved_in'] = result.path.name
    if listing.missing:
        data.metadata['warning'] = 'Backup not found · Current log only'
    return data


def _show(job, progress):
    job.progress(progress.fraction)
    job.status(f'Downloading {progress.text}')
