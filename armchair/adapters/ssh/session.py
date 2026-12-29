"""The verified SSH connection behind every robot download (port: application.ports.RobotFiles).

Paramiko opens, authenticates and verifies. Bulk reads then use AsyncSSH, pinned to the key
paramiko verified, and fall back to paramiko when it cannot connect.
"""
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
import errno
from pathlib import Path
import shlex

import paramiko

from armchair.adapters.ssh import fast
from armchair.adapters.ssh.copy import DOWNLOAD_IDLE_TIMEOUT, SSH_TIMEOUT, copy_remote
from armchair.adapters.ssh.trust import AskPolicy, NotTrusted, fingerprint, known_hosts_path, replace_host_key
from armchair.application.ports import HostKeyQuestion

PARALLEL_FILES = 8
UNREACHABLE = (errno.ENETUNREACH, errno.EHOSTUNREACH)  # other network errors are ConnectionError or TimeoutError
CHANGED = ': file changed as we read it'
IDENTITY_CHANGED = 'Robot identity changed. Reconnect from the application before retrying.'


class SshRobotFiles:
    def __init__(self, *, trust_path=None, client_factory=paramiko.SSHClient, use_fast=None):
        self._trust_path = Path(trust_path) if trust_path is not None else known_hosts_path()
        self._client_factory = client_factory
        self._use_fast = fast.available() if use_fast is None else use_fast

    def connect(self, credentials, job, *, expect=''):
        client = self._verified_client(credentials, job, expect)
        try:
            return SshRemote(client, credentials, job, expect, self._use_fast)
        except BaseException:
            client.close()
            raise

    @staticmethod
    def transient(error):
        if isinstance(error, paramiko.SSHException):
            return not isinstance(error, (NotTrusted, paramiko.AuthenticationException, paramiko.BadHostKeyException))
        # Paramiko reports a connection that closed while idle as a plain OSError without a number.
        return (isinstance(error, (TimeoutError, EOFError, ConnectionError)) or isinstance(error, OSError)
                and (error.errno in UNREACHABLE or str(error) == 'Socket is closed'))

    def _verified_client(self, credentials, job, expect):
        job.check()
        client = self._client(job)
        if self._trust_path.exists():
            client.load_system_host_keys(str(self._trust_path))
        policy = AskPolicy(job)
        # Reconnecting inside one task must reach the same robot, so there is nothing to ask.
        client.set_missing_host_key_policy(paramiko.RejectPolicy() if expect else policy)
        try:
            self._login(client, credentials, job)
            if policy.approved is not None:
                self._save_key(credentials.ip, policy.approved)
            return client
        except paramiko.BadHostKeyException as changed:
            client.close()
            if expect:
                raise ValueError(IDENTITY_CHANGED) from None
            question = HostKeyQuestion(credentials.ip, fingerprint(changed.key), fingerprint(changed.expected_key))
            if not job.ask('host_key', question, False):
                raise NotTrusted('Host key replacement cancelled. Saved key unchanged.') from None
            # Pin the approved key: a second change during this retry is refused.
            client = self._client(job)
            client.get_host_keys().add(credentials.ip, changed.key.get_name(), changed.key)
            client.set_missing_host_key_policy(paramiko.RejectPolicy())
            self._login(client, credentials, job)
            self._save_key(credentials.ip, changed.key)
            return client
        except BaseException:
            client.close()
            raise

    def _client(self, job):
        client = self._client_factory()
        job.on_cancel(client.close)
        return client

    @staticmethod
    def _login(client, credentials, job):
        try:
            client.connect(credentials.ip, username=credentials.username, password=credentials.password,
                           timeout=SSH_TIMEOUT, banner_timeout=SSH_TIMEOUT, auth_timeout=SSH_TIMEOUT,
                           channel_timeout=SSH_TIMEOUT, look_for_keys=False, allow_agent=False)
        finally:
            job.check()

    def _save_key(self, hostname, key):
        try:
            replace_host_key(self._trust_path, hostname, key)
        except OSError as error:
            raise OSError(f'Could not update SSH trust file {self._trust_path}: {error}') from None


class SshRemote:
    def __init__(self, client, credentials, job, expect, use_fast):
        self._client = client
        self._credentials = credentials
        self._job = job
        self._use_fast = use_fast
        self._sessions = {}  # compress? -> FastSFTP
        self.engine = 'paramiko'
        transport = client.get_transport()
        self._host_key = transport.get_remote_server_key()
        self.fingerprint = fingerprint(self._host_key)
        if expect and self.fingerprint != expect:
            raise ValueError(IDENTITY_CHANGED)
        self._port = transport.getpeername()[1]
        self._sftp = client.open_sftp()
        # Reads time out only while nothing arrives; a slow transfer has no overall limit.
        self._sftp.get_channel().settimeout(DOWNLOAD_IDLE_TIMEOUT)
        job.on_cancel(self.close)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def attach(self, job):
        self._job = job
        job.on_cancel(self.close)

    def close(self):
        sessions, self._sessions = list(self._sessions.values()), {}
        for session in sessions:
            session.close()
        self._client.close()

    # Metadata ------------------------------------------------------------------------
    def stat(self, path):
        self._job.check()
        return self._sftp.stat(path)

    def lstat(self, path):
        self._job.check()
        session = self._sessions.get(False)
        return session.lstat(path) if session is not None else self._sftp.lstat(path)

    def listdir(self, path):
        entries = self._sftp.listdir_iter(path, read_aheads=8)
        for entry in entries:
            self._job.check()
            yield entry

    # Content -------------------------------------------------------------------------
    def read(self, path, limit):
        self._job.check()
        with self._sftp.open(path, 'rb') as stream:
            return stream.read(limit)

    def read_tail(self, path, size, count):
        self._job.check()
        with self._sftp.open(path, 'rb') as stream:
            stream.seek(max(0, size - count))
            return stream.read(min(size, count))

    def download(self, path, stream, size, *, compress=False, progress=None, grow_to=None):
        session = self._fast_session(compress)
        source = session.open(path, size) if session is not None else self._sftp.open(path, 'rb')
        with source as remote:
            try:
                return copy_remote(remote, stream, size, check_cancel=self._job.check, progress=progress,
                                   allow_growth=grow_to is not None, max_bytes=grow_to)
            except TimeoutError:
                self.close()  # nothing will answer on this connection, not even the closing of the file
                raise TimeoutError(f'Download stalled: no data received for {DOWNLOAD_IDLE_TIMEOUT} seconds. '
                                   'Try again.') from None

    def each(self, function, items):
        if self._fast_session(False) is None:
            for item in items:
                self._job.check()
                function(item)
            return
        # Small files are latency-bound: overlap their round trips.
        with ThreadPoolExecutor(PARALLEL_FILES, thread_name_prefix='robot-files') as pool:
            futures = [pool.submit(function, item) for item in items]
            finished, _ = wait(futures, return_when=FIRST_EXCEPTION)
            failure = next((f.exception() for f in finished if f.exception() is not None), None)
            if failure is not None:
                # Stop the others mid-file, then report the cause rather than their closed connections.
                for future in futures:
                    future.cancel()
                self.close()
                raise failure

    # Temporary archive: the only thing the application ever writes on a robot (NFR-01).
    def make_archive(self, sources, folder):
        path = f'{folder}/backup.tar'
        self._sftp.mkdir(folder, mode=0o700)
        channel = self._client.get_transport().open_session(timeout=SSH_TIMEOUT)
        output = bytearray()
        try:
            channel.set_combine_stderr(True)
            channel.exec_command(f'tar -P -cf {shlex.quote(path)} ' + ' '.join(map(shlex.quote, sources)))
            while True:
                self._job.check()
                if channel.recv_ready():
                    output.extend(channel.recv(65536))
                    del output[:-4096]
                elif channel.exit_status_ready():
                    break
                else:
                    self._job.wait(.1)  # tar is silent for minutes on large sources
            # Output precedes the exit status, but may have arrived since the last look.
            while channel.recv_ready():
                output.extend(channel.recv(65536))
            status = channel.recv_exit_status()
        finally:
            channel.close()
        detail = output[-4096:].decode('utf-8', errors='replace').strip()
        lines = detail.splitlines() if status else []
        # GNU tar ends with 1 when a file grew meanwhile, as the robot's log does. The archive is whole.
        if status not in (0, 1) or status == 1 and not (lines and all(line.endswith(CHANGED) for line in lines)):
            raise OSError(f'Robot tar exited with status {status}: {detail or "archive incomplete"}')
        return [line.removesuffix(CHANGED).removeprefix('tar: ') for line in lines]

    def remove_archive(self, path):
        self._sftp.remove(path)
        self._sftp.rmdir(path.rpartition('/')[0])

    def _fast_session(self, compress):
        self._job.check()
        if not self._use_fast or not isinstance(self._host_key, paramiko.PKey):
            return None
        if compress not in self._sessions:
            try:
                session = fast.FastSFTP.connect(self._credentials.ip, self._credentials.username,
                                                self._credentials.password, self._host_key, port=self._port,
                                                compress=compress, stop=lambda: self._job.stopping)
            except Exception as error:
                self._job.check()
                # Speed only: keep the verified connection and stop trying.
                self._use_fast = False
                self._job.status(f'Fast transfer unavailable ({error}); continuing with the standard SSH download.')
                return None
            self._sessions[compress] = session
            self.engine = 'AsyncSSH'
            self._job.check()
        return self._sessions[compress]
