"""Small recordings for tests: a report in memory, and the ZIP a controller would write."""
import csv
import io
from pathlib import Path
import zipfile

import numpy as np

from armchair.domain.recording import TELEMETRY_MEMBER, FlightReport

SUPPLIED = sorted((Path(__file__).resolve().parents[2] / 'assets' / 'flightreports').glob('recording*.zip'))


def flight(name='example.csv', offset=0.):
    """Five samples at 100 Hz from controller time 10 s, all six joints, UR10e, no installation."""
    times = np.array([10., 10.01, 10.02, 10.03, 10.04])
    columns = {}
    for joint in range(6):
        columns[f'Actual position j{joint} [rad]'] = np.linspace(0., .01, 5) + offset
        columns[f'Target position j{joint} [rad]'] = np.linspace(0., .01, 5)
        columns[f'Actual velocity j{joint} [rad/s]'] = np.arange(5.)
        columns[f'Actual current j{joint} [A]'] = np.arange(5.) / 10
        columns[f'Target moment j{joint} [Nm]'] = np.arange(5.) + joint * 10
        columns[f'Temperature j{joint} [C]'] = np.full(5, 35. + joint)
        columns[f'Voltage j{joint} [V]'] = np.full(5, 48.)
        columns[f'Control mode j{joint}'] = np.array([1., 1., 2., 2., 2.])
    return FlightReport(Path('/tmp') / name, name, {}, times, times - times[0], columns, model='UR10e',
                        break_before=np.zeros(5, dtype=bool))


def recording_zip(headers=('Timestamp [s]', 'Actual position j0 [rad]'), rows=((1, .1), (1.002, .2)), context=None):
    """The bytes of a flight-report ZIP with this telemetry and these other members."""
    text, content = io.StringIO(), io.BytesIO()
    writer = csv.writer(text)
    writer.writerow(headers)
    writer.writerows(rows)
    with zipfile.ZipFile(content, 'w') as archive:
        for name, data in ((TELEMETRY_MEMBER, text.getvalue()), *(context or {}).items()):
            member = zipfile.ZipInfo(name)  # a fixed date, so equal recordings are equal bytes
            member.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(member, data)
    return content.getvalue()
