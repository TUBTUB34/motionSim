"""Bounded reading of robot logs on this PC, on their own or inside a backup."""
import io
from pathlib import Path

from armchair.application.archives import open_saved, saved_state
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
            with open_saved(path) as raw, io.TextIOWrapper(raw, encoding='utf-8', errors='replace') as stream:
                yield str(path), stream
    if any(saved_state(path)[1] > MAX_LOG_BYTES for path in paths):
        raise ValueError('Log exceeds 64 MiB per file. Choose a smaller log file.')
    return parse_events(files(), metadata, check, include_unmapped=include_unmapped)
