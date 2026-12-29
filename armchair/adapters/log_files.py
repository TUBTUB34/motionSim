"""Robot logs on this PC: bounded reading, and saving a downloaded pair as original bytes, both or neither."""
import os
from pathlib import Path
import shutil
import tempfile

from armchair.adapters.files import atomic_file
from armchair.domain.log_events import MAX_LOG_BYTES, LogData, parse_events, summarize
from armchair.domain.robots import JOINTS


def with_partner(path):
    """``path`` and, when it exists beside it, the other half of its .txt and .bak pair."""
    path = Path(path)
    other = {'.txt': '.bak', '.bak': '.txt'}.get(path.suffix.lower())
    partner = path.with_suffix(other) if other else None
    return [path, partner] if partner and partner.is_file() else [path]


def load_logs(paths, check=lambda: None, *, source=None):
    """One timeline from a log and its rotated .bak, which is read first."""
    paths = sorted(map(Path, paths), key=lambda path: path.suffix.lower() != '.bak')
    metadata = {'files': [path.name for path in paths]}
    events, skipped = read_events(paths, metadata, check)
    events.sort(key=lambda event: event['time'], reverse=True)
    check()
    return LogData(source or ' + '.join(metadata['files']), events, skipped, metadata,
                   summarize(events, JOINTS, metadata))


def read_events(paths, metadata=None, check=lambda: None, include_unmapped=False):
    """``parse_events`` over files, oldest first."""
    def files():
        for path in map(Path, paths):
            with path.open(encoding='utf-8', errors='replace') as stream:
                yield str(path), stream
    if any(Path(path).stat().st_size > MAX_LOG_BYTES for path in paths):
        raise ValueError('Log exceeds 64 MiB per file. Choose a smaller log file.')
    return parse_events(files(), metadata, check, include_unmapped=include_unmapped)


def save_log_pair(paths, destination, check=lambda: None):
    """Save downloaded logs at ``destination`` and its .bak. Returns the saved paths, oldest log first."""
    destination = Path(destination)
    partner = destination.with_suffix('.bak')
    if len(paths) == 1:
        if partner.exists():
            raise ValueError('Choose a different filename: an older .bak already exists here but the robot has no '
                             'backup log.')
        with atomic_file(destination, check=check) as stream:
            _copy(paths[0], stream)
        return [destination]
    if partner == destination:
        raise ValueError('Choose a .txt filename to save both log files.')
    rotated, current = paths
    spare = _spare_copy(partner) if partner.exists() else None
    published = False
    try:
        # The current log is replaced last. If that fails, the .bak goes back to what it was.
        with atomic_file(destination, check=check) as stream:
            _copy(current, stream)
            with atomic_file(partner, check=check) as other:
                _copy(rotated, other)
            published = True
    except BaseException as error:
        if published:
            kept, spare = spare, None  # a restore uses it up; a failed one leaves it for the user
            _restore(partner, kept, error)
        raise
    finally:
        if spare is not None:
            spare.unlink(missing_ok=True)
    return [partner, destination]


def _restore(partner, spare, cause):
    """Undo a published .bak. When even that is refused, keep the spare copy and say where it is."""
    try:
        if spare is None:
            partner.unlink()
        else:
            os.replace(spare, partner)
    except OSError:
        left = f'previous copy at {spare}' if spare else 'new file could not be removed'
        raise OSError(f'Log save failed: {cause}. Recovery needed: {partner}: {left}') from cause


def _spare_copy(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.ur-log-restore-', delete=False) as stream:
        _copy(path, stream)
        stream.flush()
        os.fsync(stream.fileno())
    return Path(stream.name)


def _copy(source, stream):
    with Path(source).open('rb') as original:
        shutil.copyfileobj(original, stream)
