"""Collects a robot's logs and recordings into a new dataset for a Robot Status review.

What the project does not hold yet is downloaded into the robot's archive, like any other download. The dataset is a
copy of the chosen files from there. Its manifest says what every file is and what is missing, also after a failure or
cancellation.
"""
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tempfile

from armchair.application.archives import RobotFile, open_saved, read_archive
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, MIB
from armchair.application.robot_pull import RECORDINGS, Listing, RobotPaths, RobotPull, list_recordings
from armchair.application.robot_session import RobotSession
from armchair.domain.log_events import MAX_LOG_BYTES
from armchair.domain.recording import MAX_TELEMETRY_BYTES

DATASET_MANIFEST = 'diagnostic_manifest.json'
FILE_LIMITS = {'log': MAX_LOG_BYTES, 'flight': MAX_TELEMETRY_BYTES}


@dataclass(frozen=True)
class Limits:
    files: int = 500
    total_bytes: int = 2 * 1024 * MIB


@dataclass(frozen=True)
class Source:
    """A log or recording on the robot, and its name in the dataset."""
    kind: str  # 'log' or 'flight'
    file: RobotFile
    local_name: str

    @property
    def local_path(self):
        return f'{self.kind}s/{self.local_name}'


class SourceCollection:
    """One collection run. Its folder, records and warnings stay readable after ``run`` failed or was cancelled."""

    def __init__(self, robot_files, archives, credentials, *, destination, workspace, adapters, log_path=LOG_PATH,
                 flight_folder=FLIGHT_FOLDER, limits=Limits()):
        self.paths = RobotPaths(log_path, flight_folder)
        self._robot_files, self._archives, self._credentials = robot_files, archives, credentials
        self._destination, self._workspace, self._adapters = Path(destination), workspace, adapters
        self._limits = limits
        self.folder = None     # the dataset, once it exists
        self.archive = None    # the robot's archive that holds the originals
        self.records = []      # one dict per source, as written to the manifest
        self.warnings = []
        self.message = ''

    @property
    def complete(self):
        return bool(self._saved()) and not self.warnings

    def run(self, job):
        """Collect; returns this object. Raises when nothing was saved or on cancellation; finished files stay."""
        self._job = job
        self._workspace.prepare(self._destination)
        self.folder = Path(tempfile.mkdtemp(prefix=f'robot-diagnostics-{datetime.now():%Y%m%d-%H%M%S}-',
                                            dir=self._destination))
        try:
            self._session = RobotSession(self._robot_files, self._credentials)
            with closing(self._session), self._session.working(job):
                self._write_manifest('collecting')
                self._collect()
            if not self._saved():
                raise OSError('No usable diagnostic sources were retrieved.')
            job.check()
            self.message = self._summary()
            self._write_manifest('complete' if self.complete else 'partial')
        except Exception as error:
            self.message = ('Collection cancelled. Files that arrived are kept in the robot’s backup file.'
                            if job.stopping else self._text(error))
            self._warn(self.message)
            self._write_manifest('cancelled' if job.stopping else 'failed')
            raise
        return self

    def _collect(self):
        self._session.attempt(lambda remote: None)  # a refused login is not a missing source
        sources = self._within_limits(self._find_logs() + self._find_flights())
        if not sources:
            return
        downloaded = set()

        def arrived(file, reason):
            if not reason:
                downloaded.add(file.path)
        pull = RobotPull(self._archives, self._session, self._job, transient=self._robot_files.transient,
                         ip=self._credentials.ip, paths=self.paths, validate=self._adapters.validate_recording,
                         report=self._show, arrived=arrived)
        result = pull.run(Listing([source.file for source in sources]), ['logs', 'flights'])
        if result.stopped is not None:
            self._warn(f'Connection lost: {self._text(result.stopped)}')
        self.archive = result.path
        held = read_archive(result.path).members if result.path else {}
        for source in sources:
            path = source.file.path
            file = held.get(path)  # maybe an older version, from an earlier download
            if path in result.problems or not file or file.mtime != source.file.mtime or file.size < source.file.size:
                self._failed(source, result.problems.get(path) or 'The connection was lost before it arrived.')
            else:
                self._copy(source, file, 'downloaded' if path in downloaded else 'reused')

    def _show(self, progress):
        self._job.progress(progress.fraction)
        self._job.status(f'Downloading {progress.text}')

    # What the robot has -------------------------------------------------------------------
    def _find_logs(self):
        logs = []
        for path, name in zip(self.paths.logs, ('log_history.bak', 'log_history.txt')):
            try:
                found = self._session.attempt(lambda remote: remote.stat(path))
            except Exception as error:
                self._job.check()
                self._failed(Source('log', RobotFile(path), name), self._text(error),
                             'missing' if isinstance(error, FileNotFoundError) else 'failed')
                continue
            logs.append(Source('log', RobotFile(path, int(found.st_size or 0), int(found.st_mtime or 0)), name))
        return logs

    def _find_flights(self):
        """Newest first, so a limit leaves out the oldest."""
        self._job.status('Finding flight recordings…')
        folder = self.paths.flight_folder
        try:
            files = self._session.attempt(lambda remote: list_recordings(remote, folder, RECORDINGS))
        except Exception as error:
            self._job.check()
            self._failed(Source('flight', RobotFile(folder), ''), self._text(error),
                         'missing' if isinstance(error, FileNotFoundError) else 'failed')
            return []
        if not files:
            self._warn('No supported flight recordings were found; flight evidence is unavailable.')
        files.sort(key=lambda file: (file.mtime, file.path), reverse=True)
        return [Source('flight', file, _flight_name(file.path)) for file in files]

    def _within_limits(self, sources):
        chosen, total = [], 0
        for source in sources:
            size = source.file.size
            if not size:
                self._failed(source, 'Source is empty and contains no diagnostic evidence.')
            elif size > FILE_LIMITS[source.kind]:
                self._failed(source, f'Source exceeds the {FILE_LIMITS[source.kind] // MIB} MiB file limit.')
            elif len(chosen) >= self._limits.files or total + size > self._limits.total_bytes:
                self._record(source, 'skipped', error='Diagnostic limit reached.')
                self._warn(f'Diagnostic limit of {self._limits.files} files or {self._limits.total_bytes // MIB} MiB '
                           'reached; the oldest recordings were not retrieved.')
            else:
                chosen.append(source)
                total += size
        return chosen

    # The dataset ----------------------------------------------------------------------------
    def _copy(self, source, held, status):
        target = self.folder / source.local_path
        target.parent.mkdir(exist_ok=True)
        digest = hashlib.sha256()
        with (open_saved(self.archive / held.path.lstrip('/')) as saved,
              self._adapters.atomic_file(target, check=self._job.check) as stream):
            while block := saved.read(MIB):
                self._job.check()
                digest.update(block)
                stream.write(block)
        self._record(source, status, path=source.local_path, origin=self.archive.name, size=held.size,
                     mtime=held.mtime, sha256=digest.hexdigest())

    def _saved(self, *states):
        return [record for record in self.records if record['status'] in (states or ('downloaded', 'reused'))]

    def _record(self, source, status, *, path=None, **details):
        self.records.append(dict(kind=source.kind, remote_path=source.file.path, path=path, status=status, **details))

    def _failed(self, source, reason, status='failed'):
        self._record(source, status, error=reason)
        self._warn(f'{source.kind.title()} {PurePosixPath(source.file.path).name}: {reason}')

    def _text(self, error):
        return self._job.redact(error) or type(error).__name__

    def _warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)
        self._job.status(text)

    def _summary(self):
        counts = Counter(record['status'] for record in self._saved())
        parts = [f'{counts[status]} {text}' for status, text in (('reused', 'already in the project'),
                                                                 ('downloaded', 'downloaded')) if counts[status]]
        return f'Diagnostic sources saved: {", ".join(parts)} · {self.archive.name}'

    def _write_manifest(self, status):
        """Written without a cancellation check, so the dataset always describes itself."""
        identity = dict(serial='', robot_id=None, fingerprint=None)
        if self._session.fingerprint:
            identity = dict(serial=self._session.serial, fingerprint=self._session.fingerprint,
                            robot_id=self._session.robot)
        data = dict(schema_version=2, status=status, collected_at=datetime.now(timezone.utc).isoformat(), **identity,
                    warnings=self.warnings, files=self.records, archive=str(self.archive) if self.archive else None,
                    limits=dict(files=self._limits.files, total_bytes=self._limits.total_bytes))
        try:
            with self._adapters.atomic_file(self.folder / DATASET_MANIFEST, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, indent=2)
        except OSError as error:
            raise OSError(f'Could not save diagnostic coverage manifest: {error}') from error


def _flight_name(path):
    """A readable name that differs for every robot path."""
    path = PurePosixPath(path)
    stem = re.sub(r'[^A-Za-z0-9_.-]', '_', path.stem)[:100]
    return f'flight-{stem}-{hashlib.sha256(str(path).encode()).hexdigest()[:12]}{path.suffix.lower()}'
