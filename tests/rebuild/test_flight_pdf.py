from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from armchair.adapters.pdf.flight import export_flight_pdf
from armchair.application.jobs import Cancelled
from armchair.domain.recording import FlightReport
from armchair.domain.recording_stats import joint_statistics
from armchair.domain.recording_summary import findings, identity, program_facts
from tests.rebuild.fakes import DirectJob
from tests.spec import proves

try:
    import pymupdf  # only the tests need it
except ImportError:
    pymupdf = None


def recording():
    """Five seconds with one missing sample, no torque, temperature or voltage."""
    time = np.arange(5.)
    columns = {}
    for joint in range(6):
        columns[f'Actual position j{joint} [rad]'] = np.array([1., 2., np.nan, 3., 4.])
        columns[f'Actual velocity j{joint} [rad/s]'] = np.array([0., 1., np.nan, -2., 1.])
        columns[f'Actual current j{joint} [A]'] = np.array([3., 4., np.nan, 0., 0.])
    return FlightReport(Path('recording-test.zip'), 'recording-test.zip',
                        {'program': 'Actual program', 'serial': '12345'}, time + 7200., time, columns,
                        script='set_payload(2.5)\nset_tcp(p[0,0,0.2,0,0,0])\n')


class FlightPdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.folder / 'report.pdf'

    def pages(self, report):
        if pymupdf is None:
            self.skipTest('PyMuPDF is needed to read the PDF')
        export_flight_pdf(report, self.path, DirectJob())
        with pymupdf.open(self.path) as pdf:
            return [' '.join(page.get_text().split()) for page in pdf]

    @proves('FLT-11')
    def test_a_summary_statistics_six_joints_and_notes(self):
        self.assertEqual(export_flight_pdf(recording(), self.path, DirectJob()), self.path)
        content = self.path.read_bytes()
        self.assertTrue(content.startswith(b'%PDF-') and content.rstrip().endswith(b'%%EOF'))
        self.assertEqual(len(re.findall(rb'/Type\s*/Page\b', content)), 9)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    @proves('FLT-11', 'NFR-10')
    def test_measurements_in_degrees_without_a_verdict(self):
        pages = self.pages(recording())
        text = ' '.join(pages)
        for part in ('Flight Recording Report', 'What the recording shows', 'controller uptime 7200.000 s', '12345'):
            self.assertIn(part, pages[0])
        for number, page in enumerate(pages, 1):
            self.assertIn(f'Page {number} of 9', page)
            self.assertIn('Generated ', page)
        # 1 to 4 rad is 57.3 to 229.2 degrees: a range of 171.9.
        for part in ('Joint statistics', '57.3', '229.2', '171.9', 'derived from speed', 'Base · joint 0',
                     'Wrist 3 · joint 5', 'Position [°]', 'Speed [°/s]', 'Elapsed time [s]',
                     'converted from the recorded radians to degrees',
                     'No limit is applied', 'Program context',
                     '1 call statement; first at script line 1: set_payload(2.5)',
                     # stated, never zero
                     'Not recorded in this file: Peak torque, Highest temperature, Lowest voltage'):
            self.assertIn(part, text)
        for absent in ('Compliance', 'Overall result', 'Checklist', 'collision detected'):
            self.assertNotIn(absent, text)

    @proves('FLT-11')
    def test_a_live_recording_has_no_empty_sections(self):
        report = recording()
        report.script, report.metadata = '', {'report_type': 'Motion Studio live recording', 'notes': 'After retune'}
        self.assertEqual([label for label, _value in identity(report)],
                         ['Recording', 'Recording type', 'Recording length', 'Time axis', 'Notes'])
        text = ' '.join(self.pages(report))
        self.assertIn('After retune', text)
        for absent in ('Program context', 'Incident time', 'Payload', 'URCap'):
            self.assertNotIn(absent, text)

    @proves('FLT-11')
    def test_joints_without_a_channel_are_named_instead_of_charted(self):
        time = np.array([0., .002])
        pages = self.pages(FlightReport(Path('minimal.csv'), 'minimal.csv', {}, time + 1., time,
                                        {'Actual position j0 [rad]': np.array([.1, .2])}))
        self.assertEqual(len(pages), 4)
        self.assertIn('Not recorded for this joint: speed, acceleration, current, torque', pages[2])
        self.assertIn('No channel is recorded for Shoulder, Elbow, Wrist 1, Wrist 2, Wrist 3', pages[3])

    @proves('FLT-11')
    def test_findings_state_stops_and_peaks_without_naming_a_cause(self):
        report = recording()
        report.columns['Safety mode'] = np.array([1., 1., 1., 3., 3.])
        report.columns['Speed scaling'] = np.array([1., 1., 1., 0., 0.])
        found = findings(report, joint_statistics(report))
        for line in ('A protective stop is recorded from 3.00 s to the end of the recording.',
                     'Safety mode: Normal at the start → Protective stop at 3.00 s.',
                     'Highest joint speed: Base, −114.6 °/s at 3.00 s.',
                     'Highest joint current: Base, 4.00 A at 1.00 s.', 'Lowest speed scaling: 0 % at 3.00 s.'):
            self.assertIn(line, found)
        self.assertFalse(any(word in ' '.join(found).lower() for word in ('collision', 'fault', 'limit', 'exceed')))
        del report.columns['Safety mode']
        self.assertIn('Safety mode is not recorded, so protective stops cannot be identified from this file.',
                      findings(report, joint_statistics(report)))

    @proves('FLT-11')
    def test_program_calls_in_strings_and_comments_do_not_count(self):
        facts = program_facts('# movel(p[0,0,0,0,0,0])\n$ 25 "movel(p[0,0,0,0,0,0])"\n'
                              'movel(p[0,0,0,0,0,0], a=1.2, r=0.1)\n'
                              'optimovej(get_inverse_kin(target), a=0.2)\n'
                              'set_target_payload(3.6, [0,0,0.1], [1,1,1,0,0,0])\n'
                              ' # Source: UR Connect, 2.3.8, Universal Robots\n')
        self.assertEqual([line for line, *_ in facts.named('movel')], [3])
        self.assertEqual(len(facts.named('set_target_payload')), 1)
        self.assertEqual(facts.urcaps[0][0], 6)

    @proves('FLT-11', 'NFR-05')
    def test_a_failed_or_cancelled_export_keeps_the_existing_file(self):
        self.path.write_bytes(b'previous report')
        with patch('armchair.adapters.pdf.flight._summary_page', side_effect=RuntimeError('export failed')), \
                self.assertRaisesRegex(RuntimeError, 'export failed'):
            export_flight_pdf(recording(), self.path, DirectJob())
        job = DirectJob()
        job.cancel()
        with self.assertRaises(Cancelled):
            export_flight_pdf(recording(), self.path, job)
        self.assertEqual([path.read_bytes() for path in self.folder.iterdir()], [b'previous report'])
        report = recording()
        report.time = np.array([])
        with self.assertRaisesRegex(ValueError, 'no timestamped samples'):
            export_flight_pdf(report, self.path, DirectJob())
