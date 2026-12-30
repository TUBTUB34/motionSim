"""Test doubles: an in-memory robot, a job without a thread, and services in a temporary folder."""
from contextlib import contextmanager
import errno
import gc
import os
from pathlib import Path
import posixpath
import stat
from tempfile import TemporaryDirectory
import time
import unittest
from types import SimpleNamespace

from armchair.application.jobs import Cancelled
from armchair.application.robot_link import make_settings

PASSWORD = 'robot-secret'


class DirectJob:
    """Runs a use case on the test's own thread and records what it reported. ``cancel_when(text)`` stops it."""
    name = 'Test job'

    def __init__(self, answers=None, cancel_when=None):
        self.statuses, self.fractions, self.events, self.questions = [], [], [], []
        self.answers = answers or {}
        self.cancel_when = cancel_when
        self.stopping = False
        self.closers = []

    def check(self):
        if self.stopping:
            raise Cancelled('cancelled')

    def wait(self, _seconds):
        self.check()

    def status(self, text):
        self.statuses.append(str(text))
        if self.cancel_when and self.cancel_when(str(text)):
            self.cancel()

    def progress(self, fraction):
        self.fractions.append(fraction)

    def emit(self, kind, value=None):
        self.events.append((kind, value))

    def ask(self, kind, details, default=None):
        self.questions.append((kind, details))
        return self.answers.get(kind, default)

    def on_cancel(self, close):
        self.closers.append(close)

    def redact(self, value):
        return str(value).replace(PASSWORD, '[redacted]')

    def cancel(self):
        self.stopping = True
        for close in self.closers:
            close()


class FakeRemote:
    """A robot file system in a dict: path -> bytes. Implements application.ports.Remote.

    ``errors`` maps a path to an exception raised when it is read or listed. ``before_download(path)`` runs just
    before bytes are copied, so a test can change the robot or cancel mid-transfer.
    """
    engine = 'fake'

    def __init__(self, files=None, *, serial='SERIAL-1', fingerprint='SHA256:robot'):
        self.files = {path: bytes(data) for path, data in (files or {}).items()}
        self.mtimes = dict.fromkeys(self.files, 1_760_000_000)
        self.errors = {}
        self.fingerprint = fingerprint
        self.before_download = lambda path: None
        self.downloads, self.calls = [], []
        self.links = {}  # path -> target
        self.connections = 0
        self.open = False
        self.job = None
        if serial:
            self.write('/root/ur-serial', serial.encode())

    def write(self, path, data, mtime=1_760_000_000):
        self.files[path], self.mtimes[path] = bytes(data), mtime

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def attach(self, job):
        self.job = job
        job.on_cancel(self.close)

    def close(self):
        self.open = False

    def _attributes(self, path, link=False):
        self.job.check()
        if not self.open:
            raise ConnectionError('Robot connection lost.')
        if path in self.errors:
            raise self.errors[path]
        name = posixpath.basename(path)
        if link and path in self.links:
            return SimpleNamespace(filename=name, st_mode=stat.S_IFLNK | 0o777, st_size=0, st_mtime=0)
        path = self.links.get(path, path)
        if path in self.files:
            return SimpleNamespace(filename=name, st_mode=stat.S_IFREG | 0o644, st_size=len(self.files[path]),
                                   st_mtime=self.mtimes[path])
        if any(other.startswith(path.rstrip('/') + '/') for other in self.files):
            return SimpleNamespace(filename=name, st_mode=stat.S_IFDIR | 0o755, st_size=0, st_mtime=0)
        raise FileNotFoundError(errno.ENOENT, 'No such file', path)

    def stat(self, path):
        self.calls.append(('stat', path))
        return self._attributes(path)

    def lstat(self, path):
        return self._attributes(path, link=True)

    def readlink(self, path):
        return self.links[path]

    def listdir(self, path):
        self.calls.append(('listdir', path))
        self._attributes(path)
        prefix = path.rstrip('/') + '/'
        names = dict.fromkeys(other[len(prefix):].split('/')[0] for other in (*self.files, *self.links)
                              if other.startswith(prefix))
        for name in names:
            yield self._attributes(prefix + name, link=True)

    def read(self, path, limit):
        self._attributes(path)
        return self.files[path][:limit]

    def read_tail(self, path, size, count):
        self._attributes(path)
        return self.files[path][max(0, size - count):size]

    def download(self, path, stream, size, *, compress=False, progress=None, grow_to=None):
        self.before_download(path)
        self._attributes(path)
        self.downloads.append(path)
        data = self.files[path]
        if len(data) < size:
            raise OSError('Incomplete download; remote file ended early.')
        if grow_to is None and len(data) != size:
            raise OSError('Remote file changed during download. Please retry.')
        if grow_to is not None and len(data) > grow_to:
            raise ValueError(f'Download exceeds size limit ({grow_to} bytes).')
        stream.write(data)
        if progress:
            progress(len(data))
        return len(data)

    def each(self, function, items):
        for item in items:
            function(item)


class FakeRobotFiles:
    """application.ports.RobotFiles over one FakeRemote, or over one per address in ``remotes``, where nothing answers
    at other addresses. Set ``refuse`` to an exception to fail connecting."""

    def __init__(self, remote=None, remotes=None):
        self.remote = remote or FakeRemote()
        self.remotes = remotes
        self.refuse = None
        self.credentials = []

    def connect(self, credentials, job, *, expect=''):
        job.check()
        if self.refuse:
            raise self.refuse
        remote = self.remotes[credentials.ip] if self.remotes else self.remote
        if expect and expect != remote.fingerprint:
            raise ValueError('Robot identity changed. Reconnect from the application before retrying.')
        self.credentials.append(credentials)
        remote.connections += 1
        remote.open = True
        remote.attach(job)
        return remote

    def reachable(self, ip):
        return self.remotes is None or ip in self.remotes

    @staticmethod
    def transient(error):
        return isinstance(error, (TimeoutError, ConnectionError))


class FakeClient:
    """A live stream client: yields ``samples``, then blocks until closed (or raises ``then``)."""

    def __init__(self, samples, then=None, refuse=None):
        self.samples, self.then, self.refuse = list(samples), then, refuse
        self.closed = False

    def connect(self):
        if self.refuse:
            raise self.refuse

    def receive(self):
        if self.samples:
            return self.samples.pop(0)
        if self.then is not None:
            raise self.then
        while not self.closed:
            time.sleep(.002)
        raise ConnectionError('closed')

    def close(self):
        self.closed = True


@contextmanager
def temporary_services(robot_files=None, open_client=None):
    """Fully wired services that touch only a temporary folder and never a real robot."""
    from armchair.bootstrap import build_services
    with TemporaryDirectory() as folder:
        services = build_services(preferences_path=Path(folder) / 'preferences.json',
                                  trust_path=Path(folder) / 'known_hosts', robot_files=robot_files or FakeRobotFiles(),
                                  open_client=open_client or (lambda ip, rate: FakeClient([], refuse=OSError('no robot'))))
        try:
            yield services
        finally:
            services.shut_down()
            settle(services, timeout=2)


def settle(services, until=None, timeout=5.):
    """Pump the UI timer until ``until()`` is true, or by default until no job is running."""
    until = until or (lambda: not services.jobs._running)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        services.tick()
        if until():
            return True
        time.sleep(.003)
    return False


# Windows open only where nobody is working: scripts/ui_tests.py sets this on a hidden Windows desktop.
needs_window = unittest.skipUnless(os.environ.get('MOTIONSIM_UI_TESTS') == '1', 'opens windows; run scripts/ui_tests.py')


@contextmanager
def open_shell(robot_files=None, open_client=None):
    """The whole application in a real window, on temporary folders and a fake robot."""
    from armchair.bootstrap import open_window
    gc.collect()  # the previous test's window: a worker that collects it waits a second for each Tk variable
    with temporary_services(robot_files, open_client) as services:
        shell = open_window(services)
        shell.root.update()
        try:
            yield shell
        finally:
            if not shell.closing:
                for page in shell.pages.values():
                    page.unsaved = lambda: None
                shell.close()


def choose_robot(services, ip='192.0.2.5', password=PASSWORD):
    """Make a robot the one that pages download from, without a live connection."""
    services.link.choose(make_settings(ip, password=password))


def widgets(parent, kind):
    """Every widget of a class inside ``parent``."""
    for child in parent.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from widgets(child, kind)


def run_window(shell, until, timeout=10.):
    """Run the real event loop until ``until()`` is true."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        shell.root.update()
        if until():
            return True
        time.sleep(.005)
    return False
