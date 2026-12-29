"""The progress line every single-file download reports: name, size, speed and engine."""
import time

from armchair.application.ports import MIB

REPORT_SECONDS = .2


def _speed(rate):
    if rate >= MIB:
        return f'{rate / MIB:.2f} MiB/s'
    return f'{rate / 1024:.1f} KiB/s' if rate >= 1024 else f'{rate:.0f} B/s'


def download_progress(remote, job, name, size):
    """A ``progress`` callable for ``remote.download``. A slow link reports several times a second at most."""
    started = reported = time.monotonic()
    job.status(f'Downloading {name} · {size / MIB:.2f} MiB')

    def report(total):
        nonlocal reported
        now = time.monotonic()
        if now - reported < REPORT_SECONDS and total < size:
            return
        reported = now
        rate = total / max(now - started, .001)
        job.progress(min(1., total / max(size, 1)))
        # A growing log can pass the size it had when it was listed.
        job.status(f'Downloading {name} · {total / MIB:.2f} / {max(size, total) / MIB:.2f} MiB · {_speed(rate)} · '
                   f'{max(0, size - total) / max(rate, 1):.0f}s remaining · {remote.engine}')
    return report
