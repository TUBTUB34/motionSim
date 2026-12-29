"""Small evidence for Robot Status tests: log events, recordings and folders that hold them."""
import io
from pathlib import Path
import zipfile

import numpy as np

from armchair.domain.incidents import Incident
from armchair.domain.recording import TELEMETRY_MEMBER, FlightReport
from armchair.domain.log_events import LogData
from tests.rebuild.recordings import recording_zip

NOON = '2026-04-01 12:00:00'
MOTION = {'Actual velocity j0 [rad/s]': [0, 1, 2, 0, 0], 'Target velocity j0 [rad/s]': [0, 1, 3, 0, 0],
          'Actual current j0 [A]': [1, 1, 5, 1, 1], 'Current lower j0 [A]': [-3] * 5, 'Current upper j0 [A]': [3] * 5}


def event(code='C157A0', time=NOON, joint='Base', **extra):
    return dict(time=time, date=time[:10], code=code, family=code.split('A')[0], joint=joint, session='log:1',
                uptime='102s',
                message='', description='', category='', source_path='/evidence/log_history.txt', source_line=5) | extra


def log(*events, **metadata):
    return LogData('log', list(events), 0, metadata, {})


def recording(name='flight.zip', columns=None, times=(100, 101, 102, 103, 104), script='', **metadata):
    """Five seconds of the base joint. Its current leaves the recorded bounds once, at 102 s."""
    times = np.array(times, dtype=float)
    columns = {key: np.array(values, dtype=float) for key, values in (MOTION if columns is None else columns).items()}
    return FlightReport(Path('/evidence') / name, name, {'incident_time': NOON, **metadata}, times, times - times[0],
                        columns, script=script,
                        break_before=np.zeros(len(times), dtype=bool))


def burst(number, code, day, joint=None, **extra):
    """One logged incident of 2026 at 10:00, as the review would return it."""
    return Incident(id=f'INC-{number:03d}', time=f'2026-{day} 10:00:00', codes=[code], joints=[joint or 'Unknown'],
                    joint_codes={joint: [code]} if joint else {}, **extra)


def log_line(code='C157A0:6', uptime='102s', time=NOON):
    return f'3.5 :: {uptime} :: {time} :: 110 :: {code} :: Controller evidence\n'


def flight_zip(summary=f'Incident Time: {NOON}\n', rows=((100, 0), (101, 1))):
    return recording_zip(('Timestamp [s]', 'Actual velocity j0 [rad/s]'), rows, {'summary.log': summary})


def damaged(archive):
    """A ZIP that opens normally, but whose compressed telemetry cannot be unpacked."""
    with zipfile.ZipFile(io.BytesIO(archive)) as opened:
        info = opened.getinfo(TELEMETRY_MEMBER)
    start = info.header_offset + 30 + len(info.filename)
    return archive[:start] + b'\xff' * info.compress_size + archive[start + info.compress_size:]
