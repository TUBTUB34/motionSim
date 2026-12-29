from io import BytesIO
import re
import unittest
import zlib

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.textpath import text_to_path

from armchair.adapters.pdf.document import BOTTOM, LEFT, PAGE_HEIGHT, PAGE_WIDTH, RIGHT, ReportDocument, logo
from tests.spec import proves

LONG = 'C:/' + 'very-long-folder-name/' * 30 + 'program.script'


class ReportDocumentTests(unittest.TestCase):
    def setUp(self):
        self.stream = BytesIO()
        self.pdf = PdfPages(self.stream)
        self.document = ReportDocument(self.pdf, LONG, 'ROBOT STATUS REPORT', 'Scope note. ' * 20)

    def drawn(self):
        """Every text on every finished page, with its box in points; widths are unhinted, as the PDF embeds them."""
        self.document.finish_page()
        for figure in self.document.pages:
            for text in figure.texts:
                x, y = text.get_position()
                width, height, _descent = text_to_path.get_text_width_height_descent(text.get_text(), text.get_fontproperties(), False)
                left = x * PAGE_WIDTH - (width if text.get_horizontalalignment() == 'right' else 0)
                yield text.get_text(), left, left + width, (1 - y) * PAGE_HEIGHT + height

    @proves('NFR-12')
    def test_long_text_wraps_inside_the_page_and_nothing_is_cut(self):
        self.document.new_page('Findings')
        self.document.paragraph(LONG)
        self.document.table(['Check', 'Detail'], [['Row', LONG]] * 24, [.2, .8])
        texts = list(self.drawn())
        self.assertGreater(len(self.document.pages), 1)
        for text, left, right, bottom in texts:
            with self.subTest(text=text[:40]):
                self.assertGreaterEqual(left, LEFT - 1)
                self.assertLessEqual(right, RIGHT + 1)
                self.assertLessEqual(bottom, BOTTOM + 1)
        joined = ''.join(text for text, *_box in texts).replace(' ', '')
        self.assertGreaterEqual(joined.count('program.script'), 25)

    def test_dollar_signs_are_text_and_not_formulas(self):
        self.document.new_page('Findings')
        self.document.paragraph(r'Program $cell_\frac$ costs $5')
        self.document.finish_page()
        self.assertFalse([text for text in self.document.pages[0].texts if text.get_parse_math()])
        self.document.pages[0].savefig(BytesIO(), format='pdf')

    @proves('NFR-12')
    def test_every_page_is_a4_with_logo_page_number_and_scope_note(self):
        for title in ('First', 'Second'):
            self.document.new_page(title)
        self.document.finish_page()
        pages = list(self.document.pages)
        self.assertGreater(logo().shape[1], logo().shape[0])
        self.assertTrue(all(figure.axes and figure.axes[0].images for figure in pages))
        written = []
        clear = [figure.clear for figure in pages]
        for figure, original in zip(pages, clear):
            figure.clear = lambda figure=figure, original=original: (written.append([t.get_text() for t in figure.texts]), original())
        self.document.close()
        self.pdf.close()
        for number, texts in enumerate(written, 1):
            self.assertIn(f'Page {number} of 2', texts)
            self.assertTrue(any(text.startswith('Scope note.') for text in texts))
        data = self.stream.getvalue()
        data += b''.join(_inflate(chunk) for chunk in re.findall(rb'stream\r?\n(.*?)\r?\nendstream', data, re.S))
        sizes = re.findall(rb'/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)\s*\]', data)
        self.assertEqual({(round(float(w)), round(float(h))) for w, h in sizes}, {(round(PAGE_WIDTH), round(PAGE_HEIGHT))})
        self.assertEqual(len(sizes), 2)


def _inflate(chunk):
    try:
        return zlib.decompress(chunk)
    except zlib.error:
        return b''
