from copy import deepcopy
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from armchair.adapters.checklist_file import MAX_FILE_BYTES, export_checklist_csv, load_checklist, save_checklist
from armchair.domain.checklist import (DEPLOYMENT_CHECKS, DEPLOYMENT_REFERENCES, RECORD_NOTICE, new_record,
                                       review_counts, review_summary, validate_record)
from tests.spec import proves


def changed(edit):
    record = new_record()
    edit(record)
    return record


class ChecklistTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'review.json'

    @proves('CHK-01')
    def test_a_new_review_claims_nothing(self):
        record = new_record()
        self.assertEqual((len(DEPLOYMENT_CHECKS), len({check.key for check in DEPLOYMENT_CHECKS})), (14, 14))
        self.assertEqual(review_counts(record),
                         {'Not reviewed': 14, 'Recorded': 0, 'Action needed': 0, 'Not applicable': 0})
        self.assertEqual(review_summary(record), '0 recorded · 0 action needed · 14 not reviewed · 0 not applicable')
        self.assertTrue(all(check.sources and check.url.startswith('https://') for check in DEPLOYMENT_CHECKS))
        self.assertIn('not automatically verified', RECORD_NOTICE)
        for _title, path in DEPLOYMENT_REFERENCES:
            self.assertTrue(path.startswith('docs/'))

    @proves('CHK-03', 'NFR-14')
    def test_everything_survives_saving_and_opening(self):
        record = new_record()
        record['metadata'].update(project='Line 1 · Montréal', robot='UR5e / 2026', review_date='2026-11-02',
                                  next_review='2027-01-02')
        record['items']['mounting'] = {'status': 'Action needed', 'note': 'Owner: Alex\nPhoto: bracket.png'}
        save_checklist(self.path, record)
        self.assertEqual(load_checklist(self.path), record)
        # A version 2 file from before a topic existed opens with that topic not reviewed.
        self.path.write_text(json.dumps({'version': 1, 'metadata': {},
                                         'items': {'mounting': record['items']['mounting']}}))
        self.assertEqual(review_counts(load_checklist(self.path))['Not reviewed'], 13)

    @proves('CHK-03', 'NFR-05')
    def test_a_failed_save_keeps_the_earlier_file(self):
        save_checklist(self.path, new_record())
        before = self.path.read_bytes()
        later = changed(lambda record: record['metadata'].update(project='New content'))
        with patch('os.replace', side_effect=OSError('Disk unavailable')), self.assertRaises(OSError):
            save_checklist(self.path, later)
        invalid = changed(lambda record: record['metadata'].update(review_date='tomorrow'))
        with self.assertRaisesRegex(ValueError, 'YYYY-MM-DD'):
            save_checklist(self.path, invalid)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    @proves('CHK-03')
    def test_unknown_or_lossy_content_is_refused_and_never_altered(self):
        edits = [lambda record, version=version: record.update(version=version) for version in (True, 2, '1', None)]
        edits += [lambda record: record.update(extra=1),
                  lambda record: record['metadata'].update(owner='x'),
                  lambda record: record['metadata'].update(robot='x' * 501),
                  lambda record: record['metadata'].update(review_date='2026-02-30'),
                  lambda record: record['metadata'].update(next_review='20261102'),
                  lambda record: record['items'].update(future={'status': 'Recorded', 'note': ''}),
                  lambda record: record['items']['mounting'].update(status='Certified safe'),
                  lambda record: record['items']['mounting'].update(note='x' * 8001),
                  lambda record: record['items']['mounting'].update(extra='evidence')]
        for number, edit in enumerate(edits):
            record = changed(edit)
            before = deepcopy(record)
            with self.subTest(number), self.assertRaises(ValueError):
                validate_record(record)
            self.assertEqual(record, before)

    @proves('CHK-03', 'NFR-03')
    def test_large_and_malformed_files_are_refused(self):
        for data in (b'{}', b'not json', b'\xff', b'[' * 200_000, b' ' * (MAX_FILE_BYTES + 1)):
            with self.subTest(data[:4], size=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    load_checklist(self.path)

    @proves('CHK-04')
    def test_the_export_has_every_topic_its_sources_and_safe_cells(self):
        record = new_record()
        record['metadata'].update(project=' =HYPERLINK("example")', reviewer='\t=2+2')
        record['items']['mounting'] = {'status': 'Action needed', 'note': '@SUM(1,1)\nOwner: Alex'}
        table = self.path.with_suffix('.csv')
        export_checklist_csv(table, record)
        with table.open(newline='', encoding='utf-8-sig') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([row['Review item'] for row in rows], [check.title for check in DEPLOYMENT_CHECKS])
        self.assertEqual([row['Sources'] for row in rows], ['; '.join(check.sources) for check in DEPLOYMENT_CHECKS])
        self.assertEqual((rows[0]['Project'], rows[0]['Reviewer'], rows[0]['Evidence / actions']),
                         ('\' =HYPERLINK("example")', "'\t=2+2", "'@SUM(1,1)\nOwner: Alex"))
        self.assertEqual((rows[0]['Status (operator entered)'], rows[0]['Scope']), ('Action needed', RECORD_NOTICE))
