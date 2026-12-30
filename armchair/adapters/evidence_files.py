"""Finds and loads the logs and recordings below a folder, within fixed limits. Nothing is unpacked or executed.

Everything that is left out, and why, is listed: a review may not look more complete than it is.
"""
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import zipfile

from armchair.adapters.files import read_bounded
from armchair.adapters.log_files import read_events
from armchair.adapters.recordings import load_recording
from armchair.domain.log_events import MAX_LOG_BYTES, LogData
from armchair.domain.matching import identity
from armchair.domain.recording import MAX_TELEMETRY_BYTES, TELEMETRY_MEMBER

MIB = 1024 * 1024
MAX_FILES = 500
MAX_FLIGHTS = 40
MAX_TOTAL_BYTES = 512 * MIB
MAX_SCAN_ENTRIES = 20_000
# A loaded recording occupies about half its uncompressed CSV size (measured on UR10e recordings), so counting
# the full size leaves a twofold margin.
MAX_ANALYSIS_BYTES = 768 * MIB
MAX_MANIFEST_BYTES = MIB
LOG_NAMES = ('log_history.txt', 'log_history.bak', 'log_history.txt.bak')
SKIPPED_FOLDERS = ('.git', '.venv', 'node_modules')


@dataclass
class Evidence:
    source: str
    logs: list = field(default_factory=list)     # LogData, one per folder
    flights: list = field(default_factory=list)  # FlightReport
    hashes: dict = field(default_factory=dict)   # path -> SHA-256 of the content that was analysed
    coverage: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def load_evidence(folder, check=lambda: None, status=lambda text: None):
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError('Choose a directory containing robot logs and flight reports.')
    evidence = Evidence(str(root))
    manifest = _read_manifest(root, evidence.warnings)
    logs = _load_files(root, _candidates(root, check, evidence.warnings), manifest, evidence, check, status)
    _load_logs(logs, manifest, evidence, check)
    evidence.coverage += [
        f'Input bounds: {MAX_FLIGHTS} recordings, {MAX_FILES} candidate files, {MAX_TOTAL_BYTES // MIB} MiB total '
        f'source bytes. {len(logs)} log files read.',
        f'Telemetry memory budget: {MAX_ANALYSIS_BYTES // MIB} MiB, counting each recording at its full uncompressed '
        f'size (about twice what it occupies once loaded). Files beyond a bound are explicitly listed as omitted.']
    if not logs:
        evidence.warnings.append('No log_history.txt or rotated backup was found; flight-only evidence cannot '
                                 'reconstruct the controller fault sequence.')
    return evidence


def _read_manifest(root, warnings):
    """The robot identity and gaps that a collection recorded, or {} for any other folder."""
    path = root / 'diagnostic_manifest.json'
    if not path.is_file():
        return {}
    try:
        manifest = json.loads(read_bounded(path, MAX_MANIFEST_BYTES, 'manifest exceeds 1 MiB'))
        if not isinstance(manifest, dict):
            raise ValueError('manifest must be an object')
    except (OSError, ValueError) as error:
        warnings.append(f'Collection manifest could not be read ({error}).')
        return {}
    warnings += [text for text in manifest.get('warnings', []) if isinstance(text, str)]
    if manifest.get('status') != 'complete':
        warnings.append('Robot collection was incomplete; this report covers only the saved files.')
    return manifest


def _candidates(root, check, warnings):
    paths, scanned = [], 0
    for directory, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in SKIPPED_FOLDERS
                            and not Path(directory, name).is_symlink())
        scanned += 1
        for name in sorted(names):
            check()
            scanned += 1
            if scanned > MAX_SCAN_ENTRIES:
                warnings.append(f'Discovery stopped after {MAX_SCAN_ENTRIES} directory entries; coverage is partial.')
                return paths
            path = Path(directory, name)
            if path.is_symlink() or not (_is_log(path) or path.suffix.lower() in ('.zip', '.csv')):
                continue
            if len(paths) == MAX_FILES:
                warnings.append(f'Discovery capped at {MAX_FILES} candidate files; coverage is partial.')
                return paths
            paths.append(path)
    return paths


def file_digest(path, check):
    """SHA-256 of a file of any size."""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(MIB):
            check()
            digest.update(block)
    return digest.hexdigest()


def _is_log(path):
    return path.name.lower() in LOG_NAMES


def _load_files(root, paths, manifest, evidence, check, status):
    """Load the recordings into ``evidence`` and return the log files; each distinct content counts once."""
    logs, total, analysed = [], 0, 0
    for path in paths:
        check()
        status(f'Reading {path.name}')
        try:
            size = path.stat().st_size
            if size > (MAX_LOG_BYTES if _is_log(path) else MAX_TELEMETRY_BYTES):
                raise _Omitted('exceeds the per-file size bound; omitted.')
            if total + size > MAX_TOTAL_BYTES:
                raise _Omitted(f'exceeds the remaining {MAX_TOTAL_BYTES // MIB} MiB input budget; omitted.')
            total += size
            digest = file_digest(path, check)
            if digest in evidence.hashes.values():
                evidence.coverage.append(f'Duplicate file content omitted: {path.relative_to(root)}.')
                continue
            evidence.hashes[str(path.resolve())] = digest
            if _is_log(path):
                logs.append(path)
                continue
            telemetry = _telemetry_size(path)
            if telemetry is None:
                evidence.coverage.append(f'No recorded motion inside, so not analysed: {path.relative_to(root)}.')
                continue
            if analysed + telemetry > MAX_ANALYSIS_BYTES:
                raise _Omitted('bounded telemetry memory budget exceeded; omitted.')
            if len(evidence.flights) >= MAX_FLIGHTS:
                raise _Omitted(f'{MAX_FLIGHTS}-recording analysis limit reached; omitted.')
            evidence.flights.append(_identified(load_recording(path), manifest))
            analysed += telemetry
        except _Omitted as reason:
            evidence.warnings.append(f'{path.name}: {reason}')
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError) as error:
            evidence.warnings.append(f'{path.name}: could not analyze ({error}).')
    return logs


class _Omitted(Exception):
    """A file left out because of a limit."""


def _telemetry_size(path):
    """Uncompressed bytes of the recorded motion, or None for a ZIP that holds none."""
    if path.suffix.lower() == '.csv':
        return path.stat().st_size
    with zipfile.ZipFile(path) as archive:
        return archive.getinfo(TELEMETRY_MEMBER).file_size if TELEMETRY_MEMBER in archive.namelist() else None


def _identified(flight, manifest):
    """A recording that names no robot takes the identity of its collection. The cached original stays as it is."""
    if identity(flight.metadata) or not identity(manifest):
        return flight
    return replace(flight, metadata={**flight.metadata, 'robot_id': identity(manifest)})


def _load_logs(paths, manifest, evidence, check):
    """Each folder's rotated and current log are one history; unrelated folders share no sessions."""
    by_folder = {}
    for path in paths:
        by_folder.setdefault(path.parent, []).append(path)
    for folder, pair in by_folder.items():
        metadata = {}
        try:
            events, skipped = read_events(sorted(pair, key=lambda path: (path.suffix.lower() != '.bak', path.name)),
                                          metadata, check, include_unmapped=True)
        except (OSError, ValueError) as error:
            evidence.warnings.append(f'{folder.name}: could not parse logs ({error}).')
            continue
        metadata.update({key: manifest[key] for key in ('serial', 'robot_id') if manifest.get(key)})
        for event in events:
            event['session'] = f'{folder}:{event["session"]}'
        evidence.logs.append(LogData(str(folder), events, skipped, metadata, {}))
