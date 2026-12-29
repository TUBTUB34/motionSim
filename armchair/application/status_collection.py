"""Collects a robot's logs and recordings into a new dataset for a Robot Status review.

Files the project already holds are copied from it after they are checked against the robot. When it holds none of
them, one archive of all is made, saved in Backups and used. Whatever is still missing is downloaded file by file.
The dataset's manifest says where every file came from and what is missing, also after a failure or cancellation.
"""
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import errno
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile
import tempfile
import zipfile
import zlib

from armchair.application.backups import archive_to_file, backup_filename, log_pair, unique_destination
from armchair.application.flights import file_digest, is_recording, robot_folder_name
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, MIB, absolute_robot_path
from armchair.application.robot_session import RobotSession
from armchair.application.saved_sources import DATASET_MANIFEST, SavedSources, Source
from armchair.application.transfer_progress import download_progress
from armchair.domain.log_events import MAX_LOG_BYTES
from armchair.domain.recording import MAX_TELEMETRY_BYTES, TELEMETRY_MEMBER

FILE_LIMITS = {'log': MAX_LOG_BYTES, 'flight': MAX_TELEMETRY_BYTES}


@dataclass(frozen=True)
class Limits:
    files: int = 500
    total_bytes: int = 2 * 1024 * MIB
    listing_entries: int = 10_000


class SourceCollection:
    """One collection run. Its folder, records and warnings stay readable after ``run`` failed or was cancelled."""

    def __init__(self, robot_files, credentials, *, destination, workspace, adapters, log_path=LOG_PATH,
                 flight_folder=FLIGHT_FOLDER, limits=Limits()):
        self.log_path, _rotated = log_pair(log_path)
        self.flight_folder = absolute_robot_path(flight_folder, 'Enter an absolute robot flight-report directory.')
        self._robot_files, self._credentials = robot_files, credentials
        self._destination, self._workspace, self._adapters = Path(destination), workspace, adapters
        self._limits = limits
        self.folder = None     # the dataset, once it exists
        self.archive = None    # the backup this run saved
        self.records = []      # one dict per source, as written to the manifest
        self.warnings = []
        self.message = ''
        self._left_on_robot = ''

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
            self.message = ('Collection cancelled. Completed source files were preserved.' if job.stopping
                            else self._text(error))
            self._warn(self.message)
            self._write_manifest('cancelled' if job.stopping else 'failed')
            raise
        return self

    def _collect(self):
        self._session.attempt(lambda remote: None)  # the identity decides which saved files may be reused
        sources = self._find_logs() + self._find_flights()
        self._job.status('Checking the project for files already saved…')
        self._library = SavedSources(self._workspace, self._destination, self._session.fingerprint,
                                     self._session.serial, self._job.check)
        readable = [source for source in sources if source.size is not None]
        for source in readable:
            self._reuse(source)
        if readable and not self._saved():
            self._collect_archive(readable)
        reused = {record['remote_path'] for record in self._saved()}
        for source in sources:
            if source.path in reused:
                continue
            if len(self._saved()) >= self._limits.files:
                self._record(source, 'skipped', error='Diagnostic file limit reached.')
                self._warn('Diagnostic file limit reached; remaining sources were not retrieved.')
                break
            self._download(source)

    # What the robot has -------------------------------------------------------------------
    def _find_logs(self):
        """The rotated log and the current one. One that cannot be read is left to the download, which records why."""
        logs = []
        for path, name in zip(log_pair(self.log_path)[::-1], ('log_history.bak', 'log_history.txt')):
            try:
                found = self._session.attempt(lambda remote: remote.stat(path))
                logs.append(Source('log', path, name, int(found.st_size or 0), int(found.st_mtime or 0)))
            except Exception:
                self._job.check()
                logs.append(Source('log', path, name))
        return logs

    def _find_flights(self):
        self._job.status('Finding flight recordings…')
        try:
            # The whole listing is read before any download starts: replies of the two must not interleave.
            entries = self._session.attempt(lambda remote: list(remote.listdir(self.flight_folder)))
        except Exception as error:
            self._job.check()
            self.records.append(dict(kind='flight', remote_path=self.flight_folder, path=None, status=_failure(error),
                                     error=self._text(error)))
            self._warn(f'Flight recordings: {self._text(error)}')
            return []
        if len(entries) > self._limits.listing_entries:
            self._warn('Flight directory scan limit reached; historical coverage is incomplete.')
            entries = entries[:self._limits.listing_entries]
        flights = [self._flight(entry) for entry in entries if is_recording(entry, ('.zip', '.csv'))]
        if not flights:
            self._warn('No supported flight recordings were found; flight evidence is unavailable.')
        return flights

    def _flight(self, entry):
        path = str(PurePosixPath(self.flight_folder) / entry.filename)
        stem, suffix = re.sub(r'[^A-Za-z0-9_.-]', '_',
                              Path(entry.filename).stem)[:100], Path(entry.filename).suffix.lower()
        name = f'flight-{stem}-{hashlib.sha256(path.encode()).hexdigest()[:12]}{suffix}'
        return Source('flight', path, name, int(entry.st_size or 0), int(entry.st_mtime or 0))

    # Local copies ---------------------------------------------------------------------------
    def _reuse(self, source, origin=''):
        """Copy a matching saved file into the dataset. ``origin`` replaces where the manifest says it came from."""
        if len(self._saved()) >= self._limits.files:
            return
        for found_in, open_copy, expected in self._library.candidates(source, self._read_tail):
            self._job.status(f'Using {source.name} from {found_in}')
            try:
                with open_copy() as saved, self._atomic(source) as stream:
                    digest = hashlib.sha256()
                    while block := saved.read(MIB):
                        self._job.check()
                        digest.update(block)
                        stream.write(block)
                    stream.flush()
                    if expected not in (None, digest.hexdigest()) or not _is_intact(stream.name):
                        raise ValueError('The saved copy does not match its record.')
            except (OSError, ValueError, tarfile.TarError, EOFError):
                continue  # try the next copy; the robot still has the original
            self._record(source, 'reused', path=source.local_path, origin=origin or found_in, size=source.size,
                         mtime=source.mtime, sha256=digest.hexdigest())
            return

    def _read_tail(self, source, count):
        return self._session.attempt(lambda remote: remote.read_tail(source.path, source.size, count))

    def _collect_archive(self, sources):
        """Nothing was saved before: download all in one archive that the project keeps as a backup."""
        sources = sources[:self._limits.files]
        if sum(source.size for source in sources) > self._limits.total_bytes:
            self._warn('The logs and recordings exceed the download size limit; downloading files one by one up to '
                       'the limit.')
            return
        try:
            destination = unique_destination(self._workspace.prepare(self._workspace.path('backups')),
                                             backup_filename(self._workspace.project))
            self._left_on_robot, _changed = self._session.attempt(
                lambda remote: archive_to_file(remote, self._job, [source.path for source in sources], destination,
                                               atomic_file=self._adapters.atomic_file))
            self.archive = destination
            members = self._library.use_archive(destination)
        except Exception as error:
            self._warn(f'Single-archive download failed ({self._text(error)}); downloading files one by one.')
            self._job.check()
            return
        for source in sources:
            member = members.get(source.path)
            if member is not None:  # the robot's current copy, even when a log grew since it was listed
                self._reuse(replace(source, size=member.size, mtime=int(member.mtime)),
                            origin=f'downloaded as {destination.name}')

    # Downloads --------------------------------------------------------------------------------
    def _download(self, source):
        record = self._record(source, 'pending')
        try:
            record.update(self._session.attempt(lambda remote: self._fetch(remote, source)), status='downloaded')
        except Exception as error:
            if self._job.stopping:
                record.update(status='cancelled', error='Collection cancelled before this source completed.')
                raise
            record.update(status=_failure(error), error=self._text(error))
            self._warn(f'{source.kind.title()} {source.name}: {self._text(error)}')
        self._write_manifest('collecting')

    def _fetch(self, remote, source):
        before = remote.stat(source.path)
        size, ceiling = int(before.st_size), FILE_LIMITS[source.kind]
        remaining = self._limits.total_bytes - sum(record['size'] for record in self._saved('downloaded'))
        if not stat.S_ISREG(before.st_mode or 0):
            raise ValueError('Source is not a regular file.')
        if size > ceiling:
            raise ValueError(f'Source exceeds the {ceiling // MIB} MiB file limit.')
        if size > remaining:
            raise ValueError('Total diagnostic download size limit reached; coverage is incomplete.')
        if shutil.disk_usage(self.folder).free < size + MIB:
            raise OSError(errno.ENOSPC, 'Not enough free space for this source.')
        is_log = source.kind == 'log'
        with self._atomic(source) as stream:
            # The robot keeps writing to its log, so rows appended meanwhile are included.
            copied = remote.download(source.path, stream, size, compress=is_log, grow_to=min(ceiling, remaining)
                                     if is_log else None,
                                     progress=download_progress(remote, self._job, source.name, size))
            if copied == 0:
                raise ValueError('Source is empty and contains no diagnostic evidence.')
            stream.flush()
            if not is_log:
                after = remote.stat(source.path)
                if (after.st_size, after.st_mtime) != (before.st_size, before.st_mtime):
                    raise ValueError('Flight report changed during download; retrieve it again.')
                if source.local_name.endswith('.zip'):
                    self._adapters.validate_recording(stream.name, self._job.check)
                else:
                    self._adapters.load_recording(stream.name)
            digest = file_digest(stream.name, self._job.check)
        return dict(path=source.local_path, size=copied, mtime=int(before.st_mtime or 0), sha256=digest)

    def _atomic(self, source):
        target = self.folder / source.local_path
        target.parent.mkdir(exist_ok=True)
        return self._adapters.atomic_file(target, check=self._job.check)

    # Bookkeeping --------------------------------------------------------------------------------
    def _saved(self, *states):
        return [record for record in self.records if record['status'] in (states or ('downloaded', 'reused'))]

    def _record(self, source, status, *, path=None, **details):
        self.records.append(dict(kind=source.kind, remote_path=source.path, path=path, status=status, **details))
        self._write_manifest('collecting')
        return self.records[-1]

    def _text(self, error):
        return self._job.redact(error) or type(error).__name__

    def _warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)
        self._job.status(text)

    def _summary(self):
        origins = Counter(record['origin'] for record in self._saved('reused'))
        parts = [f'{count} {origin if self.archive else "from " + origin}' for origin, count in origins.items()]
        downloaded = len(self._saved('downloaded'))
        if downloaded:
            parts.append(f'{downloaded} downloaded')
        return 'Diagnostic sources saved: ' + ', '.join(parts) + '.' + (f' But {self._left_on_robot}'
                                                                        if self._left_on_robot else '')

    def _write_manifest(self, status):
        """Written after every file and without a cancellation check, so the dataset always describes itself."""
        identity = dict(serial='', robot_id=None, fingerprint=None)
        if self._session.fingerprint:
            identity = dict(serial=self._session.serial, fingerprint=self._session.fingerprint,
                            robot_id=robot_folder_name(self._session.fingerprint, self._session.serial))
        data = dict(schema_version=2, status=status, collected_at=datetime.now(timezone.utc).isoformat(), **identity,
                    warnings=self.warnings, files=self.records, archive=str(self.archive) if self.archive else None,
                    limits=dict(files=self._limits.files, total_bytes=self._limits.total_bytes,
                                listing_entries=self._limits.listing_entries))
        try:
            with self._adapters.atomic_file(self.folder / DATASET_MANIFEST, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, indent=2)
        except OSError as error:
            raise OSError(f'Could not save diagnostic coverage manifest: {error}') from error


def _failure(error):
    return 'missing' if isinstance(error, FileNotFoundError) else 'failed'


def _is_intact(path):
    """Logs and CSVs were compared by size and time; a ZIP can also prove that its content is whole."""
    if not path.endswith('.zip'):
        return True
    try:
        with zipfile.ZipFile(path) as archive:
            return TELEMETRY_MEMBER in archive.namelist() and archive.testzip() is None
    except (zipfile.BadZipFile, zlib.error, RuntimeError):
        return False
