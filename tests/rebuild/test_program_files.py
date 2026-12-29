import gzip
import io
from pathlib import Path
import stat
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from armchair.adapters.program_files import discover_programs, load_program
from armchair.application.jobs import Cancelled
from armchair.domain.program_review import REVIEW, review_program
from tests.spec import proves

URP = b'<URProgram name="Demo" lastSavedIn="5.24.0"/>'
TOOL = (b'<Installation><TCPSettings toolPayload="2" toolPayloadCoG="0,0,.1"><tcp name="tip" offset="0,0,.2,0,0,0"/>'
        b'</TCPSettings></Installation>')


class ProgramFilesTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory())).resolve()

    def write(self, **files):
        for name, data in files.items():
            path = self.base / name.replace('__', '/').replace('_', '.')
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)

    def zip(self, *entries):
        with zipfile.ZipFile(self.base / 'backup.zip', 'w') as archive:
            for name, data in entries:
                archive.writestr(name, data)
        return self.base / 'backup.zip'

    def tar(self, *entries, name='full-backup.tar'):
        with tarfile.open(self.base / name, 'w:gz' if name.endswith('gz') else 'w') as archive:
            for member, data in entries:
                info = tarfile.TarInfo(member) if isinstance(member, str) else member
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        return self.base / name

    def load(self, path=None):
        return load_program(discover_programs(path or self.base)[0])

    @proves('PRG-01')
    def test_a_folder_pairs_by_exact_folder_and_name(self):
        self.write(demo_urp=URP, demo_script=b'movej(q)', cell__demo_urp=URP, notes_txt=b'')
        pairs = {pair.urp.path.parent: pair for pair in discover_programs(self.base)}
        self.assertEqual([pair.name for pair in pairs.values()], ['demo', 'demo'])
        self.assertEqual(pairs[self.base].script.path, self.base / 'demo.script')
        self.assertIsNone(pairs[self.base / 'cell'].script)

    @proves('PRG-01')
    def test_single_files_find_their_partner_and_installation(self):
        self.write(demo_urp=URP, demo_script=b'movej(q)', default_installation=TOOL, other_script=b'sync()')
        for name in ('demo.urp', 'demo.script'):
            pair, = discover_programs(self.base / name)
            self.assertEqual((pair.name, pair.urp.name, pair.script.name, len(pair.installations)),
                             ('demo', 'demo.urp', 'demo.script', 1))
        pair, = discover_programs(self.base / 'demo.urp', script=self.base / 'other.script')
        self.assertEqual(pair.script.name, 'other.script')
        self.assertIn('names differ', ' '.join(finding.detail
                                               for finding in review_program(load_program(pair)).findings))
        with self.assertRaisesRegex(ValueError, 'Choose a programs folder'):
            discover_programs(self.base / 'notes.txt')

    @proves('PRG-01', 'NFR-03')
    def test_a_zip_is_read_in_place_without_links_or_unsafe_names(self):
        link = zipfile.ZipInfo('files/link.script')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        path = self.zip(('files/demo.urp', gzip.compress(URP)), ('files/demo.script', 'movel(p[0,0,0,0,0,0], a=3)'),
                        ('other/demo.script', 'movej(q)'), ('../bad.script', ''), ('/root.script', ''),
                        ('a\\b.script', ''), (link, '/etc/passwd'))
        self.assertEqual([pair.origin.member for pair in discover_programs(path)],
                         ['files/demo.urp', 'other/demo.script'])
        program = self.load(path)
        self.assertEqual((program.metadata['name'], program.script), ('Demo', 'movel(p[0,0,0,0,0,0], a=3)'))
        self.assertEqual(len(program.hashes), 2)
        self.assertEqual(list(self.base.iterdir()), [path])

    @proves('PRG-01', 'NFR-03')
    def test_a_full_backup_tar_with_absolute_names(self):
        link = tarfile.TarInfo('/programs/link.script')
        link.type, link.linkname = tarfile.SYMTYPE, '/etc/passwd'
        path = self.tar(('/programs/app/demo.urp', b'<URProgram lastSavedIn="5.24" installation="../default"/>'),
                        ('/programs/app/demo.script', b'movel(p)'), ('/programs/default.installation', TOOL),
                        ('/root/log_history.txt', b''), ('/programs/../bad.script', b''), (link, b''))
        self.assertEqual(len(discover_programs(path)), 1)
        program = self.load(path)
        self.assertTrue(program.installation_source.endswith('/programs/default.installation'))
        self.assertEqual((program.installation.payload_mass, len(program.hashes)), (2., 3))
        self.assertEqual(list(self.base.iterdir()), [path])
        compressed = self.tar(('./programs/demo.script', b'movej(q)'), name='backup.tar.gz')
        self.assertEqual(self.load(compressed).script, 'movej(q)')

    @proves('PRG-01')
    def test_ambiguous_names_are_refused(self):
        path = self.tar(('/programs/demo.script', b'movej(q)'), ('programs/demo.script', b'movel(p)'))
        with self.assertRaisesRegex(ValueError, 'Ambiguous duplicate'):
            discover_programs(path)

    @proves('PRG-01', 'NFR-03')
    def test_a_name_reused_for_a_link_is_never_followed(self):
        link = tarfile.TarInfo('demo.script')
        link.type, link.linkname = tarfile.SYMTYPE, 'secret.txt'
        path = self.tar(('secret.txt', b'secret'), ('demo.script', b'movej(q)'), (link, b''))
        with self.assertRaisesRegex(ValueError, 'regular archive file'):
            self.load(path)

    @proves('NFR-03')
    def test_every_read_has_a_limit(self):
        self.write(demo_script=b'movej(q)')
        for path in (self.base, self.zip(('demo.script', 'movej(q)')), self.tar(('demo.script', b'movej(q)'))):
            with self.subTest(path.name), patch('armchair.adapters.program_files.MAX_SOURCE_BYTES', 4), \
                    self.assertRaisesRegex(ValueError, 'exceeds 16 MiB'):
                self.load(path)
        with patch('armchair.adapters.program_files.MAX_SOURCES',
                   0), self.assertRaisesRegex(ValueError, 'Too many program files'):
            discover_programs(self.base)
        with patch('armchair.adapters.program_files.MAX_ARCHIVE_ENTRIES',
                   0), self.assertRaisesRegex(ValueError, 'Too many archive entries'):
            discover_programs(self.base / 'full-backup.tar')
        self.write(demo_urp=gzip.compress(b' ' * 100))
        with patch('armchair.domain.program_sources.MAX_SOURCE_BYTES',
                   99), self.assertRaisesRegex(ValueError, 'Decompressed URP'):
            self.load()

    @proves('NFR-03')
    def test_xml_entities_are_refused(self):
        self.write(demo_urp=b'<!DOCTYPE doc [<!ENTITY x "attack">]><URProgram>&x;</URProgram>', demo_script=b'')
        with self.assertRaises(ValueError):
            self.load()

    @proves('NFR-06')
    def test_searching_a_large_folder_can_be_cancelled(self):
        self.write(notes_txt=b'')
        with self.assertRaises(Cancelled):
            discover_programs(self.base, check=lambda: (_ for _ in ()).throw(Cancelled()))

    # Installations -------------------------------------------------------------------------
    @proves('PRG-01')
    def test_the_referenced_installation_is_used(self):
        self.write(default_installation=TOOL, unused_installation=b'<Installation/>', cell__job_script=b'movej(q)',
                   cell__job_urp=b'<URProgram installationRelativePath="../default"/>')
        program = self.load()
        self.assertEqual(program.installation_source, str(self.base / 'default.installation'))
        self.assertIn(program.installation_source, program.hashes)
        self.write(cell__job_urp=b'<URProgram directory="/programs/cell" installation="/programs/default"/>')
        self.assertEqual(self.load().installation_source, str(self.base / 'default.installation'))

    @proves('PRG-04')
    def test_a_missing_ambiguous_or_invalid_installation_keeps_the_review(self):
        self.write(demo_urp=b'<URProgram lastSavedIn="5.24"/>', demo_script=b'movel(p, a=3)',
                   one_installation=b'<Installation/>',
                   two_installation=b'<Installation/>')
        notes = []

        def reviewed():
            program = self.load()
            self.assertEqual((program.installation, program.installation_source), (None, ''))
            findings = review_program(program).findings
            self.assertTrue(any(finding.status == REVIEW and finding.line == 1 for finding in findings))
            self.assertIn(program.installation_note, [finding.detail for finding in findings])
            notes.append(program.installation_note)
        reviewed()
        self.write(demo_urp=b'<URProgram lastSavedIn="5.24" installation="missing"/>')
        reviewed()
        self.write(missing_installation=b'not XML')
        reviewed()
        for note, expected in zip(notes, ('ambiguous', 'not found', 'could not be read')):
            self.assertIn(expected, note)
