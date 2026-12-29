"""Reads recording ZIPs and telemetry CSVs. Archives are read in place; nothing is extracted or executed."""
from functools import lru_cache
import io
import json
from pathlib import Path
import re
import zipfile
import zlib

from armchair.domain.installation import decode_installation
from armchair.domain.recording import (MAX_TELEMETRY_BYTES, TELEMETRY_MEMBER, build_report, read_csv,
                                       recorded_installation)

MAX_CONTEXT_BYTES = 4 * 1024 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 10_000


def discover_recordings(folder, check=lambda: None):
    """Telemetry ZIPs and CSVs directly in ``folder``; configuration archives and statistics are not recordings."""
    found = []
    for path in sorted(Path(folder).glob('*')):
        check()
        if path.is_file() and not path.name.startswith('.') and (
                path.suffix.lower() == '.csv' or path.suffix.lower() == '.zip' and _has_telemetry(path)):
            found.append(path)
    return found


def _has_telemetry(path):
    try:
        with zipfile.ZipFile(path) as archive:
            return TELEMETRY_MEMBER in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def load_recording(path):
    """A FlightReport. The four most recent, unchanged files are cached."""
    path = Path(path).resolve()
    stat = path.stat()
    if stat.st_size > MAX_TELEMETRY_BYTES:
        raise ValueError('Flight file exceeds the 256 MiB size limit.')
    return _load(path, stat.st_mtime_ns, stat.st_size)


def validate_recording(path, check):
    """Read every member for its checksum within a bounded budget, then parse. Used before a download is published."""
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if TELEMETRY_MEMBER not in archive.namelist():
            raise ValueError('Archive contains no recorded flight telemetry.')
        if len(members) > MAX_MEMBERS or sum(member.file_size for member in members) > MAX_ARCHIVE_BYTES:
            raise ValueError('Flight archive exceeds the safe validation limit.')
        for member in members:
            with archive.open(member) as stream:
                while stream.read(1024 * 1024):
                    check()
    load_recording(path)
    check()


@lru_cache(maxsize=4)
def _load(path, _modified, _size):
    suffix = path.suffix.lower()
    if suffix == '.csv':
        with path.open(encoding='utf-8-sig', errors='replace', newline='') as stream:
            return build_report(path, read_csv(stream))
    if suffix != '.zip':
        raise ValueError('Choose a recording ZIP or telemetry CSV. URA files contain program statistics, not flight motion.')
    try:
        with zipfile.ZipFile(path) as archive:
            return _load_archive(path, archive)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as error:
        raise ValueError(f'Cannot read flight ZIP: {error}') from error


def _load_archive(path, archive):
    try:
        info = archive.getinfo(TELEMETRY_MEMBER)
    except KeyError:
        raise ValueError('This archive has no files/realtimedata.csv flight recording.') from None
    if info.file_size > MAX_TELEMETRY_BYTES:
        raise ValueError('Uncompressed telemetry exceeds 256 MiB.')
    with archive.open(info) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', errors='replace', newline='') as stream:
        telemetry = read_csv(stream)
    warnings = telemetry[2]
    summary = _context(archive, 'summary.log')
    metadata = {}
    text = _context(archive, 'metadata.json')
    if text:
        try:
            metadata = json.loads(text)
            if not isinstance(metadata, dict):
                raise ValueError
        except ValueError:
            warnings.append('Archive metadata.json is malformed; telemetry remains available.')
            metadata = {}
    return build_report(path, telemetry, summary=summary,
                        script=_context(archive, 'files/polyscope.in.memory.program.script'),
                        config=_context(archive, 'files/urcontrol/urcontrol.conf'), archive_metadata=metadata,
                        installation=_installation(archive, summary, metadata, warnings))


def _context(archive, name):
    try:
        info = archive.getinfo(name)
    except KeyError:
        return ''
    if info.file_size > MAX_CONTEXT_BYTES:
        raise ValueError(f'Flight context member exceeds 4 MiB: {name}')
    return archive.read(info).decode('utf-8', errors='replace')


def _installation(archive, summary, metadata, warnings):
    """The installation saved with the recording. Having none is not an error."""
    names = [name for name in archive.namelist() if name.startswith('files/') and name.endswith('.installation')]
    current = re.search(r'^Current Installation Name:\s*(.+?)\s*$', summary, re.MULTILINE)
    preferred = f'files/{current.group(1)}.installation' if current else None
    name = preferred if preferred in names else names[0] if len(names) == 1 else None
    if name is None:
        return recorded_installation(metadata)
    try:
        info = archive.getinfo(name)
        if info.file_size > MAX_CONTEXT_BYTES:
            raise ValueError('installation exceeds 4 MiB')
        return decode_installation(archive.read(info))
    except Exception as error:  # a malformed installation must not hide the telemetry
        warnings.append(f'Recorded installation could not be read ({error}); mounting shown as upright.')
        return None
