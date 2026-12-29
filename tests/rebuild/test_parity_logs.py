"""Old and new log and checklist rules on the same data. Deleted together with motionstudio."""
from pathlib import Path
import unittest

from armchair.adapters.log_files import load_logs, read_events, with_partner
from armchair.domain import checklist, log_events
from armchair.domain.log_charts import chart_series, select_events
from motionstudio.commissioning import records
from motionstudio.logs import data as old_data, parser as old_parser

SAMPLES = Path(__file__).resolve().parents[2] / 'samples'


class LogParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = SAMPLES / 'log_history.txt'
        cls.old, cls.new = old_data.load_log(path), load_logs(with_partner(path))

    def test_incidents_coverage_and_joint_totals_are_identical(self):
        self.assertGreater(len(self.new.events), 0)
        self.assertEqual(self.new.events, self.old.events)
        self.assertEqual(self.new, log_events.LogData(**vars(self.old)))

    def test_uninterpreted_codes_are_identical(self):
        paths, old, new = [SAMPLES / 'log_history.txt'], {}, {}
        self.assertEqual(read_events(paths, new, include_unmapped=True),
                         old_parser.read_events(paths, old, include_unmapped=True))
        self.assertEqual(new, old)

    def test_charts_are_identical(self):
        self.assertEqual(select_events(self.new.events, 'Base'), old_data.select_events(self.old.events, 'Base'))
        for period in ('Day', 'Week', 'Month'):
            for start, end in (('', ''), ('1990-01-01', '2090-12-31')):
                for flags in ((False, False), (True, True)):
                    with self.subTest(period=period, start=start, flags=flags):
                        self.assertEqual(chart_series(self.new.events, period, start, end, *flags),
                                         old_data.chart_series(self.old.events, period, start, end, *flags))

    def test_tables_are_identical(self):
        for name in ('CODES', 'CONTROLLER_CODES', 'BLEND_DESCRIPTIONS', 'HEALTH_CODES', 'UR_CODES'):
            self.assertEqual(getattr(log_events, name), getattr(old_parser, name))
        self.assertEqual([vars(check) for check in checklist.DEPLOYMENT_CHECKS],
                         [vars(check) for check in records.DEPLOYMENT_CHECKS])
        for name in ('DEPLOYMENT_REFERENCES', 'RECORD_NOTICE', 'STATES', 'METADATA_FIELDS'):
            self.assertEqual(getattr(checklist, name), getattr(records, name))
        self.assertEqual(checklist.new_record(), records.new_record())
