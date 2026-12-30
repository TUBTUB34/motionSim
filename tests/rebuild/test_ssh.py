"""The SSH adapter against a real SSH/SFTP server on localhost."""
import asyncio
import io
import logging
import os
from pathlib import Path
import socket
import stat
import tarfile
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

try:
    import asyncssh
except ImportError:
    raise unittest.SkipTest('AsyncSSH is not installed') from None
import paramiko

from armchair.adapters.ssh import session as session_module
from armchair.adapters.ssh.session import SshRobotFiles
from armchair.adapters.ssh.trust import fingerprint
from armchair.application.backups import back_up
from armchair.application.jobs import Cancelled
from armchair.application.ports import FLIGHT_FOLDER, LOG_PATH, Credentials
from armchair.application.robot_pull import RobotPaths
from tests.rebuild.fakes import PASSWORD, DirectJob, temporary_services
from tests.spec import proves


class Server(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return (username, password) == ('root', PASSWORD)


class PacedFiles(asyncssh.SFTPServer):
    """Sends slow.bin one block every .1 s, and nothing after the first two blocks of stalled.bin."""

    PAUSE = .1

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self._turn = asyncio.Lock()

    async def read(self, file, offset, size):
        name = Path(os.fsdecode(file.name)).name
        if name == 'slow.bin':
            async with self._turn:
                await asyncio.sleep(self.PAUSE)
        elif name == 'stalled.bin' and offset >= 65536:
            await asyncio.sleep(30)
        return super().read(file, offset, size)


class SshTests(unittest.TestCase):
    def setUp(self):
        logging.getLogger('asyncio').setLevel(logging.ERROR)  # the server warns when a test cancels its client
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.folder / 'robot'
        (self.root / 'tmp').mkdir(parents=True)
        self.trust = self.folder / 'known_hosts'
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_loop, thread)
        self.serve()

    def stop_loop(self, thread):
        async def drain():
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        asyncio.run_coroutine_threadsafe(drain(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        thread.join(5)
        self.loop.close()

    def serve(self):
        key = asyncssh.generate_private_key('ssh-ed25519')
        root, connections = self.root, []
        self.connections = connections

        class RecordedServer(Server):
            def connection_made(self, connection):
                connections.append(connection)

        async def start():
            return await asyncssh.create_server(RecordedServer, '127.0.0.1', 0, server_host_keys=[key],
                                                sftp_factory=lambda channel: PacedFiles(channel, chroot=str(root)))
        self.server = asyncio.run_coroutine_threadsafe(start(), self.loop).result(10)
        self.port = self.server.sockets[0].getsockname()[1]
        self.addCleanup(self.stop_server)

    def stop_server(self):
        async def stop():
            self.server.close()
            for connection in self.connections:
                connection.abort()
            await asyncio.sleep(0)  # lets the transports close
        asyncio.run_coroutine_threadsafe(stop(), self.loop).result(10)

    def robot_files(self, **options):
        test = self

        class Client(paramiko.SSHClient):
            """Robots listen on 22 and are known by their bare address; only the socket goes to the test port."""
            def connect(self, host, **arguments):
                return super().connect(host, sock=socket.create_connection((host, test.port)), **arguments)
        return SshRobotFiles(trust_path=self.trust, client_factory=Client, **options)

    def connect(self, job=None, *, password=PASSWORD, expect='', **options):
        job = job or DirectJob({'host_key': True})
        remote = self.robot_files(**options).connect(Credentials('127.0.0.1', 'root', password), job, expect=expect)
        self.addCleanup(remote.close)
        return remote

    @proves('CON-11')
    def test_a_new_robot_is_asked_about_once_and_saved_after_the_login(self):
        job = DirectJob({'host_key': True})
        remote = self.connect(job)
        self.assertEqual(job.questions[0][1].fingerprint, remote.fingerprint)
        self.assertEqual(job.questions[0][1].previous, '')
        again = DirectJob()
        self.connect(again)
        self.assertEqual(again.questions, [])

    @proves('CON-11')
    def test_a_refused_key_or_a_failed_login_saves_nothing(self):
        with self.assertRaises(paramiko.SSHException):
            self.connect(DirectJob({'host_key': False}))
        with self.assertRaises(paramiko.AuthenticationException):
            self.connect(password='wrong')
        self.assertFalse(self.trust.exists())

    @proves('CON-12')
    def test_a_changed_key_is_replaced_only_when_accepted(self):
        old = self.connect().fingerprint
        with self.trust.open('a') as stream:
            stream.write('other-robot ' + self.trust.read_text().split(maxsplit=1)[1])
        before = self.trust.read_text()
        self.stop_server()
        self.serve()  # another robot answers at the same address
        with self.assertRaisesRegex(paramiko.SSHException, 'Saved key unchanged'):
            self.connect(DirectJob({'host_key': False}))
        self.assertEqual(self.trust.read_text(), before)
        job = DirectJob({'host_key': True})
        new = self.connect(job).fingerprint
        self.assertEqual((job.questions[0][1].previous, job.questions[0][1].fingerprint), (old, new))
        self.assertEqual(self.trust.read_text().splitlines()[0], before.splitlines()[1])  # the other robot is kept
        self.assertEqual(len(self.trust.read_text().splitlines()), 2)
        quiet = DirectJob()
        self.connect(quiet)
        self.assertEqual(quiet.questions, [])

    @proves('CON-12')
    def test_a_second_change_during_the_retry_is_refused(self):
        self.connect()
        before = self.trust.read_text()
        self.stop_server()
        self.serve()

        class Swapping(DirectJob):
            def ask(job, kind, details, default=None):
                self.stop_server()
                self.serve()
                return True
        with self.assertRaises(paramiko.SSHException):
            self.connect(Swapping())
        self.assertEqual(self.trust.read_text(), before)

    @proves('CON-12', 'NFR-04')
    def test_an_expected_identity_is_never_asked_about(self):
        remote = self.connect()
        job = DirectJob({'host_key': True})
        self.connect(job, expect=remote.fingerprint)
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            self.connect(job, expect='SHA256:another')
        self.assertEqual(job.questions, [])

    @proves('NFR-04', 'NFR-09')
    def test_both_engines_copy_exactly_and_say_which_one_ran(self):
        data = os.urandom(3 * 1024 * 1024 + 123)
        (self.root / 'file.bin').write_bytes(data)
        for use_fast, engine in ((True, 'AsyncSSH'), (False, 'paramiko')):
            with self.subTest(engine):
                remote, target, seen = self.connect(use_fast=use_fast), io.BytesIO(), []
                self.assertEqual(remote.download('/file.bin', target, len(data), compress=True, progress=seen.append), len(data))
                self.assertEqual((target.getvalue() == data, seen[-1], remote.engine), (True, len(data), engine))

    @proves('NFR-04', 'NFR-09')
    def test_large_files_are_read_over_several_verified_connections(self):
        files = {f'/recording{number}.zip': os.urandom(1536 * 1024 + number) for number in range(3)}
        for name, data in files.items():
            (self.root / name[1:]).write_bytes(data)
        remote, copies = self.connect(), {name: io.BytesIO() for name in files}
        remote.each(lambda name: remote.download(name, copies[name], len(files[name])), list(files))
        self.assertEqual({name: copy.getvalue() for name, copy in copies.items()}, files)
        self.assertEqual(len(self.connections), 1 + session_module.CONNECTIONS)  # the first one verified the robot
        self.assertEqual([session.waiting for session in remote._more], [0] * len(remote._more))

    @proves('NFR-09')
    def test_a_robot_that_refuses_further_connections_is_read_over_the_first(self):
        data = os.urandom(2 * 1024 * 1024)
        (self.root / 'file.bin').write_bytes(data)
        remote, target = self.connect(), io.BytesIO()
        remote.each(remote.stat, ['/file.bin'])
        with patch.object(session_module.fast.FastSFTP, 'connect', side_effect=ConnectionError('too many')):
            remote.download('/file.bin', target, len(data))
        self.assertEqual((target.getvalue() == data, remote.engine), (True, 'AsyncSSH'))

    @proves('NFR-07')
    def test_a_file_that_queues_behind_a_large_one_is_not_taken_for_stalled(self):
        sizes = {'/large/slow.bin': 200 * 32768, '/later/slow.bin': 32768}
        for name, size in sizes.items():
            (self.root / name[1:]).parent.mkdir()
            (self.root / name[1:]).write_bytes(bytes(size))
        queued = threading.Event()

        def download(name):
            if name.startswith('/later'):
                queued.wait(10)
            remote.download(name, io.BytesIO(), sizes[name], progress=lambda _count: queued.set())
        with (patch.object(PacedFiles, 'PAUSE', .016), patch.object(session_module, 'LARGE', 2 ** 30),
              patch.object(session_module.fast.FastSFTP.wait, '__defaults__', (2.,))):  # the large one takes 3.2 s
            remote = self.connect()
            remote.each(download, list(sizes))

    @proves('NFR-09')
    def test_without_the_fast_engine_the_standard_one_is_used_and_named(self):
        (self.root / 'file.bin').write_bytes(b'x' * 1000)
        job = DirectJob({'host_key': True})
        remote = self.connect(job)
        original, session_module.fast.FastSFTP.connect = session_module.fast.FastSFTP.connect, None
        self.addCleanup(setattr, session_module.fast.FastSFTP, 'connect', original)
        self.assertEqual(remote.download('/file.bin', io.BytesIO(), 1000), 1000)
        self.assertEqual(remote.engine, 'paramiko')
        self.assertIn('continuing with the standard SSH download', job.statuses[0])

    @proves('LOG-09')
    def test_a_growing_file_is_read_to_its_end_within_the_limit(self):
        (self.root / 'log.txt').write_bytes(b'a' * 1500)
        remote, target = self.connect(), io.BytesIO()
        self.assertEqual(remote.download('/log.txt', target, 1000, grow_to=2000), 1500)
        with self.assertRaisesRegex(ValueError, 'size limit'):
            remote.download('/log.txt', io.BytesIO(), 1000, grow_to=1200)
        with self.assertRaisesRegex(OSError, 'changed'):
            remote.download('/log.txt', io.BytesIO(), 1000)

    @proves('NFR-06')
    def test_cancelling_stops_a_download_and_closes_the_connection(self):
        (self.root / 'big.bin').write_bytes(bytes(8 * 1024 * 1024))
        for use_fast in (True, False):
            job = DirectJob({'host_key': True})
            remote = self.connect(job, use_fast=use_fast)
            with self.assertRaises((Cancelled, OSError, EOFError)):
                remote.download('/big.bin', io.BytesIO(), 8 * 1024 * 1024, progress=lambda count: job.cancel())
            with self.assertRaises(Exception):
                remote.attach(DirectJob())
                remote.stat('/big.bin')

    @proves('NFR-07')
    def test_only_silence_ends_a_download_never_its_total_time(self):
        size = 8 * 32768
        for name in ('slow.bin', 'stalled.bin'):
            (self.root / name).write_bytes(bytes(size))
        self.assertEqual(session_module.DOWNLOAD_IDLE_TIMEOUT, 60)
        silence = .4  # seconds, standing in for the 60; slow.bin needs about .8 in all
        with (patch.object(session_module, 'DOWNLOAD_IDLE_TIMEOUT', silence),
              patch.object(session_module.fast.FastSFTP.wait, '__defaults__', (silence,))):
            for use_fast in (True, False):
                with self.subTest(use_fast=use_fast):
                    remote, started = self.connect(use_fast=use_fast), time.monotonic()
                    self.assertEqual(remote.download('/slow.bin', io.BytesIO(), size), size)
                    self.assertGreater(time.monotonic() - started, silence)
                    with self.assertRaisesRegex(TimeoutError, 'stalled: no data received'):
                        remote.download('/stalled.bin', io.BytesIO(), size)

    @proves('BAK-01', 'BAK-04', 'NFR-01')
    def test_a_backup_over_a_real_connection_with_both_engines(self):
        contents = {'programs/a.urp': b'program', 'programs/deep/er/b.script': os.urandom(300_000),
                    'apps/empty.txt': b'', 'root/log_history.txt': b'row\n' * 9000,
                    **{f'root/flightreports/recording{n}.zip': os.urandom(9000) for n in range(40)},
                    **{f'programs/many/{n}.txt': str(n).encode() for n in range(60)}}
        for name, data in contents.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
        before = sorted(self.root.rglob('*'))
        for use_fast in (True, False):
            with self.subTest(use_fast=use_fast), temporary_services(self.robot_files(use_fast=use_fast)) as services:
                with patch.object(SshRobotFiles, 'reachable', return_value=True):
                    outcome = back_up(services.robot_files, services.archives, Credentials('127.0.0.1', 'root', PASSWORD),
                                      DirectJob({'host_key': True}), contents=('programs', 'apps', 'logs', 'flights'),
                                      paths=RobotPaths(LOG_PATH, FLIGHT_FOLDER))
                self.assertTrue(outcome.complete, outcome)
                path, = services.archives.folder.iterdir()
                with tarfile.open(path) as archive:
                    self.assertEqual({info.name[1:]: archive.extractfile(info).read() for info in archive if info.isreg()},
                                     contents)
        self.assertEqual(sorted(self.root.rglob('*')), before)

    @proves('BAK-06')
    def test_an_address_is_probed_before_logging_in(self):
        with patch.object(paramiko.config, 'SSH_PORT', self.port):
            self.assertTrue(SshRobotFiles.reachable('127.0.0.1'))
        with socket.create_server(('127.0.0.1', 0)) as unused:
            port = unused.getsockname()[1]
        with patch.object(paramiko.config, 'SSH_PORT', port):
            self.assertFalse(SshRobotFiles.reachable('127.0.0.1'))

    @unittest.skipIf(os.name == 'nt', 'Windows lets only administrators make links')
    def test_links_are_seen_and_can_be_read(self):
        (self.root / 'programs').mkdir()
        (self.root / 'latest').symlink_to(self.root / 'programs')
        remote = self.connect()
        self.assertTrue(stat.S_ISLNK(remote.lstat('/latest').st_mode))
        self.assertTrue(stat.S_ISDIR(remote.stat('/latest').st_mode))
        self.assertEqual(remote.readlink('/latest'), '/programs')

    def test_missing_files_look_missing_with_both_engines(self):
        for use_fast in (True, False):
            remote = self.connect(use_fast=use_fast)
            with self.assertRaises(FileNotFoundError):
                remote.stat('/nothing')
            with self.assertRaises(FileNotFoundError):
                remote.download('/nothing', io.BytesIO(), 10)

    @proves('NFR-07')
    def test_a_connection_that_drops_while_a_file_is_opened_is_tried_again(self):
        remote = self.connect()
        remote.each(remote.stat, ['/tmp'])
        self.stop_server()
        with self.assertRaises(Exception) as dropped:
            remote.download('/file.bin', io.BytesIO(), 10)
        self.assertTrue(SshRobotFiles.transient(dropped.exception), repr(dropped.exception))
