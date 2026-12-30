"""Faster bulk SFTP reads with AsyncSSH, behind the existing ``copy_remote`` contract.

Paramiko still opens, authenticates and verifies every robot connection. This
module opens a second connection only after that, pinned to the exact host key
paramiko verified, with password authentication only (no key files, no agent).
The adapter below keeps block reads in flight ahead of the reader, so the
link never idles between windows the way 32 x 32 KiB paramiko readv windows
do on high-latency links. One file can be read over several connections:
a lost packet halves the speed of one connection, not of the others.

``RemoteFile`` looks like the paramiko file ``copy_remote`` expects, so the
exact-size, growth-ceiling, remote-changed and cancellation checks are
unchanged. Callers fall back to paramiko when AsyncSSH is unavailable.
"""
import asyncio
from collections import deque
import concurrent.futures
import errno
import importlib.util
import threading
import time
from types import SimpleNamespace

from armchair.adapters.ssh.copy import DOWNLOAD_IDLE_TIMEOUT, SSH_TIMEOUT

# Imported when the first fast session opens: it takes a third of a second, and
# pages that only might download should not pay for it when they open.
asyncssh = None

# 32 KiB is the request size every SFTP server accepts (older robot OpenSSH
# builds cap larger ones); depth, not request size, is what fills a slow link.
BLOCK_SIZE = 32 * 1024
# 2 MiB requested per connection, shared by all files that it reads: about 20 MiB/s at 100 ms. More would make the last
# file in the queue of a slow link look stalled.
IN_FLIGHT = 64
WINDOW = 16 * 1024 * 1024  # SSH flow-control window
COMPRESSION = ['zlib@openssh.com', 'zlib', 'none']


def available():
    """True when AsyncSSH is installed (without importing it)."""
    try:
        return asyncssh is not None or importlib.util.find_spec('asyncssh') is not None
    except (ImportError, ValueError):
        return False


def _load():
    global asyncssh
    if asyncssh is None:
        import asyncssh as module
        asyncssh = module
    return asyncssh


def _run_loop(loop):
    try:
        loop.run_forever()
    finally:
        loop.close()


def _stop_loop(loop):
    """Cancel everything still pending (so waiting workers return), then stop; the loop thread closes it."""
    for task in asyncio.all_tasks(loop):
        task.cancel()
    loop.call_later(.5, loop.stop)


class FastSFTP:
    """One AsyncSSH SFTP session on a private event loop thread. Any worker thread may use it."""

    def __init__(self, loop, thread, connection, sftp):
        self._loop, self._thread = loop, thread
        self._connection, self._sftp = connection, sftp
        self._closed = False
        self._lock = threading.Lock()
        self.waiting = 0  # block reads without an answer yet

    @classmethod
    def connect(cls, host, username, password, host_key, *, port=22, compress=False, timeout=SSH_TIMEOUT,
                stop=None):
        """Open a session that trusts only ``host_key`` (a verified paramiko PKey).

``stop`` (a callable) abandons a slow connection attempt promptly when it returns True.
"""
        try:
            _load()
        except ImportError:
            raise RuntimeError('AsyncSSH is not installed.') from None
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=_run_loop, args=(loop,), name='fast-sftp', daemon=True)
        thread.start()
        # Trust exactly this key, whatever name or port the host is reached by.
        known = ([asyncssh.import_public_key(f'{host_key.get_name()} {host_key.get_base64()}')], [], [])

        async def open_session():
            connection = await asyncssh.connect(
                host, port, username=username, password=password, known_hosts=known,
                client_keys=None, agent_path=None, preferred_auth='password,keyboard-interactive',
                compression_algs=COMPRESSION if compress else ['none'],
                connect_timeout=timeout, login_timeout=timeout, window=WINDOW,
                # Notice a dead link within about a minute without limiting slow transfers.
                keepalive_interval=15, keepalive_count_max=4)
            try:
                return connection, await connection.start_sftp_client()
            except BaseException:
                connection.close()
                raise
        future = asyncio.run_coroutine_threadsafe(open_session(), loop)
        deadline = time.monotonic() + timeout * 3
        try:
            while True:
                try:
                    connection, sftp = future.result(.1)
                    break
                except concurrent.futures.TimeoutError:
                    if stop is not None and stop():
                        raise ConnectionError('Connection attempt cancelled.') from None
                    if time.monotonic() > deadline:
                        raise TimeoutError('AsyncSSH connection timed out.') from None
        except BaseException:
            future.cancel()
            loop.call_soon_threadsafe(_stop_loop, loop)
            raise
        return cls(loop, thread, connection, sftp)

    def submit(self, function, *arguments, **options):
        async def run():
            return await function(*arguments, **options)
        # The lock makes "not closed yet" and "scheduled" one step, so nothing
        # is queued on a loop that close() is already stopping.
        with self._lock:
            if not self._closed:
                return asyncio.run_coroutine_threadsafe(run(), self._loop)
        raise ConnectionError('Fast transfer connection closed.')

    def read(self, handle, length, offset):
        future = self.submit(handle.read, length, offset)
        with self._lock:
            self.waiting += 1
        future.add_done_callback(self._answered)
        return future

    def _answered(self, _future):
        with self._lock:
            self.waiting -= 1

    def wait(self, future, timeout=DOWNLOAD_IDLE_TIMEOUT):
        try:
            return future.result(timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(f'Download stalled: no data received for {timeout} seconds.') from None
        except concurrent.futures.CancelledError:
            raise ConnectionError('Fast transfer connection closed.') from None
        except asyncssh.SFTPConnectionLost as error:
            raise ConnectionError(f'Robot connection lost: {error.reason or type(error).__name__}') from None
        except asyncssh.SFTPNoSuchFile as error:
            raise FileNotFoundError(errno.ENOENT, error.reason or 'No such file') from None
        except asyncssh.SFTPPermissionDenied as error:
            raise PermissionError(errno.EACCES, error.reason or 'Permission denied') from None
        except asyncssh.SFTPError as error:
            raise OSError(f'Robot SFTP error: {error.reason or type(error).__name__}') from None
        except asyncssh.Error as error:
            raise ConnectionError(f'Robot connection lost: {error.reason or type(error).__name__}') from None

    def stat(self, path):
        return _attributes(self.wait(self.submit(self._sftp.stat, path)))

    def lstat(self, path):
        return _attributes(self.wait(self.submit(self._sftp.lstat, path)))

    def readlink(self, path):
        return self.wait(self.submit(self._sftp.readlink, path))

    def listdir(self, path):
        return [_attributes(entry.attrs, entry.filename) for entry in self.wait(self.submit(self._sftp.readdir, path))
                if entry.filename not in ('.', '..')]

    def open(self, path):
        return self.submit(self._sftp.open, path, 'rb', block_size=0)

    def close(self):
        """Safe from any thread; pending reads are cancelled so blocked workers return."""
        with self._lock:
            if self._closed:
                return
            self._closed = True

        def shutdown():
            self._connection.close()
            _stop_loop(self._loop)
        try:
            self._loop.call_soon_threadsafe(shutdown)
        except RuntimeError:
            pass


def _attributes(attrs, filename=''):
    """Named like paramiko's."""
    return SimpleNamespace(filename=filename, st_mode=attrs.permissions, st_size=attrs.size, st_mtime=attrs.mtime)


class RemoteFile:
    """Sequential reader with a FIFO of parallel block reads; supports the calls ``copy_remote`` makes.

Blocks are asked over the least busy of ``sessions``, so a faster connection carries more of the file. ``size`` (when
known) limits read-ahead to the file and one probe for its end.

Each wait covers one 32 KiB block, so the idle timeout still means "no data
arrived", even on links far slower than the data in flight.
"""

    def __init__(self, sessions, path, size=None):
        opening = [(session, session.open(path)) for session in sessions]
        self._handles = []
        self._pending = deque()  # (offset, length, session, handle, future)
        try:
            for session, future in opening:
                self._handles.append((session, session.wait(future)))
        except BaseException:
            self.close()
            raise
        self._size = size
        self._buffer = bytearray()
        self._position = self._requested = 0
        self._ended = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def _cancel(self):
        while self._pending:
            self._pending.popleft()[-1].cancel()

    def close(self):
        self._cancel()
        handles, self._handles = self._handles, []
        for session, handle in handles:
            try:
                session.submit(handle.close)  # nothing depends on the answer, a round trip away
            except ConnectionError:
                pass

    def _ask_ahead(self):
        """Fill the connections up to IN_FLIGHT, but keep at least one block of this file on its way."""
        while not self._pending or self._size is None or self._requested <= self._size:
            session, handle = min(self._handles, key=lambda item: item[0].waiting)
            if self._pending and session.waiting >= IN_FLIGHT:
                return
            left = BLOCK_SIZE if self._size is None else self._size - self._requested
            length = min(BLOCK_SIZE, left) if left > 0 else BLOCK_SIZE
            self._pending.append((self._requested, length, session, handle,
                                  session.read(handle, length, self._requested)))
            self._requested += length

    def _read_at(self, offset, length):
        if offset != self._position:
            self._cancel()
            self._buffer.clear()
            self._position = self._requested = offset
            self._ended = False
        if self._ended and not self._buffer:
            # Past the end seen so far: a growing log may have more now.
            session, handle = self._handles[0]
            block = session.wait(session.read(handle, length, offset))
            self._position += len(block)
            self._requested = self._position
            return block
        while len(self._buffer) < length and not self._ended:
            self._ask_ahead()
            offset, wanted, session, handle, future = self._pending.popleft()
            data = session.wait(future)
            # A server may answer with fewer bytes than asked without being at
            # the end; only an empty reply means end of file.
            while data and len(data) < wanted:
                more = session.wait(session.read(handle, wanted - len(data), offset + len(data)))
                if not more:
                    break
                data += more
            self._buffer += data
            if len(data) < wanted:
                self._ended = True
                self._cancel()
                self._requested = self._position + len(self._buffer)
        block = bytes(self._buffer[:length])
        del self._buffer[:length]
        self._position += len(block)
        return block

    def readv(self, chunks, max_concurrent_prefetch_requests=None):
        for offset, length in chunks:
            yield self._read_at(offset, length)

    def read(self, size):
        return self._read_at(self._position, size)
