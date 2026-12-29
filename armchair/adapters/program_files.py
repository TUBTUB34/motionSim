"""Finds and reads program sources in folders, ZIP and TAR backups. Archives are read in place, never extracted."""
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

from armchair.adapters.files import read_bounded
from armchair.domain.program_sources import (MAX_SOURCE_BYTES, SOURCE_SUFFIXES, LoadedProgram, ProgramPair,
                                             ProgramSource, decode_saved_installation, decode_urp, digest,
                                             match_installation, pair_sources)

MAX_SOURCES = 4000
MAX_ARCHIVE_ENTRIES = 100_000
TOO_LARGE = 'Program source exceeds 16 MiB.'
ARCHIVES = ('.zip', '.tar', '.tar.gz', '.tgz')


def discover_programs(path, *, script=None, check=lambda: None):
    """The ProgramPairs in a folder, a ZIP or TAR archive, or beside one .urp or .script file.

    ``script`` pairs a URP with a script of another name; the review then says that the names differ.
    """
    path = Path(path).resolve()
    if script is not None:
        return [ProgramPair(path.stem, ProgramSource(path), ProgramSource(Path(script).resolve()),
                            tuple(_installations(path.parent)))]
    if path.is_dir():
        found = _in_folder(path)
    elif path.name.lower().endswith(ARCHIVES):
        found = _in_zip(path) if path.suffix.lower() == '.zip' else _in_tar(path)
    elif path.suffix.lower() in ('.urp', '.script'):
        found = _beside(path)
    else:
        raise ValueError('Choose a programs folder, ZIP / TAR backup, .urp or .script file.')
    sources = []
    for source in found:
        check()
        if source is None:
            continue
        sources.append(source)
        if len(sources) > MAX_SOURCES:
            raise ValueError('Too many program files; choose a smaller folder or archive.')
    return pair_sources(sources)


# Each generator yields a ProgramSource, or None for a file that is not one, so the caller can check for cancellation.
def _in_folder(folder):
    for path in folder.rglob('*'):
        yield ProgramSource(path) if _is_source(path) and folder in path.resolve().parents else None


def _beside(path):
    yield ProgramSource(path)
    partner = path.with_suffix('.script' if path.suffix.lower() == '.urp' else '.urp')
    if _is_source(partner):
        yield ProgramSource(partner)
    yield from _installations(path.parent)


def _installations(folder):
    return (ProgramSource(path) for path in folder.glob('*.installation') if _is_source(path))


def _is_source(path):
    return path.suffix.lower() in SOURCE_SUFFIXES and path.is_file() and not path.is_symlink()


def _in_zip(path):
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            link = stat.S_ISLNK(info.external_attr >> 16)
            yield _member(path, info.filename) if not (info.is_dir() or link or info.filename.startswith('/')) else None


def _in_tar(path):
    with tarfile.open(path, 'r:*') as archive:
        for index, info in enumerate(archive):
            if index >= MAX_ARCHIVE_ENTRIES:
                raise ValueError('Too many archive entries; choose a smaller archive.')
            yield _member(path, info.name) if info.isfile() else None


def _member(path, name):
    member = PurePosixPath(name)
    safe = '..' not in member.parts and '\\' not in name
    return ProgramSource(path, name) if safe and member.suffix.lower() in SOURCE_SUFFIXES else None


# Reading ---------------------------------------------------------------------------------
def load_program(pair):
    """Read, hash and decode the files of a pair. A bad installation is noted; a bad URP or script is an error."""
    metadata, script, hashes = {}, '', {}
    if pair.urp:
        data = _read(pair.urp)
        hashes[pair.urp.identity] = digest(data)
        metadata = decode_urp(data)
    if pair.script:
        data = _read(pair.script)
        hashes[pair.script.identity] = digest(data)
        script = data.decode('utf-8-sig')
    if not (pair.installations or metadata.get('installation') or metadata.get('installationRelativePath')):
        return LoadedProgram(pair, metadata, script, hashes)
    try:
        source, note = match_installation(pair, metadata)
        if source is None:
            return LoadedProgram(pair, metadata, script, hashes, installation_note=note)
        data = _read(source)
        installation, version = decode_saved_installation(data)
    except Exception as error:  # whatever is wrong with it, the script can still be reviewed (PRG-04)
        return LoadedProgram(pair, metadata, script, hashes,
                             installation_note=f'Installation could not be read: {error}')
    hashes[source.identity] = digest(data)
    return LoadedProgram(pair, metadata, script, hashes, installation, source.identity, note, version)


def _read(source):
    if not source.member:
        return read_bounded(source.path, MAX_SOURCE_BYTES, TOO_LARGE)
    if source.path.suffix.lower() == '.zip':
        with zipfile.ZipFile(source.path) as archive:
            info = archive.getinfo(source.member)
            return _bounded(info.file_size, archive.open(info))
    with tarfile.open(source.path, 'r:*') as archive:
        info = archive.getmember(source.member)
        if not info.isfile():  # a later entry can reuse the name for a link
            raise ValueError('Program source must be a regular archive file.')
        return _bounded(info.size, archive.extractfile(info))


def _bounded(size, stream):
    """The declared size can lie, so the bytes are counted as well."""
    with stream:
        data = stream.read(MAX_SOURCE_BYTES + 1) if size <= MAX_SOURCE_BYTES else b''
    if size > MAX_SOURCE_BYTES or len(data) > MAX_SOURCE_BYTES:
        raise ValueError(TOO_LARGE)
    return data
