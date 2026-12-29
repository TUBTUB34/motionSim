"""A live recording: a temporary CSV while it runs, a flight-report ZIP once saved (contract NFR-14)."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import zipfile

from armchair import APP_NAME
from armchair.adapters.files import atomic_file
from armchair.domain.live_channels import CLOCK_RESTART, HEADERS
from armchair.domain.recording import MAX_SAMPLES, MAX_TELEMETRY_BYTES, TELEMETRY_MEMBER

REPORT_TYPE = f'{APP_NAME} live recording'


class RecordingFile:
    """Samples go straight to disk, so memory use does not grow with length."""

    def __init__(self, available):
        self.columns = [index for index in range(len(HEADERS)) if available[index]]
        self.started_at = datetime.now().astimezone()
        self.samples = 0
        self.first = self.last = None
        self.active = True
        self.saved = False
        self.stop_reason = ''
        self._stream = tempfile.NamedTemporaryFile('w', prefix='ur-live-', suffix='.csv', newline='',
                                                   encoding='utf-8', delete=False)
        self.path = Path(self._stream.name)
        self._bytes = self._stream.write(','.join(HEADERS[index] for index in self.columns) + '\r\n')

    @property
    def duration(self):
        return 0. if self.first is None else self.last - self.first

    def write(self, row):
        """Add one sample. What ends the recording is its ``stop_reason``; the live stream goes on."""
        timestamp = float(row[0])
        if self.last is not None and timestamp <= self.last:
            if timestamp < self.last - CLOCK_RESTART:
                self.stop('Recording stopped: the robot restarted and its clock began again. Save this recording, '
                          'then start a new one.')
            return  # a repeated controller timestamp carries no new sample
        try:
            # Full timestamp precision; seven significant digits for measurements.
            self._bytes += self._stream.write(
                repr(timestamp) + ''.join(',%.7g' % row[index] for index in self.columns[1:]) + '\r\n')
        except OSError as error:
            self.stop(_disk_problem(error))
            return
        if self.first is None:
            self.first = timestamp
        self.last = timestamp
        self.samples += 1
        if self.samples >= MAX_SAMPLES or self._bytes >= MAX_TELEMETRY_BYTES - 1024 * 1024:
            self.stop(f'Recording stopped at the flight-report size limit ({MAX_SAMPLES:,} samples / '
                      f'{MAX_TELEMETRY_BYTES // 1048576} MiB).')

    def stop(self, reason=''):
        if self.active:
            self.active = False
            self.stop_reason = reason
            try:
                self._stream.close()  # writes what is still buffered
            except OSError as error:
                self.stop_reason = reason or _disk_problem(error)

    def discard(self):
        self.stop()
        self.path.unlink(missing_ok=True)

    def save(self, job, destination, *, model=None, robot=None, notes='', installation=None):
        """Write the flight-report ZIP and return its path. The temporary CSV stays until ``discard``."""
        if self.active:
            raise ValueError('Stop the recording before saving it.')
        if not self.samples:
            raise ValueError('The recording has no samples to save.')
        destination, notes = Path(destination), notes.strip()
        with atomic_file(destination, check=job.check) as stream:
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(self.path, TELEMETRY_MEMBER)
                archive.writestr('metadata.json', json.dumps(
                    self._metadata(destination.stem, model, robot, notes, installation), indent=2))
                archive.writestr('summary.log', self._summary(model, robot, notes))
        self.saved = True
        return destination

    def _metadata(self, report_id, model, robot, notes, installation):
        rate = (self.samples - 1) / self.duration if self.duration > 0 else None
        metadata = {'reportId': report_id, 'reportType': REPORT_TYPE, 'application': APP_NAME, 'model': model,
                    'robotAddress': robot, 'recordedAt': self.started_at.isoformat(timespec='seconds'),
                    'samples': self.samples, 'durationSeconds': round(self.duration, 6),
                    'sampleRateHz': round(rate, 3) if rate else None, 'notes': notes}
        if installation is not None:
            # The robot's saved settings travel along, so playback shows the real mounting.
            metadata['installation'] = {'mounting': _values(installation.mounting), 'tcp': _values(installation.tcp),
                                        'payloadMass': installation.payload_mass,
                                        'payloadCog': _values(installation.payload_cog)}
        return metadata

    def _summary(self, model, robot, notes):
        lines = [f'== {APP_NAME} live recording ==', '',
                 f'Recording Time: {self.started_at.strftime("%a %b %d %H:%M:%S %Z %Y")}',
                 f'Robot address: {robot or "not recorded"}',
                 f'Robot model: {model or "not recorded"} (selected in {APP_NAME}; nominal geometry)',
                 f'Samples: {self.samples}', f'Duration [s]: {self.duration:.3f}']
        return '\n'.join(lines + (['', f'Notes: {notes}'] if notes else [])) + '\n'


def _disk_problem(error):
    return (f'Recording stopped: the temporary file could not be written ({error.strerror or error}). '
            'The last moments may be missing.')


def _values(vector):
    return list(vector) if vector else None
