"""Temporary: recordings read, chart, print and download as in the old app. Removed with motionstudio/."""
import dataclasses
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from matplotlib.figure import Figure
import numpy as np

from armchair.adapters.files import atomic_file
from armchair.adapters.pdf.flight import export_flight_pdf
from armchair.adapters.recordings import discover_recordings, load_recording, validate_recording
from armchair.application.flights import FlightRetrieval, discover_library
from armchair.application.ports import FLIGHT_FOLDER, Credentials
from armchair.desktop.charts.flight import FlightCharts
from armchair.domain import recording_stats
from armchair.domain.playback import sample_at, script_line_at
from motionstudio.core.playback import sample_at as old_sample_at
from motionstudio.flight import charts as old_charts, data as old_data, pdf as old_pdf
from motionstudio.flight import stats as old_stats, transfer as old_transfer
from tests.rebuild.fakes import DirectJob, FakeRemote, FakeRobotFiles
from tests.rebuild.recordings import SUPPLIED, recording_zip
from tests.spec import proves
from tests.test_flight_transfer import Remote

try:
    import pymupdf  # only the tests need it
except ImportError:
    pymupdf = None


def plain(value):
    """Dataclasses, tuples and arrays as nested lists that compare by value, NaN included."""
    if dataclasses.is_dataclass(value):
        value = dataclasses.astuple(value)
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return repr(np.asarray(value).tolist())


@unittest.skipUnless(SUPPLIED, 'the supplied recordings are not in this checkout')
class RecordingParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs = [(load_recording(path), old_data.load_flight(path)) for path in SUPPLIED]

    @proves('FLT-01', 'FLT-02', 'FLT-04', 'FLT-09')
    def test_the_same_files_and_values(self):
        folder = SUPPLIED[0].parent
        self.assertEqual(discover_recordings(folder), old_data.discover_flights(folder))
        for new, old in self.pairs:
            with self.subTest(new.name):
                for name in ('name', 'metadata', 'warnings', 'model', 'script'):
                    self.assertEqual(getattr(new, name), getattr(old, name), name)
                self.assertEqual(plain(new.installation), plain(old.installation))
                self.assertEqual(list(new.columns), list(old.columns))
                for header, values in old.columns.items():
                    np.testing.assert_array_equal(new.columns[header], values, header)
                for joint in range(6):
                    np.testing.assert_array_equal(new.series('acceleration', joint), old.series('acceleration', joint))

    @proves('FLT-07', 'FLT-08')
    def test_the_same_statistics_stops_and_motion(self):
        for new, old in self.pairs:
            with self.subTest(new.name):
                for name in ('joint_statistics', 'state_changes', 'protective_stops', 'recording_overview'):
                    self.assertEqual(plain(getattr(recording_stats, name)(new)),
                                     plain(getattr(old_stats, name)(old)), name)
                for elapsed in np.linspace(0, new.duration, 97):
                    self.assertEqual(plain(sample_at(new, elapsed)), plain(old_sample_at(old, elapsed)))
                    self.assertEqual(script_line_at(new, elapsed),
                                     old_charts.script_line_at(old, old.timestamps[0] + elapsed))

    @proves('FLT-04', 'FLT-05', 'FLT-06')
    def test_the_same_charts(self):
        views = (dict(), dict(focus='Torque', joint=4), dict(focus='Position', state_band='Safety mode', degrees=True),
                 dict(focus='Current', compare_joints=(0, 2, 5), x_reference='Elapsed time'),
                 dict(focus='Velocity', compare_joints=range(6), series='Target', separate_joints=True,
                      shared_scale=True))
        new, old = self.pairs[0]
        for view in views:
            with self.subTest(view):
                pictures = []
                for module, report in ((FlightCharts, new), (old_charts.FlightCharts, old)):
                    charts = module(Figure(figsize=(9, 7)))
                    charts.draw(report, **view)
                    pictures.append((
                        [plain([axis.get_title(loc='left'), axis.get_xlabel(), axis.get_xlim(), axis.get_ylim()])
                         for axis in charts.axes],
                        [plain([line.get_label(), line.get_color(), line.get_linestyle(), line.get_drawstyle(),
                                line.get_xydata()]) for axis in charts.axes for line in axis.lines[:-1]],
                        [text.get_text() for axis in charts.axes for text in axis.texts],
                        [tuple(chip) for chip in charts.legend]))
                self.assertEqual(*pictures)

    @proves('FLT-11')
    def test_the_same_pdf_text(self):
        if pymupdf is None:
            self.skipTest('PyMuPDF is needed to read the PDF')
        folder = Path(self.enterContext(TemporaryDirectory()))
        new, old = self.pairs[0]
        export_flight_pdf(new, folder / 'new.pdf', DirectJob())
        old_pdf.export_flight_pdf(old, folder / 'old.pdf')
        texts = []
        for name in ('new.pdf', 'old.pdf'):
            with pymupdf.open(folder / name) as document:
                texts.append([re.sub(r'Generated [^\n]*', '', page.get_text()) for page in document])
        self.assertEqual(*texts)


class RetrievalParityTests(unittest.TestCase):
    @proves('FLT-13', 'FLT-14', 'NFR-14')
    def test_both_apps_write_and_recognise_the_same_library(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        files = {'recording one.zip': recording_zip(), 'recording2.zip': recording_zip(rows=((1, .5), (1.002, .6)))}
        old_remote = Remote()
        old_remote.files = files
        worker = old_transfer.FlightTransfer(
            old_transfer.SshConnection('192.0.2.1', 'root', 'secret'), library=folder / 'old',
            client_factory=old_remote.factory, trust_path=folder / 'known_hosts')
        worker.start()
        self.addCleanup(worker.close)

        def finished():
            while (event := worker.events.get(timeout=20))[0] != 'finished':
                self.assertNotEqual(event[0], 'error', event)
            return event[1]
        for request in (worker.refresh, worker.download):
            request()
            self.assertEqual(finished()['failed'], 0)
        manifest = json.loads(next((folder / 'old').rglob('manifest.json')).read_text())
        remote = FakeRemote(serial='12345\n', fingerprint=manifest['fingerprint'])
        for name, data in files.items():
            remote.write(f'{FLIGHT_FOLDER}/{name}', data, mtime=old_remote.mtime)

        def retrieve(library):
            retrieval = FlightRetrieval(FakeRobotFiles(remote), Credentials('192.0.2.1', 'root', 'secret'), library,
                                        prepare=lambda path: path.mkdir(exist_ok=True), validate=validate_recording,
                                        atomic_file=atomic_file)
            retrieval.refresh(DirectJob())
            retrieval.download(DirectJob())
            return retrieval

        def content(library):
            return {str(path.relative_to(library)): path.read_bytes() for path in library.rglob('*') if path.is_file()}
        self.assertTrue(all(entry.downloaded for entry in retrieve(folder / 'old').entries))
        self.assertEqual(remote.downloads, [])  # the old app's library needs nothing
        self.assertEqual(retrieve(folder / 'new').completed, 2)
        self.assertEqual(len(content(folder / 'new')), 3)
        self.assertEqual(content(folder / 'new'), content(folder / 'old'))
        self.assertEqual([path.name for path in discover_library(folder / 'new')],
                         [path.name for path in old_transfer.discover_library(folder / 'new')])
