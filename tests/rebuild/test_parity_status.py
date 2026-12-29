"""Temporary: the new Robot Status gives the results of the old one on real files. Removed with motionstudio/.

Intended differences are listed where they are allowed for.
"""
from dataclasses import asdict
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from armchair.adapters.pdf.status import export_status_pdf
from armchair.application.status import analyze_folder
from armchair.domain import event_classes
from armchair.domain.joint_status import build_robot_status
from motionstudio.diagnostics import health as old_health
from motionstudio.diagnostics.analysis import analyze_directory
from motionstudio.diagnostics.pdf import export_diagnostic_pdf
from motionstudio.diagnostics.status import build_robot_status as build_old_status
from tests.rebuild.evidence import log_line
from tests.rebuild.fakes import DirectJob, temporary_services

try:
    import pymupdf  # only the tests need it
except ImportError:
    pymupdf = None

ROOT = Path(__file__).resolve().parents[2]
# Two stops at the moment of a supplied recording, which the sample logs do not cover.
STOPS = (log_line('C157A2:6', '0d0h0m1.0s', '2026-10-12 15:10:47')
         + log_line('C153A2:6', '0d0h0m1.0s', '2026-10-13 18:06:08'))


def ordered(finding):
    """Codes that are equally frequent had no fixed order."""
    return {**finding, 'codes': sorted(finding['codes']), 'incident_ids': sorted(finding['incident_ids'])}


class StatusParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(TemporaryDirectory())).resolve()
        for name in ('samples', 'assets/flightreports'):
            for path in (ROOT / name).iterdir():
                if path.name.startswith(('log_history', 'recording')):
                    shutil.copy(path, cls.folder)
        (cls.folder / 'stops').mkdir()
        (cls.folder / 'stops/log_history.txt').write_text(STOPS, encoding='utf-8')
        cls.services = cls.enterClassContext(temporary_services())
        cls.new = analyze_folder(cls.services.adapters, cls.folder, DirectJob(), log_utc_offset='+02:00')
        cls.old_report = analyze_directory(cls.folder, log_utc_offset='+02:00')
        cls.old = build_old_status(cls.old_report)

    def same(self, new, old, *names):
        for name in names:
            self.assertEqual(getattr(new, name), getattr(old, name), name)

    def test_the_diagnostic_report(self):
        new, old = self.new.diagnostic_report, self.old_report
        self.same(new, old, 'source', 'warnings', 'sources', 'robot_context', 'log_source_count', 'recording_count',
                  'program_checks')
        self.assertEqual([line for line in new.coverage if not line.startswith('No recorded motion inside')],
                         old.coverage)
        self.assertEqual(new.references, [reference['url'] for reference in old.references])
        self.assertGreater(len(new.incidents), 700)
        self.assertTrue(any(incident.codes and incident.charts for incident in new.incidents))
        self.assertEqual(len(new.incidents), len(old.incidents))
        for ours, theirs in zip(new.incidents, old.incidents):
            expected = asdict(theirs)
            expected['codes'] = [code for code in (expected.pop('primary_code'), *expected.pop('supporting_codes'))
                                 if code]
            for program in expected['program_evidence']:
                del program['command']  # never shown
            self.assertEqual(asdict(ours), expected)

    def test_the_robot_status_and_arm_health(self):
        new, old = self.new, self.old
        self.same(new, old, 'overall_status', 'assessment', 'actions', 'coverage', 'limitations', 'robot_details')
        for ours, theirs in zip(new.joints, old.joints, strict=True):
            self.same(ours, theirs, 'joint', 'status', 'summary', 'recommendations', 'limitations')
        for ours, theirs in zip(new.program_areas, old.program_areas, strict=True):
            self.same(ours, theirs, 'program', 'area', 'summary', 'recommendations', 'script_lines')
        self.same(new.health, old.health, 'overall', 'start', 'end', 'bursts', 'monthly', 'program', 'maintenance',
                  'application', 'monitoring',
                  'matched_recordings', 'programs', 'timeline', 'program_checks', 'period')
        for ours, theirs in zip(new.health.findings, old.health.findings, strict=True):
            self.assertEqual(ordered(asdict(ours)), ordered(asdict(theirs)))
            self.same(ours, theirs, 'title', 'where', 'period')
        for ours, theirs in zip(new.health.joints, old.health.joints, strict=True):
            self.same(ours, theirs, 'joint', 'status', 'events', 'trend', 'metrics', 'notes')
        for ours, theirs in zip(new.health.hot_spots, old.health.hot_spots, strict=True):
            self.same(ours, theirs, 'rank', 'location', 'count', 'types', 'cause', 'findings', 'program_refs')

    def test_the_rules_for_every_code(self):
        self.assertEqual((event_classes.CLASSES, event_classes.METHOD), (old_health.CLASSES, old_health.METHOD))
        for code in (f'C{family}A{argument}' for family in range(500) for argument in range(60)):
            self.assertEqual(event_classes.event_class(code), old_health.event_class(code), code)

    @unittest.skipIf(pymupdf is None, 'PyMuPDF is needed to read the PDF')
    def test_the_pdf_with_its_appendix(self):
        old, new = self.old_report, self.new.diagnostic_report
        located = next(index for index, incident in enumerate(old.incidents) if incident.codes and incident.charts)
        old.incidents, new.incidents = [old.incidents[located]], [new.incidents[located]]
        status = build_robot_status(new)
        for spot in status.health.hot_spots:
            spot.stop_lines, spot.recorded_lines = [], []  # new in the table of hot spots
        words = []
        for export in (lambda path: export_diagnostic_pdf(old, path, include_evidence=True),
                       lambda path: export_status_pdf(status, path, DirectJob(), include_evidence=True)):
            with TemporaryDirectory() as folder, pymupdf.open(export(Path(folder) / 'report.pdf')) as pdf:
                lines = [line for page in pdf for line in page.get_text().splitlines()
                         if not line.startswith('Generated')]
                words.append(' '.join(lines).split())
        self.assertGreater(len(words[0]), 1500)
        self.assertEqual(*words)


if __name__ == '__main__':
    unittest.main()
