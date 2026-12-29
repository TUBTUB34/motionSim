import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from armchair.adapters.pdf import status_evidence
from armchair.adapters.pdf.document import BOTTOM, LEFT, RIGHT
from armchair.adapters.pdf.status import ClientDocument, export_status_pdf
from armchair.application.jobs import Cancelled
from armchair.domain.incident_review import review_incidents
from armchair.domain.incidents import ChartEvidence, DiagnosticReport, Incident
from armchair.domain.joint_status import build_robot_status
from armchair.domain.robots import JOINTS
from tests.rebuild.evidence import event, log, recording
from tests.rebuild.fakes import DirectJob
from tests.spec import proves

try:
    import pymupdf  # only the tests need it
except ImportError:
    pymupdf = None

DETAILS = {'client': ' Example Client ', 'robot_label': 'Packaging cell 2', 'prepared_by': 'Service team'}
CSV = 'Timestamp [s],Actual velocity j0 [rad/s]\n100,0\n101,1\n102,2\n120,1\n121,0\n'


def review(source=''):
    """Two located collision stops of the elbow, one brake warning and one unknown code."""
    flight = recording(program='Pickup', script='movel(a)\nmovel(b)', incident_uptime='102', columns={
        'Actual velocity j0 [rad/s]': [0, 1, 2, 0, 0], 'Script control line': [1, 1, 2, 2, 2]})
    events = [event('C157A2', joint='Elbow'), event('C157A2', joint='Elbow', time='2026-04-05 12:00:00'),
              event('C163A3', joint='Wrist 1', time='2026-04-06 12:00:00'), event('C999A0', joint='Unknown',
                                                                                  time='2026-04-07 12:00:00')]
    return build_robot_status(review_incidents([log(*events, serial='SYNTHETIC-1')], [flight], source))


class StopsInTheMiddle(DirectJob):
    checks = 0

    def check(self):
        self.checks += 1
        self.stopping = self.checks > 4
        super().check()


class StatusPdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()

    def text(self, status, **options):
        """The words of every page; each page must also keep its text inside the body and be numbered."""
        if pymupdf is None:
            self.skipTest('PyMuPDF is needed to read the PDF')
        path = self.folder / 'status.pdf'
        self.assertEqual(export_status_pdf(status, path, DirectJob(), **options), path)
        with pymupdf.open(path) as pdf:
            self.pages = [' '.join(page.get_text().split()) for page in pdf]
            for number, page in enumerate(pdf, 1):
                self.assertIn(f'Page {number} of {len(pdf)}', self.pages[number - 1])
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines', []):
                        left, top, right, bottom = line['bbox']
                        self.assertTrue(LEFT - 1 <= left and right <= RIGHT + 1 and 0 <= top
                                        and bottom <= page.rect.height, line['bbox'])
                        self.assertFalse(top < BOTTOM < bottom, 'text runs into the footer')
        return ' '.join(self.pages)

    @proves('STA-09')
    def test_the_first_page_leads_with_status_numbers_and_top_risks(self):
        text = self.text(review(), metadata=DETAILS)
        first = self.pages[0]
        for part in ('Client Example Client', 'Robot / asset Packaging cell 2', 'Prepared by Service team',
                     'Robot serial SYNTHETIC-1',
                     'Overall arm health: Critical', '4 logged events analysed', '2 of 6 joints needing attention',
                     '1 of 1 recordings matched to events',
                     'Top risks', 'F-01 Critical', 'It is not an inspection'):
            self.assertIn(part, first)
        order = [first.index(part) for part in ('Overall arm health', 'joints needing attention', 'Top risks')]
        self.assertEqual(order, sorted(order))
        for part in ('Joint health', *JOINTS, 'Where the program struggles', 'Pickup · stopped at script lines 2',
                     'Uninterpreted controller codes',
                     'Physical installation follow-up', 'Not assessed by this report',
                         'This review does not replace a risk assessment'):
            self.assertIn(part, text)
        self.assertNotIn('Technical evidence appendix', text)
        advice = text[text.index('Recommendations Program changes'):]
        found = [advice.index(heading) for heading in ('Program changes', 'Maintenance and hardware',
                                                       'Application and environment', 'Further data needed')]
        self.assertEqual(found, sorted(found))

    @proves('STA-09')
    def test_the_evidence_appendix_and_long_texts_stay_on_the_page(self):
        status = review()
        status.joints[0].summary = 'Recorded concern; obtain more evidence before deciding on service. ' * 30
        text = self.text(status, metadata={'client': 'Client-' * 60}, include_evidence=True)
        for part in ('Technical evidence appendix', 'INC-001', 'What the evidence shows', 'Possible contributors',
                     'What to check next',
                     'Sources and method', 'Dashed line: explicit incident marker.', 'Traces unavailable'):
            self.assertIn(part, text)

    @proves('STA-09')
    def test_local_paths_are_never_printed(self):
        for root in ('/private/operator/customer-data', r'C:\Users\operator\customer-data'):
            slash = '\\' if '\\' in root else '/'
            quoted = root.replace('\\', '\\\\')
            log_file = f'{root}{slash}log_history.txt'
            report = DiagnosticReport(source=root, log_source_count=1,
                                      sources=[f'{log_file}:{line}'
                                               for line in (4, 5, 6, 9)] + [f'{root}{slash}rec.zip'],
                                      warnings=[f"broken.zip: could not analyze ([Errno 13] Permission denied: "
                                                f"'{quoted}{slash * 2}broken.zip')."],
                                      incidents=[Incident(id='INC-001', title='Review', codes=['C157A0'],
                                                          provenance=[f'{log_file}:4'],
                                                          observations=['A distinct observation. ' * 60
                                                                        + 'The last one.'])])
            text = self.text(build_robot_status(report), include_evidence=True)
            self.assertNotIn('operator', text)
            self.assertIn(f'Evidence folder{slash}log_history.txt: lines 4–6, 9', text)
            self.assertIn('The last one.', text)

    def chart(self, marker=2):
        path = self.folder / 'flight.csv'
        path.write_text(CSV)
        return ChartEvidence(str(path), path.name, marker, 0, 21, 'Incident window',
                             hashlib.sha256(CSV.encode()).hexdigest())

    def draw(self, chart):
        document = ClientDocument(None, '', '')
        status_evidence._chart(document, chart, 'INC-001')
        texts = ' '.join(text.get_text() for text in document.figure.texts).replace('\n', ' ')
        return texts, [axes for axes in document.figure.axes if axes.lines]

    @proves('STA-09')
    def test_a_file_changed_since_the_analysis_is_not_drawn(self):
        chart = self.chart()
        self.assertNotIn('Traces unavailable', self.draw(chart)[0])
        (self.folder / 'flight.csv').write_text(CSV.replace('101,1', '101,80'))
        text, drawn = self.draw(chart)
        self.assertIn('source file changed after analysis', text)
        self.assertEqual(drawn, [])

    def test_traces_keep_gaps_open_and_mark_the_stop(self):
        _text, (axes, *_others) = self.draw(self.chart())
        *traces, marker = axes.lines
        self.assertEqual([list(line.get_xdata()) for line in traces], [[0, 1, 2], [20, 21]])
        self.assertEqual((list(marker.get_xdata()), marker.get_linestyle()), ([2, 2], '--'))
        self.assertIn('No exact fault sample', self.draw(self.chart(marker=None))[0])

    @proves('NFR-06')
    def test_cancelling_keeps_the_previous_report(self):
        path = self.folder / 'status.pdf'
        path.write_bytes(b'previous')
        job = StopsInTheMiddle()
        with self.assertRaises(Cancelled):
            export_status_pdf(review(), path, job)
        self.assertEqual((path.read_bytes(), list(self.folder.iterdir())), (b'previous', [path]))


if __name__ == '__main__':
    unittest.main()
