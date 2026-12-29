import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from armchair.adapters import evidence_files
from armchair.application.jobs import Cancelled
from armchair.application.status import analyze_folder
from tests.rebuild.evidence import damaged, flight_zip, log_line
from tests.rebuild.fakes import DirectJob, temporary_services
from tests.rebuild.recordings import recording_zip
from tests.spec import proves

SCRIPT = b'set_payload(-1)\n'


class FolderAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.services = self.enterContext(temporary_services())
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def write(self, files):
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data.encode() if isinstance(data, str) else data)

    def analyze(self, job=None, **options):
        status = analyze_folder(self.services.adapters, self.root, job or DirectJob(), **options)
        self.report = status.diagnostic_report
        self.warnings, self.coverage = ' '.join(self.report.warnings), ' '.join(self.report.coverage)
        return status

    @proves('STA-01')
    def test_subfolders_are_read_duplicates_count_once_and_gaps_are_listed(self):
        self.write({'log_history.txt': log_line(), 'copy/log_history.txt': log_line(),
                    'cell/deep/flight.zip': flight_zip(),
                    'broken.zip': b'not a zip', 'notes.txt': 'ignored',
                    'node_modules/log_history.txt': log_line('C153A0')})
        self.analyze()
        incident, = self.report.incidents
        self.assertEqual((incident.codes, incident.flight_names), (['C157A0'], ['flight.zip']))
        self.assertIn('Duplicate file content omitted: ', self.coverage)
        self.assertIn('broken.zip: could not analyze', self.warnings)
        self.assertIn('500 candidate files, 512 MiB', self.coverage)
        self.assertIn('40 recordings', self.coverage)
        self.assertNotIn('node_modules', ' '.join(self.report.sources))

    @proves('STA-01')
    def test_overlapping_logs_in_different_folders_count_each_event_once(self):
        older, newer = log_line(), log_line('C153A0:6', '9102s', '2026-04-01 14:30:00')
        self.write({'january/log_history.txt': older, 'june/log_history.txt': older + newer})
        self.analyze()
        self.assertEqual([incident.codes for incident in self.report.incidents], [['C157A0'], ['C153A0']])

    @proves('STA-01')
    def test_a_damaged_recording_does_not_stop_the_analysis(self):
        self.write({'damaged.zip': damaged(flight_zip()), 'log_history.txt': log_line()})
        self.analyze()
        self.assertEqual(len(self.report.incidents), 1)
        self.assertIn('damaged.zip: could not analyze', self.warnings)

    @proves('STA-01')
    def test_a_zip_without_recorded_motion_is_listed(self):
        content = io.BytesIO()
        with zipfile.ZipFile(content, 'w') as archive:
            archive.writestr('programs/demo.script', SCRIPT)
        self.write({'robot_configuration.zip': content.getvalue(), 'log_history.txt': log_line()})
        self.analyze()
        self.assertIn('No recorded motion inside, so not analysed: robot_configuration.zip.', self.coverage)

    @proves('STA-01')
    def test_every_limit_that_is_reached_is_stated(self):
        self.write({'log_history.txt': log_line(), **{f'flight-{index}.zip': flight_zip(rows=((100, 0), (101, index)))
                                                      for index in range(3)}})
        for limit, value, text in (
                ('MAX_FLIGHTS', 2, 'flight-2.zip: 2-recording analysis limit reached; omitted.'),
                ('MAX_FILES', 3, 'Discovery capped at 3 candidate files'),
                ('MAX_SCAN_ENTRIES', 3, 'Discovery stopped after 3'),
                ('MAX_ANALYSIS_BYTES', 1, 'memory budget exceeded'), ('MAX_TOTAL_BYTES', 400, 'input budget; omitted'),
                ('MAX_LOG_BYTES', 5, 'log_history.txt: exceeds the per-file size bound')):
            with self.subTest(limit), patch.object(evidence_files, limit, value):
                self.analyze()
                self.assertIn(text, self.warnings)
        with patch.object(evidence_files, 'MAX_FILES', 4), patch.object(evidence_files, 'MAX_FLIGHTS', 3):
            self.analyze()
            self.assertNotRegex(self.warnings, 'capped|limit')

    @proves('STA-01', 'STA-03')
    def test_a_partial_collection_keeps_its_identity_and_stays_partial(self):
        self.write({'logs/log_history.txt': log_line(), 'flights/flight.zip': flight_zip(),
                    'diagnostic_manifest.json': json.dumps(
            {'status': 'partial', 'serial': '123', 'robot_id': 'robot-0a1b',
             'warnings': ['Rotated log not available']})})
        status = self.analyze()
        self.assertIn('Rotated log not available', self.warnings)
        self.assertIn('Robot collection was incomplete', self.warnings)
        self.assertIn(('Robot serial', '123'), status.robot_details)
        self.assertNotEqual(status.overall_status, 'Separate robot datasets', 'files of one collection are one robot')
        self.assertEqual(len(self.report.incidents), 1)
        self.write({'diagnostic_manifest.json': '[]'})
        self.analyze()
        self.assertIn('Collection manifest could not be read', self.warnings)

    @proves('STA-04')
    def test_the_recorded_time_zone_of_a_robot_summary_and_the_verified_offset(self):
        self.write({'log_history.txt': log_line(), 'flight.zip': flight_zip(
            'Incident Time: Wed Apr 01 12:00:00 CEST 2026\n')})
        for offset, incidents in (('', 2), ('+02:00', 1), ('+00:00', 2)):
            self.analyze(log_utc_offset=offset)
            self.assertEqual(len(self.report.incidents), incidents)
        with self.assertRaisesRegex(ValueError, 'Log UTC offset'):
            self.analyze(log_utc_offset='2h')

    @proves('STA-07')
    def test_the_program_saved_in_a_recording_is_checked(self):
        saved = {'summary.log': 'Incident Time: 2026-04-01 12:00:00\nCurrent Program Name: demo\n',
                 'programs/demo.script': SCRIPT}
        self.write({'log_history.txt': log_line(), 'flight.zip': recording_zip(
            ('Timestamp [s]', 'Actual velocity j0 [rad/s]'), ((100, 0), (101, 1)), saved)})
        status = self.analyze()
        check, = self.report.program_checks
        self.assertEqual((check['program'], check['recording']), ('demo', 'flight.zip'))
        self.assertEqual([(found['id'], found['severity'], found['location']) for found in check['findings']],
                         [('P-01', 'High', 'Script line 1')])
        self.assertEqual(status.health.program_checks, [check])
        self.assertEqual(status.health.hot_spots[0].location, 'demo')

    @proves('STA-06')
    def test_unknown_codes_are_kept_and_information_is_not_a_fault(self):
        self.write({'log_history.txt': ''.join(map(log_line, ('C204A1:6', 'C0A0:0', 'C100A0:6', 'C101A0:6')))})
        status = self.analyze()
        incident, = self.report.incidents
        self.assertEqual((incident.codes, incident.joints), (['C204A1'], ['Unknown']))
        finding, = status.health.findings
        self.assertEqual((finding.category, finding.severity, finding.info),
                         ('Uninterpreted controller codes', 'Info', None))

    @proves('STA-05')
    def test_controller_signals_and_an_empty_folder_are_no_joint_verdict(self):
        self.assertEqual(self.analyze().overall_status, 'Insufficient evidence')
        self.assertIn('No log_history.txt', self.warnings)
        self.write({'log_history.txt': ''.join(map(log_line, ('C171A1:6', 'C150A0:6', 'C152A0:6')))})
        status = self.analyze()
        incident, = self.report.incidents
        self.assertEqual((incident.joints, incident.joint_codes, status.overall_status),
                         (['Controller'], {}, 'Controller review required'))
        self.assertNotIn('Attention required', {joint.status for joint in status.joints})

    def test_cancelling_stops_the_analysis(self):
        self.write({'log_history.txt': log_line(), 'flight.zip': flight_zip()})
        with self.assertRaises(Cancelled):
            self.analyze(DirectJob(cancel_when=lambda text: 'flight.zip' in text))
        self.root = self.root / 'missing'
        with self.assertRaisesRegex(ValueError, 'Choose a directory'):
            self.analyze()


if __name__ == '__main__':
    unittest.main()
