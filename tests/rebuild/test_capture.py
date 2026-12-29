import errno
import json
from pathlib import Path
import tempfile
import tracemalloc
import unittest
from unittest.mock import Mock, patch
import zipfile

import numpy as np

from armchair.adapters import recording_file
from armchair.adapters.recording_file import REPORT_TYPE, RecordingFile
from armchair.adapters.recordings import load_recording
from armchair.application.capture import LiveCapture
from armchair.domain.installation import InstallationData
from armchair.domain.live_channels import HEADERS, TIMESTAMP
from armchair.domain.playback import sample_at
from armchair.domain.recording import TELEMETRY_MEMBER
from tests.rebuild.fakes import DirectJob
from tests.rebuild.mock_robot import sample
from tests.spec import proves


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(tempfile, 'tempdir', str(self.folder)))
        self.capture = LiveCapture(RecordingFile, window_seconds=1.)
        self.addCleanup(self.capture.discard_recording)

    def record(self, *samples):
        """A stopped recording of these samples; the first one only makes the stream live."""
        self.capture.add(samples[0])
        recording = self.capture.start_recording()
        for item in samples[1:]:
            self.capture.add(item)
        self.capture.stop_recording()
        return recording

    def save(self, recording, name='saved.zip', **details):
        return recording.save(DirectJob(), self.folder / name, **details)

    @proves('MON-06')
    def test_a_saved_recording_opens_as_a_flight_report(self):
        samples = [sample(tick, safety_mode=3 if tick >= 8 else 1) for tick in range(11)]
        recording = self.record(*samples, samples[-1])  # a repeated controller timestamp is not a new sample
        self.capture.add(sample(11))                     # nor is anything after Stop
        installation = InstallationData(tcp=(0., 0., .2, 0., 0., 0.), payload_mass=3.5, payload_cog=(0., 0., .05),
                                        mounting=(.5, 1.5708))
        report = load_recording(self.save(recording, model='UR10e', robot='192.0.2.9',
                                          notes='  Pick cycle after tuning ', installation=installation))
        self.assertEqual((report.sample_count, report.model), (10, 'UR10e'))
        keys = 'report_type', 'notes', 'robot_address', 'sample_rate_hz'
        self.assertEqual({key: report.metadata[key] for key in keys},
                         {'report_type': REPORT_TYPE, 'notes': 'Pick cycle after tuning', 'robot_address': '192.0.2.9',
                          'sample_rate_hz': '125'})
        self.assertEqual((report.installation.mounting, report.installation.tcp, report.installation.payload_mass),
                         ((.5, 1.5708), installation.tcp, 3.5))
        self.assertEqual(report.timestamps[0], 100.008)
        np.testing.assert_allclose(report.series('position', 2), [.2 + .01 * tick for tick in range(1, 11)], atol=1e-6)
        np.testing.assert_allclose(report.series('current', 5), 6.)
        np.testing.assert_allclose([report.series('torque', 0)[0], report.series('torque', 0, True)[0]], [9.5, 10.])
        self.assertEqual(list(report.columns['Safety mode']), [1.] * 7 + [3.] * 3)
        self.assertEqual(report.columns['Digital outputs'][0], 1026)
        self.assertFalse([warning for warning in report.warnings
                          if any(word in warning for word in ('missing', 'malformed', 'unknown', 'gaps'))])
        motion = sample_at(report, 0.)
        self.assertEqual(motion.tcp_source, 'Recorded TCP')
        self.assertAlmostEqual(motion.tcp_pose[0], .301, places=6)

    @proves('MON-04', 'MON-06')
    def test_only_streamed_channels_are_recorded(self):
        missing = ('target_moment', 'actual_current_as_torque', 'payload_cog', 'script_control_line')
        path = self.save(self.record(*(sample(tick, missing=missing) for tick in range(3))), model='not a model')
        with zipfile.ZipFile(path) as archive:
            columns = archive.read(TELEMETRY_MEMBER).decode().splitlines()[0].split(',')
            self.assertIsNone(json.loads(archive.read('metadata.json'))['robotAddress'])
        self.assertTrue(set(columns) < set(HEADERS))
        self.assertFalse({'Target moment j0 [Nm]', 'Script control line', 'Main voltage [V]'} & set(columns))
        self.assertIn('Actual current j0 [A]', columns)
        self.assertFalse([name for name in HEADERS if 'acceleration' in name.lower() and 'Target' not in name])
        report = load_recording(path)
        self.assertIsNone(report.model)
        self.assertIsNone(report.installation)
        self.assertTrue(np.isnan(report.series('torque', 0, True)).all())

    @proves('MON-05')
    def test_samples_go_to_disk_and_not_to_memory(self):
        self.capture.add(sample(0))
        recording = self.capture.start_recording()
        self.assertEqual(recording.path.parent, self.folder)
        for tick in range(1, 1000):
            self.capture.add(sample(tick))
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        before = tracemalloc.get_traced_memory()[0]
        for tick in range(1000, 4000):
            self.capture.add(sample(tick))
        self.assertLess(tracemalloc.get_traced_memory()[0] - before, 50_000)  # 3,000 rows would take over 2 MB
        self.capture.stop_recording()
        self.assertEqual(len(recording.path.read_text().splitlines()), 1 + 3999)

    @proves('MON-07')
    def test_a_recording_stops_at_either_limit_and_can_be_saved(self):
        # The byte limit keeps 1 MiB in reserve; one header plus a few rows exceed the patched one.
        for name, limit in (('MAX_SAMPLES', 3), ('MAX_TELEMETRY_BYTES', 1024 * 1024 + 4000)):
            with self.subTest(name), patch.object(recording_file, name, limit):
                self.capture.add(sample(0))
                recording = self.capture.start_recording()
                for tick in range(1, 40):
                    self.capture.add(sample(tick))
                self.assertFalse(self.capture.is_recording)
                self.assertIn('size limit', recording.stop_reason)
                self.assertLess(recording.samples, 39)
                self.assertTrue(self.capture.has_unsaved)
                self.assertEqual(load_recording(self.save(recording, f'{name}.zip')).sample_count, recording.samples)
                self.capture.discard_recording()
        self.assertEqual((recording_file.MAX_SAMPLES, recording_file.MAX_TELEMETRY_BYTES), (250_000, 256 * 1024 * 1024))

    @proves('MON-07')
    def test_a_full_disk_stops_the_recording_and_not_the_live_view(self):
        full = OSError(errno.ENOSPC, 'No space left on device')
        for failing in ('write', 'close'):
            with self.subTest(failing):
                self.capture.add(sample(0))
                recording = self.capture.start_recording()
                self.capture.add(sample(1))
                stream = recording._stream
                self.addCleanup(stream.close)
                recording._stream = Mock(wraps=stream, **{f'{failing}.side_effect': full})
                self.capture.add(sample(2))
                self.capture.stop_recording()
                self.assertIn('No space left on device', recording.stop_reason)
                self.capture.add(sample(3))
                self.assertEqual(self.capture.snapshot(1., ())[TIMESTAMP][-1], 100.024)
                self.assertTrue(self.capture.has_unsaved)
                stream.close()
                self.capture.discard_recording()

    @proves('MON-08')
    def test_a_restarted_robot_ends_the_recording_and_clears_the_window(self):
        for tick in range(1000, 1010):
            self.capture.add(sample(tick))
        recording = self.capture.start_recording()
        self.capture.add(sample(1010))
        for tick in range(3):  # its uptime counts from the start again
            self.capture.add(sample(tick))
        self.assertFalse(self.capture.is_recording)
        self.assertIn('robot restarted', recording.stop_reason)
        self.assertEqual(recording.samples, 1)
        np.testing.assert_allclose(self.capture.snapshot(1., ())[TIMESTAMP], [100., 100.008, 100.016])
        self.assertAlmostEqual(self.capture.sample_rate(), 125., places=3)

    @proves('MON-09')
    def test_recording_needs_data_and_never_replaces_an_unsaved_one(self):
        with self.assertRaisesRegex(ValueError, 'No live data yet'):
            self.capture.start_recording()
        recording = self.record(sample(0), sample(1))
        with self.assertRaisesRegex(ValueError, 'Save or discard'):
            self.capture.start_recording()
        self.assertIs(self.capture.recording, recording)
        self.capture.discard_recording()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_running_or_empty_recording_is_not_saved(self):
        self.capture.add(sample(0))
        recording = self.capture.start_recording()
        self.assertIs(self.capture.start_recording(), recording)
        with self.assertRaisesRegex(ValueError, 'Stop the recording'):
            self.save(recording)
        self.capture.stop_recording()
        with self.assertRaisesRegex(ValueError, 'no samples'):
            self.save(recording)
        self.assertEqual(list(self.folder.iterdir()), [recording.path])

    @proves('MON-01')
    def test_the_window_rolls_in_time_order(self):
        for tick in range(300):  # more than twice around the ring
            self.capture.add(sample(tick))
        window = self.capture.snapshot(.5, ('Actual position j0 [rad]',))
        times = window[TIMESTAMP]
        self.assertTrue((np.diff(times) > 0).all())
        self.assertAlmostEqual(times[-1], 100. + 299 * .008)
        self.assertAlmostEqual(times[-1] - times[0], .5, delta=.009)
        self.assertAlmostEqual(window['Actual position j0 [rad]'][-1], 2.99)
        self.assertAlmostEqual(self.capture.sample_rate(), 125., delta=.01)
        self.capture.reset()
        self.assertEqual(len(self.capture.snapshot(10., ())[TIMESTAMP]), 0)
        self.assertIsNone(self.capture.sample_rate())
