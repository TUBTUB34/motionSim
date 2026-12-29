"""What the application needs from the outside world. The adapters package implements these."""
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import Protocol

LOG_PATH = '/root/log_history.txt'
FLIGHT_FOLDER = '/root/flightreports'
SERIAL_PATH = '/root/ur-serial'
MIB = 1024 * 1024


@dataclass(frozen=True)
class Credentials:
    """An SSH identity, held in memory only. The password never appears in ``repr``."""
    ip: str
    username: str
    password: str = field(repr=False)

    def __post_init__(self):
        try:
            ip_address(self.ip)
        except ValueError:
            raise ValueError('Enter a valid robot IP address.') from None
        if not self.username.strip() or not self.password:
            raise ValueError('Enter an SSH username and password to connect to the robot.')


@dataclass(frozen=True)
class HostKeyQuestion:
    """Asked as ``job.ask('host_key', ...)``; the answer is True to trust the key."""
    hostname: str
    fingerprint: str
    previous: str = ''  # the saved fingerprint, when this key would replace it


def absolute_robot_path(text, message):
    text = text.strip()
    if not text.startswith('/') or any(c in text for c in '\x00\r\n'):
        raise ValueError(message)
    return text


class Remote(Protocol):
    """One verified SSH connection. Attributes are named like ``os.stat_result``; missing paths raise FileNotFoundError."""
    fingerprint: str
    engine: str      # 'AsyncSSH' or 'paramiko', for progress texts

    def attach(self, job):
        """Use the open connection for another job, whose cancellation then closes it."""
    def stat(self, path): ...
    def lstat(self, path): ...
    def listdir(self, path):
        """Yield entries with ``filename`` and attributes, from bulk metadata requests."""
    def read(self, path, limit):
        """At most ``limit`` bytes from the start of a small file."""
    def read_tail(self, path, size, count):
        """The last ``count`` bytes of a file of ``size`` bytes."""
    def download(self, path, stream, size, *, compress=False, progress=None, grow_to=None):
        """Copy exactly ``size`` bytes, or up to ``grow_to`` for a file still being written. Returns the count."""
    def each(self, function, items):
        """Call ``function(item)`` for all items, overlapping them when the engine allows it."""
    def make_archive(self, sources, folder):
        """tar ``sources`` into ``backup.tar`` in a new private ``folder`` on the robot.

        Returns the files that the robot changed while they were read.
        """
    def remove_archive(self, path): ...
    def close(self): ...


class RobotFiles(Protocol):
    def connect(self, credentials, job, *, expect='') -> Remote:
        """Connect and verify. ``expect`` is a fingerprint that must not have changed."""
    def transient(self, error):
        """True when the connection dropped, so the same request may succeed after reconnecting."""
