import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters import log_files
from armchair.adapters.csv_file import write_csv
from armchair.adapters.log_files import load_logs, with_partner
from armchair.application.jobs import Cancelled
from tests.rebuild.test_log_events import line
from tests.spec import proves


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.current = self.folder / 'chosen.txt'
        self.rotated = self.folder / 'chosen.bak'


class LoadingTests(FolderTests):
    @proves('LOG-01', 'LOG-04')
    def test_either_half_of_a_pair_opens_the_same_timeline(self):
        self.current.write_text(line(time='2026-04-02 12:00:00', uptime='2s') + 'x :: broken\n')
        self.assertEqual(with_partner(self.current), [self.current])
        self.rotated.write_text(line(time='2026-04-01 12:00:00'))
        first, second = (load_logs(with_partner(path)) for path in (self.current, self.rotated))
        self.assertEqual(first.events, second.events)
        self.assertEqual([event['date'] for event in first.events], ['2026-04-02', '2026-04-01'])
        self.assertEqual((first.source, first.skipped), ('chosen.bak + chosen.txt', 1))
        self.assertEqual(first.diagnostics['all']['cards'][0]['total'], 2)
        other = self.folder / 'chosen.log'
        other.write_text(line())
        self.assertEqual(with_partner(other), [other])

    @proves('LOG-04', 'NFR-03')
    def test_large_files_are_refused_before_reading(self):
        self.current.write_text(line())
        with patch.object(log_files, 'MAX_LOG_BYTES', 10), self.assertRaisesRegex(ValueError, '64 MiB'):
            load_logs([self.current])

    @proves('NFR-06')
    def test_reading_stops_when_cancelled(self):
        self.current.write_text(line())

        def cancelled():
            raise Cancelled
        with self.assertRaises(Cancelled):
            load_logs([self.current], cancelled)


class CsvTests(FolderTests):
    @proves('LOG-08', 'CHK-04')
    def test_no_cell_can_run_as_a_formula(self):
        path = self.folder / 'table.csv'
        cells = ['=1+1', '+1', '-1', '@SUM(1)', ' =HYPERLINK("x")', '\t=1', '\r=1', '\n=1', 'Montréal, "A"', 'a=b', 5]
        write_csv(path, [cells])
        with path.open(encoding='utf-8-sig', newline='') as stream:
            row, = csv.reader(stream)
        self.assertEqual(row, ["'" + cell for cell in cells[:8]] + ['Montréal, "A"', 'a=b', '5'])
