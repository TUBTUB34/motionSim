"""SSH host keys: fingerprints, the question to the user, and the known_hosts file."""
import base64
import hashlib
from pathlib import Path

import paramiko

from armchair.adapters.files import atomic_file
from armchair.application.ports import HostKeyQuestion


def known_hosts_path():
    # Native Windows uses the Windows profile; WSL uses the Linux home directory.
    return Path.home() / '.ssh' / 'known_hosts'


def fingerprint(key):
    return 'SHA256:' + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')


def replace_host_key(path, hostname, key):
    """Save ``key`` as the only key of ``hostname``. Other hosts, comments and markers are kept."""
    path = Path(path).resolve()
    original = path.read_bytes().decode('utf-8', errors='surrogateescape') if path.exists() else ''
    lines = []
    for line in original.splitlines():
        fields = line.split()
        if fields and not line.lstrip().startswith(('#', '@')):
            names = [name for name in fields[0].split(',') if not _names_host(name, hostname)]
            if not names:
                continue
            line = line.replace(fields[0], ','.join(names), 1)
        lines.append(line)
    lines.append(f'{hostname} {key.get_name()} {key.get_base64()}')
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    with atomic_file(path) as stream:
        stream.write(('\n'.join(lines) + '\n').encode('utf-8', errors='surrogateescape'))
        Path(stream.name).chmod(mode)


def _names_host(name, hostname):
    if name.startswith('|1|'):
        try:
            return paramiko.HostKeys.hash_host(hostname, name) == name
        except (ValueError, TypeError):
            return False
    return name == hostname


class NotTrusted(paramiko.SSHException):
    """The user declined a key. Asking again at once would only repeat the question."""


class AskPolicy(paramiko.MissingHostKeyPolicy):
    """Asks about an unknown robot. The approved key is saved by the caller, after the login succeeds."""

    def __init__(self, job):
        self.job = job
        self.approved = None

    def missing_host_key(self, client, hostname, key):
        if not self.job.ask('host_key', HostKeyQuestion(hostname, fingerprint(key)), False):
            raise NotTrusted('SSH host key was not accepted.')
        client.get_host_keys().add(hostname, key.get_name(), key)
        self.approved = key
