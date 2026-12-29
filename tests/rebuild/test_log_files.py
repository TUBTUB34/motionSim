import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters import log_files
from armchair.adapters.csv_file import write_csv
from armchair.adapters.log_files import load_logs, save_log_pair, with_partner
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


class SavingTests(FolderTests):
    def setUp(self):
        super().setUp()
        downloads = self.folder / 'downloads'
        downloads.mkdir()
        self.downloads = [downloads / 'log_history.bak', downloads / 'log_history.txt']
        for path in self.downloads:
            path.write_bytes(b'new\r\n\xff' + path.suffix.encode())

    def saved(self):
        return {path.name: path.read_bytes() for path in self.folder.iterdir() if path.is_file()}

    @proves('LOG-03')
    def test_the_pair_is_saved_as_original_bytes(self):
        self.current.write_bytes(b'previous')
        self.assertEqual(save_log_pair(self.downloads, self.current), [self.rotated, self.current])
        self.assertEqual(self.saved(), {'chosen.txt': b'new\r\n\xff.txt', 'chosen.bak': b'new\r\n\xff.bak'})

    @proves('LOG-03', 'NFR-05')
    def test_a_failure_or_cancellation_restores_both_previous_files(self):
        replace = os.replace

        def locked(source, destination):
            if destination == self.current:
                raise PermissionError('Current log is open in another application')
            return replace(source, destination)

        def cancel_after_backup():
            if self.rotated.is_file() and self.rotated.read_bytes().startswith(b'new'):
                raise Cancelled
        for before in ({}, {'chosen.txt': b'previous'}, {'chosen.txt': b'previous', 'chosen.bak': b'previous backup'}):
            for path in (self.current, self.rotated):
                path.unlink(missing_ok=True)
            for name, data in before.items():
                (self.folder / name).write_bytes(data)
            with self.subTest(before), patch('os.replace', side_effect=locked), self.assertRaises(PermissionError):
                save_log_pair(self.downloads, self.current)
            self.assertEqual(self.saved(), before)
            with self.subTest(before, cancelled=True), self.assertRaises(Cancelled):
                save_log_pair(self.downloads, self.current, cancel_after_backup)
            self.assertEqual(self.saved(), before)

    @proves('LOG-03')
    def test_when_even_the_restore_fails_the_previous_bytes_are_kept_and_named(self):
        self.current.write_bytes(b'previous current')
        self.rotated.write_bytes(b'previous backup')
        replace, calls = os.replace, []

        def read_only_after_first(source, destination):
            calls.append(destination)
            if len(calls) > 1:
                raise PermissionError('Destination became read-only')
            return replace(source, destination)
        with patch('os.replace',
                   side_effect=read_only_after_first), self.assertRaisesRegex(OSError, 'Recovery needed') as caught:
            save_log_pair(self.downloads, self.current)
        spare, = self.folder.glob('.ur-log-restore-*')
        self.assertEqual(spare.read_bytes(), b'previous backup')
        self.assertIn(str(spare), str(caught.exception))
        self.assertEqual(self.current.read_bytes(), b'previous current')

    @proves('LOG-03')
    def test_a_new_log_is_never_paired_with_an_older_backup(self):
        self.rotated.write_bytes(b'old backup')
        with self.assertRaisesRegex(ValueError, 'older .bak'):
            save_log_pair(self.downloads[1:], self.current)
        with self.assertRaisesRegex(ValueError, 'Choose a .txt filename'):
            save_log_pair(self.downloads, self.rotated)
        self.assertEqual(self.saved(), {'chosen.bak': b'old backup'})


class CsvTests(FolderTests):
    @proves('LOG-08', 'CHK-04')
    def test_no_cell_can_run_as_a_formula(self):
        path = self.folder / 'table.csv'
        cells = ['=1+1', '+1', '-1', '@SUM(1)', ' =HYPERLINK("x")', '\t=1', '\r=1', '\n=1', 'Montréal, "A"', 'a=b', 5]
        write_csv(path, [cells])
        with path.open(encoding='utf-8-sig', newline='') as stream:
            row, = csv.reader(stream)
        self.assertEqual(row, ["'" + cell for cell in cells[:8]] + ['Montréal, "A"', 'a=b', '5'])
