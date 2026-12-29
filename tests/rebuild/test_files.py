from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters.files import atomic_file, read_bounded, write_text
from armchair.application.jobs import Cancelled
from tests.rebuild.fakes import DirectJob
from tests.spec import proves


class FileTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'report.pdf'
        self.path.write_bytes(b'previous')

    def assert_previous_file_is_intact(self):
        self.assertEqual(self.path.read_bytes(), b'previous')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    @proves('NFR-05')
    def test_an_interrupted_failed_or_cancelled_save_keeps_the_previous_file(self):
        for error in (OSError('disk full'), KeyboardInterrupt()):
            with self.subTest(error=error), self.assertRaises(type(error)), atomic_file(self.path) as stream:
                stream.write(b'half')
                raise error
            self.assert_previous_file_is_intact()
        with patch('armchair.adapters.files.os.replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            write_text(self.path, 'new')
        self.assert_previous_file_is_intact()
        job = DirectJob()
        with self.assertRaises(Cancelled), atomic_file(self.path, check=job.check) as stream:
            stream.write(b'complete, but cancelled')
            job.cancel()
        self.assert_previous_file_is_intact()

    @proves('NFR-05')
    def test_the_file_appears_only_when_complete(self):
        with atomic_file(self.path) as stream:
            stream.write(b'new')
            self.assertEqual(self.path.read_bytes(), b'previous')
        self.assertEqual(self.path.read_bytes(), b'new')

    @proves('NFR-03')
    def test_reads_are_bounded(self):
        self.assertEqual(read_bounded(self.path, 8, 'too large'), b'previous')
        with self.assertRaisesRegex(ValueError, 'too large'):
            read_bounded(self.path, 7, 'too large')
