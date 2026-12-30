"""The robot files a project holds: one TAR per robot and backup day, which every download reads and extends.

An archive is an ordinary TAR with absolute robot paths. Which robot it came from is written in the TAR's own comment,
so it can be copied and opened anywhere. While a download runs, files that arrived are kept in a part file beside it.
A file inside an archive is addressed as a path below it: ``Cell-192.0.2.5-2026-04-01.tar/root/log_history.txt``.
"""
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import threading
from typing import NamedTuple
from uuid import uuid4

from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, MIB
from armchair.application.signals import Signal

KINDS = {tarfile.DIRTYPE: 'folder', tarfile.SYMTYPE: 'link'}
TYPES = {kind: code for code, kind in KINDS.items()}
MANIFEST = 'manifest.json'
MAX_MANIFEST_BYTES = 16 * MIB
# Equal path, size and time prove the same log or recording, but not the same program on an unnamed robot.
NAMED_ONLY = ('/program', '/apps', '/data/apps')
# A backup shows these as they are on the robot. Logs and recordings that the robot deleted meanwhile are kept.
CURRENT = {'programs': ('/programs',), 'apps': ('/apps', '/data/apps')}


class RobotFile(NamedTuple):
    """A file, folder or link on a robot, or its copy: then ``offset`` is where its bytes start in the local file."""
    path: str
    size: int = 0
    mtime: int = 0
    mode: int = 0o644
    kind: str = 'file'
    target: str = ''
    offset: int | None = None

    def matches(self, other):
        """The same version. A file without a time could be any version."""
        return self.mtime > 0 and (self.size, self.mtime) == (other.size, other.mtime)


class SavedArchive(NamedTuple):
    path: Path
    info: dict     # empty for a backup made by an earlier version
    members: dict  # robot path -> RobotFile

    robot = property(lambda self: self.info.get('robot'))
    label = property(lambda self: self.info.get('ip') or self.path.stem)

    def inside(self, member):
        return self.path / member.lstrip('/')

    def logs(self):
        """Paths of the saved log and its rotated history, oldest first."""
        current = PurePosixPath(self.info.get('log_path', LOG_PATH))
        return [self.inside(str(path)) for path in (current.with_suffix('.bak'), current)
                if str(path) in self.members]

    def recordings(self):
        folder = self.info.get('flight_folder', FLIGHT_FOLDER)
        return [member for path, member in self.members.items()
                if member.kind == 'file' and str(PurePosixPath(path).parent) == folder and is_recording_name(path)]


def is_recording_name(name, suffixes='.zip'):
    """Configuration archives hold no measured motion."""
    name = PurePosixPath(name).name.lower()
    return name.endswith(suffixes) and not name.startswith('robot_configuration')


def robot_folder_name(fingerprint, serial):
    """One name per SSH identity and controller, so equal file names from two robots never meet."""
    return 'robot-' + hashlib.sha256(f'{fingerprint}|{serial}'.encode()).hexdigest()[:24]


def backup_filename(project, ip, date=None):
    """A portable name with the UTC date."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]+', '-', project.strip()).strip(' .-') or 'Robot'
    # Leave room for the address, date and collision suffix under common filename limits.
    while len(name.encode('utf-8')) > 100:
        name = name[:-1]
    return f'{name}-{ip.replace(":", "-")}-{date or today()}.tar'


def today():
    return datetime.now(timezone.utc).date().isoformat()


# Reading -------------------------------------------------------------------------------
def read_archive(path):
    """What a TAR holds. Unchanged files are read once."""
    path = Path(path)
    stat = path.stat()
    return _read(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=64)
def _read(path, _modified, _size):
    with tarfile.open(path, 'r:') as archive:
        members = {file.path: file for file in map(_robot_file, archive) if file is not None}
        try:
            info = json.loads(archive.pax_headers.get('comment', ''))
        except ValueError:
            info = None
    return SavedArchive(path, info if isinstance(info, dict) else {}, members)


def _robot_file(info):
    kind = 'file' if info.isreg() else KINDS.get(info.type)
    return kind and RobotFile('/' + info.name.strip('/'), info.size, int(info.mtime), info.mode, kind, info.linkname,
                              info.offset_data)


def split_saved(path):
    """(local file, robot path inside it), or (path, None) for an ordinary file."""
    path = Path(path)
    for folder in path.parents:
        if folder.suffix.lower() == '.tar' and folder.is_file():
            return folder, '/' + path.relative_to(folder).as_posix()
    return path, None


@contextmanager
def open_saved(path):
    """A saved file for reading as bytes, whether it is an ordinary file or inside an archive."""
    local, member = split_saved(path)
    if member is None:
        with local.open('rb') as stream:
            yield stream
        return
    found = read_archive(local).members.get(member)
    if found is None or found.kind != 'file':
        raise FileNotFoundError(f'{local.name} does not hold {member}.')
    with tarfile.open(local, 'r:') as archive:
        info = tarfile.TarInfo(found.path)
        info.size, info.offset_data = found.size, found.offset
        with archive.extractfile(info) as stream:
            yield stream


def saved_state(path):
    """(time, size) of the bytes at ``path``; they change whenever the content does."""
    local, member = split_saved(path)
    stat = local.stat()
    if member is None:
        return stat.st_mtime_ns, stat.st_size
    found = read_archive(local).members.get(member)
    if found is None:
        raise FileNotFoundError(f'{local.name} does not hold {member}.')
    return found.mtime, found.size


def read_manifest(folder):
    """The recordings an earlier version downloaded into a robot's folder. A damaged manifest registers nothing."""
    try:
        with (Path(folder) / MANIFEST).open(encoding='utf-8') as stream:
            data = json.loads(stream.read(MAX_MANIFEST_BYTES))
    except (OSError, ValueError):
        data = None
    return data if isinstance(data, dict) and isinstance(data.get('files'), dict) else {'files': {}}


def registered_path(folder, record):
    """The existing file of a manifest record, or None. A record can never point outside its folder."""
    name = record.get('local', '') if isinstance(record, dict) else ''
    if not isinstance(name, str) or not name or Path(name).name != name or name.startswith('.'):
        return None
    path = Path(folder) / name
    return path if path.is_file() and not path.is_symlink() else None


# Writing -------------------------------------------------------------------------------
class PartFile:
    """Files that arrived whole, in a TAR that is still growing. Opening one that was cut off drops only its last file."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.held = _recover(self.path) if self.path.exists() else {}
        self._archive = tarfile.open(self.path, 'a:' if self.held else 'w:', format=tarfile.PAX_FORMAT)

    def add(self, file, stream):
        """Append ``file.size`` bytes of ``stream``. Safe from several threads."""
        with self._lock:
            start = self._archive.offset
            try:
                self._archive.addfile(_tar_info(file), stream)
                self._archive.fileobj.flush()
            except BaseException:
                self._archive.fileobj.seek(start)
                self._archive.fileobj.truncate()
                self._archive.offset = start
                raise
            self.held[file.path] = file

    def close(self):
        self._archive.close()


def _recover(path):
    held, end, size = {}, 0, path.stat().st_size
    try:
        with tarfile.open(path, 'r:') as archive:
            for info in archive:
                following = info.offset_data + -(-info.size // tarfile.BLOCKSIZE) * tarfile.BLOCKSIZE
                if following > size:
                    break
                held['/' + info.name.strip('/')], end = _robot_file(info), following
    except (tarfile.TarError, EOFError):
        pass
    if held:
        with path.open('r+b') as stream:
            stream.truncate(end)
            stream.seek(end)
            stream.write(bytes(2 * tarfile.BLOCKSIZE))  # the end mark, without which nothing can be appended
    return held


def _below(path, folders):
    return any(path == folder or path.startswith(folder + '/') for folder in folders)


def _tar_info(file):
    info = tarfile.TarInfo(file.path)
    info.size, info.mtime, info.mode = file.size if file.kind == 'file' else 0, file.mtime, file.mode & 0o7777
    info.type, info.linkname = TYPES.get(file.kind, tarfile.REGTYPE), file.target
    return info


class Archives:
    """The archives of the active project. ``changed`` is emitted on the UI thread by the page whose job saved one."""

    def __init__(self, workspace, atomic_file):
        self._workspace, self._atomic_file = workspace, atomic_file
        self._lock = threading.Lock()  # two downloads from one robot must not lose each other's files
        self._parts = set()            # in use by a running job
        self.changed = Signal()

    @property
    def folder(self):
        return self._workspace.path('backups')

    def all(self, check=lambda: None):
        """Readable archives, newest first."""
        try:
            paths = [path for path in self.folder.glob('*.tar') if path.is_file() and not path.is_symlink()
                     and not path.name.startswith('.')]
            paths.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        except OSError:
            return []
        found = []
        for path in paths:
            check()
            try:
                found.append(read_archive(path))
            except (OSError, tarfile.TarError, EOFError):
                continue  # not a readable backup
        return found

    def copies(self, robot, check=lambda: None):
        """A function that finds the saved copy of a RobotFile as (local file, RobotFile), or None."""
        archives = self.all(check)
        library = self._workspace.path('flights') / robot
        records = read_manifest(library)['files']

        def find(file):
            unnamed = not file.path.startswith(NAMED_ONLY)
            for archive in archives:
                if archive.robot == robot or archive.robot is None and unnamed:
                    copy = archive.members.get(file.path)
                    if copy is not None and copy.kind == 'file' and copy.matches(file):
                        return archive.path, copy
            record = records.get(file.path)
            local = registered_path(library, record)
            if (local is not None and (record.get('size'), record.get('mtime')) == (file.size, file.mtime)
                    and local.stat().st_size == file.size):
                return local, file._replace(offset=0)
            return None
        return find

    @contextmanager
    def part(self, robot):
        """The part file for a download from ``robot``: one that an interrupted download left, or a new one.

        It is deleted once ``store`` has packed it.
        """
        folder = self._workspace.prepare(self.folder)
        with self._lock:
            left = (path for path in sorted(folder.glob(f'{robot}-*.part')) if path not in self._parts)
            path = next(left, folder / f'{robot}-{uuid4().hex[:8]}.part')
            self._parts.add(path)
        part = None
        try:
            part = PartFile(path)
            yield part
        finally:
            if part is not None:
                part.close()
                if not part.held:
                    path.unlink(missing_ok=True)
            self._parts.discard(path)

    def store(self, robot, ip, files, part, *, contents, unreadable=(), **details):
        """Pack ``files`` (the robot's listing) from the part file and saved copies. Returns the archive's path.

        Files that are in neither are left out. Logs and recordings join the robot's newest archive. A backup of
        programs or apps completes that archive, but starts a new one when it already holds those from an earlier day.
        ``unreadable`` are paths whose contents are unknown now. Files of an interrupted download that this one did not
        ask for stay in the part file.
        """
        part.close()
        with self._lock:
            find = self.copies(robot)
            base, destination = self._target(robot, ip, contents)
            listed = {file.path for file in files}
            roots = [root for name in contents for root in CURRENT.get(name, ())]
            chosen = {path: (base.path, member) for path, member in base.members.items()
                      if path in listed or not _below(path, roots) or _below(path, unreadable)} if base else {}
            arrived = read_archive(part.path).members if part.held else {}
            for file in files:
                if file.kind != 'file':
                    chosen[file.path] = None, file
                elif file.path in arrived:
                    chosen[file.path] = part.path, arrived[file.path]
                elif copy := find(file):
                    chosen[file.path] = copy
            earlier = base.info if base else {}
            info = {**earlier, 'robot': robot, 'ip': ip, **details,
                    'contents': sorted({*earlier.get('contents', ()), *contents})}
            if not base or destination != base.path or info != base.info or {
                    path: file for path, (_local, file) in chosen.items()} != base.members:
                self._write(destination, info, chosen)
            if base and base.path != destination:
                try:
                    base.path.unlink()  # everything in it is in the new file
                except OSError:
                    pass
            if all(path in listed or _below(path, roots) for path in arrived):
                part.path.unlink(missing_ok=True)
                part.held.clear()
        return destination

    def _target(self, robot, ip, contents):
        """(archive to extend or None, path to write)."""
        folder = self._workspace.prepare(self.folder)
        base = next((archive for archive in self.all() if archive.robot == robot), None)
        if base is not None and not {'programs', 'apps'} & set(contents):
            return base, base.path
        name = backup_filename(self._workspace.project, ip)
        if base is not None:
            if base.path.stem.startswith(Path(name).stem):
                return base, base.path
            if {'programs', 'apps'} & set(base.info.get('contents', ())):
                base = None  # an earlier backup stays as it was
        destination = folder / name
        while destination.exists():  # another robot at this address today
            destination = folder / f'{Path(name).stem}-{uuid4().hex[:8]}.tar'
        return base, destination

    def _write(self, destination, info, chosen):
        with self._atomic_file(destination) as stream, ExitStack() as opened:
            sources = {}
            with tarfile.open(fileobj=stream, mode='w:', format=tarfile.PAX_FORMAT, copybufsize=MIB,
                              pax_headers={'comment': json.dumps(info)}) as archive:
                for path, (local, file) in sorted(chosen.items()):
                    source = None
                    if file.kind == 'file':
                        if local not in sources:
                            sources[local] = opened.enter_context(local.open('rb'))
                        source = sources[local]
                        source.seek(file.offset)
                    archive.addfile(_tar_info(file), source)
