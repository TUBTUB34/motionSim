"""All-or-nothing local writes. Every save in the application goes through here."""
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import time


@contextmanager
def atomic_file(destination, mode='wb', *, check=lambda: None, **options):
    """Write to a hidden file beside ``destination`` and replace it only when the block succeeds.

    ``check`` runs just before the replacement, so a job cancelled during the write publishes nothing.
    The yielded stream has ``.name``, for libraries that want a path, and ``.destination``, which the block may change
    within the same folder when the final name depends on the content.
    """
    destination = Path(destination)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode, dir=destination.parent, prefix=f'.{destination.stem[:40]}-',
                                         suffix='.part' + destination.suffix, delete=False, **options) as stream:
            temporary, stream.destination = Path(stream.name), destination
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        check()
        _replace(temporary, stream.destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _replace(source, destination):
    """On Windows a virus scanner, OneDrive or another page may have the old file open for a moment."""
    for _ in range(20 if os.name == 'nt' else 0):
        try:
            return os.replace(source, destination)
        except PermissionError:
            time.sleep(.1)
    os.replace(source, destination)


def write_text(destination, text):
    with atomic_file(destination, 'w', encoding='utf-8', newline='') as stream:
        stream.write(text)


def read_bounded(path, limit, message):
    """The whole file, or ValueError(message) when it is larger than ``limit`` bytes."""
    with Path(path).open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(message)
    return data
