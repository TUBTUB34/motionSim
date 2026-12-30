"""Flight recordings in the project and on the robot.

The project's recordings are the files in its Flight reports folder, the verified downloads that earlier versions kept
in ``robot-<id>`` folders there (NFR-14), and those inside the robots' archives.
"""
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath

from armchair.application.archives import MANIFEST, read_manifest, registered_path
from armchair.application.robot_pull import Listing, RobotPull, list_recordings
from armchair.application.robot_session import RobotSession

RETRIEVAL = 'Flight report retrieval'  # the job name of every request to a robot


# In the project --------------------------------------------------------------------------
@dataclass(frozen=True)
class SavedRecording:
    path: Path       # may lie inside an archive, see archives.open_saved
    time: datetime   # the robot's local time in the file name, else when the file was written
    robot: str = ''
    program: str = ''


def recording_time(name, modified):
    """The moment a recording was made. The controller writes it into the file name, in its own local time."""
    try:
        return datetime.strptime(PurePosixPath(name).stem, 'recording%Y%m%d_%H_%M_%S')
    except ValueError:
        return datetime.fromtimestamp(modified)


def project_recordings(archives, folder, discover, program_of, check=lambda: None):
    """SavedRecordings of the project, newest first, each once however many backups hold it.

    ``discover(folder, check)`` finds loose files; ``program_of(path)`` reads one name from a recording. This opens every
    file: call it from a job.
    """
    found = {}

    def add(name, size, modified, path, robot):
        key = PurePosixPath(name).name, size, int(modified)
        if key not in found:
            check()
            found[key] = SavedRecording(path, recording_time(name, modified), robot, program_of(path))
    for archive in archives.all(check):
        for file in archive.recordings():
            add(file.path, file.size, file.mtime, archive.inside(file.path), archive.label if archive.robot else '')
    for path in discover(folder, check):
        if '.part.' not in path.name and not path.is_symlink():
            add(path.name, path.stat().st_size, path.stat().st_mtime, path, '')
    for path, record, serial in _library(folder):
        add(record['remote'], record.get('size'), record.get('mtime') or 0, path, f'Robot {serial}' if serial else '')
    return sorted(found.values(), key=lambda recording: (recording.time, recording.path.name), reverse=True)


def _library(root):
    """Registered downloads of earlier versions. Unfinished and unregistered files are left out."""
    for manifest in sorted(Path(root).glob(f'robot-*/{MANIFEST}')):
        if manifest.parent.is_symlink():
            continue
        data = read_manifest(manifest.parent)
        for remote, record in data['files'].items():
            path = registered_path(manifest.parent, record)
            if path is not None:
                yield path, {**record, 'remote': remote}, data.get('serial', '')


# On the robot ----------------------------------------------------------------------------
@dataclass(frozen=True)
class RemoteFlight:
    file: object              # archives.RobotFile
    saved: bool = False       # the project holds this version of it
    problem: str = ''         # why the last attempt failed

    path = property(lambda self: self.file.path)
    size = property(lambda self: self.file.size)
    name = property(lambda self: PurePosixPath(self.file.path).name)
    time = property(lambda self: recording_time(self.file.path, self.file.mtime))


class FlightRetrieval:
    """Lists one robot's recordings and downloads them into its archive, over a connection that stays open between jobs.

    ``entries`` stays readable after a job was cancelled. Events: ``identified``, ``arrived`` (RemoteFlight) and
    ``progress`` (PullProgress).
    """

    def __init__(self, robot_files, archives, credentials, *, paths, validate):
        self.credentials, self.paths = credentials, paths
        self._robot_files, self._archives, self._validate = robot_files, archives, validate
        self._session = RobotSession(robot_files, credentials, opened=lambda job: job.emit('identified'))
        self.entries = []     # RemoteFlight, newest first
        self.archive = None   # where the last download was saved

    fingerprint = property(lambda self: self._session.fingerprint)
    serial = property(lambda self: self._session.serial)

    def close(self):
        """Drop the connection. Safe while no job of this object is running."""
        self._session.close()

    def refresh(self, job):
        """List the robot's folder again. The old listing is gone even when this fails."""
        self.entries = []
        if not self._session.is_open:
            self._session.forget()
        with self._session.working(job):
            job.status('Loading available flight reports…')
            files = self._session.attempt(self._list)
            missing = {file.path for file in self._pull(job).missing(files)}
            entries = [RemoteFlight(file, file.path not in missing) for file in files]
            self.entries = sorted(entries, key=lambda entry: (entry.time, entry.name), reverse=True)

    def download(self, job, paths=None):
        """Download these robot paths, or everything that is not saved. Returns a PullResult."""
        chosen = {entry.path: entry for entry in self.entries if not entry.saved and (paths is None or entry.path in paths)}

        def arrived(file, reason):
            entry = replace(chosen[file.path], saved=not reason, problem=reason or '')
            self.entries = [entry if other.path == entry.path else other for other in self.entries]
            job.emit('arrived', entry)
        with self._session.working(job):
            self._session.attempt(lambda remote: None)  # the same robot must still be there
            pull = self._pull(job, report=lambda progress: job.emit('progress', progress), arrived=arrived)
            result = pull.run(Listing([entry.file for entry in chosen.values()]), ['flights'])
        self.archive = result.path
        return result

    def _pull(self, job, **handlers):
        return RobotPull(self._archives, self._session, job, transient=self._robot_files.transient,
                         ip=self.credentials.ip, paths=self.paths, validate=self._validate, **handlers)

    def _list(self, remote):
        folder = self.paths.flight_folder
        try:
            return list_recordings(remote, folder)
        except FileNotFoundError:
            raise FileNotFoundError(f'The robot has no folder {folder}.') from None
        except PermissionError:
            raise PermissionError(f'The robot does not let this user read {folder}.') from None
