from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from armchair.adapters.pdf.program import export_program_pdf
from armchair.application.jobs import Cancelled
from armchair.domain.program_checks import ACCELERATION, DISTANCE, MANUAL, REVIEW, Finding
from armchair.domain.program_review import ProgramReview, review_program
from tests.rebuild.fakes import DirectJob
from tests.rebuild.programs import script_program
from tests.spec import proves

SCRIPT = '''def program():
  set_payload(1, [0,0,.1])
  movel(target, a=a_fast, v=.1)
  movel(target, a=3, v=.1)
  movel(target, a=3, v=.1)
  a_fast=4
end'''
try:
    import pymupdf  # only the tests need it
except ImportError:
    pymupdf = None


class ProgramPdfTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'report.pdf'

    def text(self, review):
        if pymupdf is None:
            self.skipTest('PyMuPDF is needed to read the PDF')
        self.assertEqual(export_program_pdf(review, self.path, DirectJob()), self.path)
        with pymupdf.open(self.path) as pdf:
            self.pages = [' '.join(page.get_text().split()) for page in pdf]
        return ' '.join(self.pages)

    @proves('PRG-09', 'NFR-10')
    def test_the_report_holds_every_section(self):
        review = review_program(script_program('demo', SCRIPT, saved_in='5.24.0'))
        text = self.text(review)
        self.assertIn('Program health score: 90 / 100', self.pages[0])
        for part in ('P-01', 'P-02', 'Script lines 4–5', 'Lower a to 2.5 m/s² or less',
                     'Observations / needs verification', 'Prioritised action list',
                     '1. Lower a to', 'Checks and source values', 'Mass: 1 kg',
                     'Saved initial values used for estimates D1 a_fast=4 (line 6)',
                     'Used at script line 3', 'Reviewed source files demo.script SHA-256: ' +
                     review.program.hashes['demo.script'],
                     '[1] UR Important Deployment Points', 'Not a UR certification or safety validation',
                     'Physical installation follow-up',
                     'Not assessed by this report', 'Mounting and orientation', 'Guide p. 5',
                     'it is not a pass mark or a safety rating'):
            self.assertIn(part, text)
        for number, page in enumerate(self.pages, 1):
            self.assertIn(f'Page {number} of {len(self.pages)}', page)

    @proves('PRG-08', 'PRG-09')
    def test_a_clean_program_scores_100_without_claiming_compliance(self):
        text = self.text(review_program(script_program('demo', 'movej(q, a=1)', saved_in='5.24.0')))
        self.assertIn('Program health score: 100 / 100', self.pages[0])
        self.assertIn('This does not establish compliance', self.pages[0])
        self.assertNotIn('Finding details', text)

    @proves('PRG-09', 'NFR-12')
    def test_long_reports_stay_inside_the_pages_and_publish_no_local_folder(self):
        findings = [Finding(ACCELERATION, REVIEW, 'Configured a=3 m/s². Exceeds user-supplied specification ≤2 m/s². ',
                            line, f'movel(target{line}, a=3)')
                    for line in range(1, 121)] + [Finding(DISTANCE, MANUAL, 'Unresolved runtime values. ' * 350, 500)]
        program = replace(script_program('demo', 'sync()'),
                          hashes={'/very-long/folder/' + 'source-name-' * 120: 'a' * 64})
        text = self.text(ProgramReview(program, [], findings, 'Unconfirmed family'))
        self.assertIn('1 finding(s) in 120 source line(s)', text)
        self.assertEqual(text.count('Configured a=3 m/s².'), 1)
        self.assertIn('1–120', text)
        self.assertNotIn('/very-long/', text)
        with pymupdf.open(self.path) as pdf:
            for page in pdf:
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines', ()):
                        left, top, right, bottom = line['bbox']
                        self.assertTrue(0 <= left and right <= page.rect.width and 0 <= top
                                        and bottom <= page.rect.height)
                        self.assertFalse(top < 768 < bottom, 'body text runs into the footer')

    @proves('NFR-05', 'NFR-06')
    def test_cancelling_keeps_the_previous_report(self):
        self.path.write_bytes(b'previous')
        job = DirectJob()
        checks = iter(range(100))
        job.check = lambda: job.cancel() or DirectJob.check(job) if next(checks) == 5 else None
        with self.assertRaises(Cancelled):
            export_program_pdf(review_program(script_program('demo', SCRIPT)), self.path, job)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), b'previous')
