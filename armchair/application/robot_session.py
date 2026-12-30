"""One verified robot for many requests: a dropped connection is reopened, but never to another robot."""
from contextlib import contextmanager

from armchair.application.archives import robot_folder_name
from armchair.application.ports import SERIAL_PATH

RETRY_DELAYS = (.25, .5)


def read_serial(remote):
    """The controller serial, or '' where the robot does not offer it."""
    try:
        return remote.read(SERIAL_PATH, 256).decode('utf-8', errors='replace').strip()
    except (FileNotFoundError, PermissionError):
        return ''


class RobotSession:
    """``opened(job)`` runs after every new connection, once ``fingerprint`` and ``serial`` are known."""

    def __init__(self, robot_files, credentials, *, opened=lambda job: None):
        self._robot_files, self._credentials, self._opened = robot_files, credentials, opened
        self._remote = self._job = None
        self.fingerprint = self.serial = ''

    @property
    def robot(self):
        """The name that stands for this robot in archives and manifests."""
        return robot_folder_name(self.fingerprint, self.serial)

    @property
    def is_open(self):
        return self._remote is not None

    def close(self):
        """Drop the connection. Safe while no job uses it."""
        remote, self._remote = self._remote, None
        if remote is not None:
            remote.close()

    def forget(self):
        """The user starts over: another robot is trusted like any new one."""
        self.fingerprint = self.serial = ''

    @contextmanager
    def working(self, job):
        """Lend the connection to this job. Any failure closes it, so the next request starts clean."""
        self._job = job
        if self._remote is not None:
            self._remote.attach(job)
        try:
            yield
        except BaseException:
            self.close()
            raise

    def attempt(self, action):
        """``action(remote)``. After a dropped connection, reconnect and try again, at most twice."""
        for attempt, delay in enumerate((*RETRY_DELAYS, None), 1):
            try:
                return action(self._connected())
            except Exception as error:
                self._job.check()  # cancelling closes the connection; that is not a failure
                if delay is None or not self._robot_files.transient(error):
                    raise
                self.close()
                self._job.status(f'Connection dropped · Retrying ({attempt}/{len(RETRY_DELAYS)})…')
                self._job.wait(delay)

    def _connected(self):
        if self._remote is None:
            self._job.status('Connecting to the robot…')
            remote = self._robot_files.connect(self._credentials, self._job, expect=self.fingerprint)
            try:
                serial = read_serial(remote)
                if self.serial and serial != self.serial:
                    raise ValueError('Robot serial changed or could not be verified. Refresh or reconnect before '
                                     'retrying.')
            except BaseException:
                remote.close()
                raise
            self._remote, self.fingerprint, self.serial = remote, remote.fingerprint, serial
            self._opened(self._job)
        return self._remote
