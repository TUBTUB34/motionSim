import csv
import gzip
import io
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from armchair.adapters.recordings import discover_recordings, load_recording
from armchair.domain.recording import MAX_SAMPLES, MAX_TELEMETRY_BYTES, TELEMETRY_MEMBER
from armchair.domain.recording_stats import joint_statistics, protective_stops, state_changes
from armchair.domain.recording_text import charted_reading, details, joint_values, recorded_events, stop_evidence
from tests.rebuild.recordings import SUPPLIED, flight, recording_zip
from tests.spec import proves

PROGRAM = 'files/polyscope.in.memory.program.script'
# The robot hangs at base 270°, tilt 45°.
GRAVITY = 'def cell():\n  set_gravity([-6.943788591251896, 1.2755532708348815E-15, 6.943788591251898])\nend\n'
INSTALLATION = b'''<Installation><Features><CameraView><worldTransform><WorldtoMarshal baseAngle="0.3" tiltAngle="1.2"/>
</worldTransform></CameraView></Features></Installation>'''


class RecordingFileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def load(self, headers, rows, context=None, name='flight.zip'):
        path = self.folder / name
        path.write_bytes(recording_zip(headers, rows, context))
        return load_recording(path)

    def mounted(self, name, **context):
        return self.load(['Timestamp [s]', 'Actual position j0 [rad]'], [[1, 0], [1.002, 0]], context, name)

    @proves('FLT-02', 'FLT-09')
    def test_context_and_model_come_from_the_archive(self):
        report = self.load(['Timestamp [s]', 'Actual position j1 [rad]', 'Target position j1 [rad]'],
                           [[10, -1.2, -1.3], [10.002, -1.1, -1.2]], {
            'summary.log': 'Serial number: 123\nCurrent Program Name: Dough\n',
            'metadata.json': '{"reportId":"report-1"}',
            PROGRAM: 'movej([0,0,0,0,0,0])',
            'files/urcontrol/urcontrol.conf': 'robot_type = 2 # UR10\na = [0,-.6127,-.57155,0,0,0]\n'
                                              'd = [.1807,0,0,.17415,.11985,.11655]\n'})
        np.testing.assert_allclose(report.timestamps, [10, 10.002])
        np.testing.assert_allclose(report.series('position', 1, True), [-1.3, -1.2])
        self.assertEqual((report.model, report.script), ('UR10e', 'movej([0,0,0,0,0,0])'))
        self.assertEqual([report.metadata[key] for key in ('serial', 'program', 'report_id')],
                         ['123', 'Dough', 'report-1'])
        self.assertFalse(report.timestamps.flags.writeable)

    @proves('FLT-09')
    def test_newer_controllers_name_the_arm_in_the_file_name(self):
        ur30 = 'robot_type = 8 # UR30\na = [0.0, -0.637, -0.5037, 0.0, 0.0, 0.0]\nd = [0.2363, 0.0, 0.0, 0.201, 0.1593, 0.1543]\n'
        name = 'files/urcontrol/urcontrol.conf'
        self.assertEqual(self.mounted('ur30.zip', **{f'{name}.UR30': ur30}).model, 'UR30')
        several = self.mounted('several.zip', **{f'{name}.UR30': ur30, f'{name}.UR20': ur30})
        self.assertIsNone(several.model, 'which arm it was is unknown')

    @proves('FLT-09')
    def test_unknown_dimensions_are_not_guessed(self):
        report = self.mounted('unknown.zip', **{
            'files/urcontrol/urcontrol.conf': 'a = [0,-.6,-.5,0,0,0]\nd = [.1,0,0,.1,.1,.1]\n'})
        self.assertIsNone(report.model)
        self.assertTrue(any('model is unknown' in warning for warning in report.warnings))

    @proves('FLT-03', 'FLT-09')
    def test_the_current_installation_gives_the_mounting_and_a_bad_one_only_warns(self):
        context = {'summary.log': 'Current Installation Name: cell\n', 'files/default.installation': b'not xml',
                   'files/cell.installation': gzip.compress(INSTALLATION)}
        self.assertEqual(self.mounted('cell.zip', **context).installation.mounting, (.3, 1.2))
        broken = self.mounted('broken.zip', **{'files/default.installation': b'not xml'})
        self.assertIsNone(broken.installation)
        self.assertTrue(any('installation could not be read' in warning for warning in broken.warnings))
        self.assertIn('Mounting: not recorded; shown upright', details(broken))

    @proves('FLT-09')
    def test_set_gravity_gives_the_mounting_and_wins_a_disagreement_with_a_warning(self):
        hanging = (math.radians(270), math.radians(45))
        for name, saved, source, warned in (('alone', None, 'program set_gravity()', False),
                                            ('agrees', '[4.71238898, 0.78539816]', 'saved installation', False),
                                            ('disagrees', '[0, 0]', 'program set_gravity()', True)):
            with self.subTest(name):
                context = {PROGRAM: GRAVITY}
                if saved:
                    context['metadata.json'] = '{"installation": {"mounting": %s}}' % saved
                report = self.mounted(f'{name}.zip', **context)
                np.testing.assert_allclose(report.installation.mounting, hanging, atol=1e-7)
                self.assertEqual(report.installation.mounting_source, source)
                self.assertEqual(any('set_gravity' in warning for warning in report.warnings), warned)
        self.assertIsNone(self.mounted('plain.zip', **{PROGRAM: 'def cell():\nend\n'}).installation)

    @proves('FLT-03')
    def test_missing_and_malformed_values_stay_gaps(self):
        report = self.load(['Timestamp [s]', 'Actual current j0 [A]'], [[1, 2], [2, 'bad'], [3], [4, 'inf'], [5, 7]])
        np.testing.assert_equal(report.series('current', 0), [2, np.nan, np.nan, np.nan, 7])
        self.assertTrue(any('malformed records' in warning for warning in report.warnings))

    @proves('FLT-03')
    def test_bad_timestamps_are_reported_and_never_bridged(self):
        report = self.load(['Timestamp [s]', 'Actual current j0 [A]'], 
                           [[0, 1], ['nan', 8], [1, 2], [1, 10], [.5, 12], [2, 3]])
        np.testing.assert_equal(report.timestamps, [0, 1, 2])
        segments = [(part.start, part.stop) for part in report.valid_segments(report.series('current', 0))]
        self.assertEqual(segments, [(0, 1), (1, 2), (2, 3)])
        self.assertTrue(any('3 invalid or non-increasing' in warning for warning in report.warnings))

    @proves('FLT-03')
    def test_oversized_and_ambiguous_files_are_refused_with_the_limit(self):
        with self.assertRaisesRegex(ValueError, '250,000 sample limit'):
            self.load(['Timestamp [s]'], ([index] for index in range(MAX_SAMPLES + 1)))
        with self.assertRaisesRegex(ValueError, 'maximum 256'):
            self.load(['Timestamp [s]', *(f'c{index}' for index in range(256))], [])
        with self.assertRaisesRegex(ValueError, 'duplicate named columns'):
            self.load(['Timestamp [s]', 'Actual current j0 [A]', 'Actual current j0 [A]'], [[0, 1, 2]])
        self.assertNotIn('reserved', self.load(['Timestamp [s]', 'reserved', 'reserved'], [[0, 1, 2]]).columns)
        large = self.folder / 'large.csv'
        with large.open('wb') as stream:
            stream.truncate(MAX_TELEMETRY_BYTES + 1)  # sparse: takes no disk space
        with self.assertRaisesRegex(ValueError, '256 MiB'):
            load_recording(large)
        with patch('armchair.adapters.recordings.MAX_TELEMETRY_BYTES', 10), \
                self.assertRaisesRegex(ValueError, '256 MiB'):
            load_recording(self.packed('packed.zip'))

    def packed(self, name):
        path = self.folder / name
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr(TELEMETRY_MEMBER, 'Timestamp [s]\n0\n')
        return path

    @proves('FLT-01', 'FLT-02')
    def test_other_files_are_not_offered_and_say_why_they_cannot_be_opened(self):
        recording = self.packed('recording.zip')
        with zipfile.ZipFile(self.folder / 'config.zip', 'w') as archive:
            archive.writestr('summary.log', 'configuration')
        (self.folder / 'psm.ura').write_text('stats')
        (self.folder / 'bad.zip').write_text('not a zip')
        self.assertEqual(discover_recordings(self.folder), [recording])
        for name, reason in (('config.zip', 'no files/realtimedata'), ('psm.ura', 'program statistics'),
                             ('bad.zip', 'Cannot read')):
            with self.subTest(name), self.assertRaisesRegex(ValueError, reason):
                load_recording(self.folder / name)
        for headers, rows, reason in ((['Timestamp [s]'], [], 'no valid'), (['time'], [[0]], 'Timestamp')):
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                self.load(headers, rows)

    @proves('FLT-04')
    def test_acceleration_is_derived_from_velocity_within_a_segment_only(self):
        report = self.load(['Timestamp [s]', 'Actual velocity j0 [rad/s]'],
                           [[0, 0], [1, 2], [2, ''], [3, 90], [4, 94], [20, 1000], [21, 1006], [22, 1012]])
        np.testing.assert_equal(report.series('acceleration', 0), [2, 2, np.nan, 4, 4, 6, 6, 6])
        self.assertTrue(np.isnan(report.series('acceleration', 0, target=True)).all())
        self.assertIn('Actual (derived dV/dt): 2 rad/s²', charted_reading(report, 0, [0], 'Acceleration'))
        single = self.load(['Timestamp [s]', 'Actual velocity j0 [rad/s]'], [[2, 8]], name='single.zip')
        self.assertTrue(np.isnan(single.series('acceleration', 0)).all())

    @proves('FLT-04')
    def test_recorded_acceleration_and_current_window_are_used_as_recorded(self):
        report = self.load(['Timestamp [s]', 'Actual acceleration j0 [rad/s^2]', 'Actual velocity j0 [rad/s]',
                            'Current upper j0 [A]', 'Current lower j0 [A]'], [[0, 3, 100, 8, -8], [1, 4, 200, 9, -9]])
        np.testing.assert_equal(report.series('acceleration', 0), [3, 4])
        np.testing.assert_equal(report.series('current_upper', 0), [8, 9])
        self.assertFalse(any('derived' in warning or 'envelopes' in warning for warning in report.warnings))
        self.assertIn('Actual: 3 rad/s²', charted_reading(report, 0, [0], 'Acceleration'))


class MeasurementTests(unittest.TestCase):
    @proves('FLT-04')
    def test_torque_keeps_its_source_and_is_never_estimated_from_current(self):
        report = flight()
        self.assertTrue(np.isnan(report.series('torque', 1)).all())
        self.assertIn('Actual: unavailable, Target: 10 Nm', charted_reading(report, 0, [1], 'Torque'))
        report.columns['Actual torque j1 [Nm]'] = np.full(5, -3.)
        self.assertIn('Actual: -3 Nm, Target: 10 Nm', charted_reading(report, 0, [1], 'Torque'))
        report.columns['Actual current as torque j2 [Nm]'] = np.full(5, 7.)
        self.assertIn('Actual (controller current as torque): 7 Nm', charted_reading(report, 0, [2], 'Torque'))

    @proves('FLT-04')
    def test_all_readings_name_units_and_what_was_not_recorded(self):
        report = flight()
        del report.columns['Voltage j1 [V]']
        self.assertEqual(charted_reading(report, 2, [1], 'All readings').splitlines()[1:], [
            'Position — Actual: 0.005 rad, Target: 0.005 rad', 'Velocity — Actual: 2 rad/s, Target: unavailable',
            'Acceleration — Actual (derived dV/dt): 100 rad/s², Target: unavailable',
            'Current — Actual: 0.2 A, Target: unavailable',
            'Torque — Actual: unavailable, Target: 12 Nm', 'Temperature — Actual: 36 °C',
            'Voltage — Actual: unavailable',
            'Control Mode — Actual: 2 code'])

    @proves('FLT-05')
    def test_a_comparison_reads_every_chosen_joint(self):
        reading = charted_reading(flight(), 2, [0, 5], 'Torque', comparing=True, series='Target')
        self.assertEqual(reading.splitlines(),
                         ['Charted reading at this sample · Target', 'Base — 2 Nm', 'Wrist 3 — 52 Nm'])
        self.assertIn('Derived: 100 rad/s²',
                      charted_reading(flight(), 2, [0], 'Acceleration', comparing=True, series='Actual'))

    @proves('FLT-06')
    def test_joint_values_in_radians_and_degrees(self):
        self.assertEqual(joint_values(flight(), 4)[0], ('0.01', '0.01', '4', '0.4'))
        self.assertEqual(joint_values(flight(), 4, degrees=True)[0], ('0.573', '0.573', '229.2', '0.4'))
        report = flight()
        del report.columns['Actual current j0 [A]']
        self.assertEqual(joint_values(report, 0)[0][3], '—')

    @proves('FLT-07')
    def test_stops_are_listed_first_with_what_was_recorded_around_them(self):
        report = flight()
        report.columns['Safety mode'] = np.array([1., 1., 3., 3., 1.])
        report.columns['Robot mode'] = np.array([7., 7., 7., 5., 5.])
        self.assertEqual([event[1] for event in recorded_events(report)],
                         ['Protective stop · 0.020 s', 'Robot mode → Idle · 0.030 s', 'Safety mode → Normal · 0.040 s'])
        evidence = stop_evidence(report, .02)
        for part in ('at 0.020 s (controller time 10.020 s)', 'Highest current within ±0.25 s', '0.4 A at 0.040 s',
                     'do not establish its cause'):
            self.assertIn(part, evidence)

    @proves('FLT-07')
    def test_a_stop_ends_where_records_are_missing(self):
        report = flight()
        report.columns['Safety mode'] = np.full(5, 3.)
        self.assertEqual(len(protective_stops(report)), 1)
        report.break_before[2] = True
        self.assertEqual(len(protective_stops(report)), 2)


@unittest.skipUnless(SUPPLIED, 'the supplied recordings are not in this checkout')
class SuppliedRecordingTests(unittest.TestCase):
    @proves('FLT-02', 'FLT-04')
    def test_values_equal_the_source_file(self):
        for path in SUPPLIED:
            with self.subTest(path.name):
                report = load_recording(path)
                self.assertEqual((report.sample_count, report.model, report.metadata['program']),
                                 (15_000, 'UR10e', 'App_DoughFactory'))
                self.assertAlmostEqual(report.duration, 29.998, places=6)
                self.assertEqual(len(joint_statistics(report)), 6)
                self.assertTrue(state_changes(report))
                with zipfile.ZipFile(path) as archive, io.TextIOWrapper(archive.open(TELEMETRY_MEMBER)) as stream:
                    for index, row in enumerate(csv.DictReader(stream)):
                        for joint in range(6) if index in (0, 7499, 14999) else ():
                            self.assertEqual(report.series('position', joint)[index],
                                             float(row[f'Actual position j{joint} [rad]']))
                            self.assertEqual(report.series('torque', joint, True)[index],
                                             float(row[f'Target moment j{joint} [Nm]']))
