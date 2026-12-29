import unittest

from armchair.domain.log_charts import chart_series, select_events
from armchair.domain.log_events import parse_events, summarize
from armchair.domain.robots import JOINTS
from tests.spec import proves


def line(code='C153A0:6', time='2026-04-01 12:00:00', uptime='1s', source='110', message='Example incident'):
    return f'3.5 :: {uptime} :: {time} :: {source} :: {code} :: {message}\n'


def parse(*files, **options):
    metadata = {}
    events, skipped = parse_events([(f'log{index}', text.splitlines(keepends=True)) for index,
                                    text in enumerate(files)],
                                   metadata, **options)
    return events, skipped, metadata


class ParsingTests(unittest.TestCase):
    @proves('LOG-01')
    def test_rotated_overlap_counts_once_and_sessions_stay_separate(self):
        header = '******** Log start ({} 00:00:00) ********\n'
        first, second = header.format('2026-04-01'), header.format('2026-04-02')
        rotated = first + line() + line('C162A0:5', uptime='2s')
        current = (first + line('C153A0:5') + line('C162A0:6', uptime='2s') + line('C157A1:6', uptime='3s')
                   + second + line(time='2026-04-02 12:00:00'))
        events, _, metadata = parse(rotated, current)
        self.assertEqual([(e['joint'], e['code'], e['session']) for e in events],
                         [('Base', 'C153A0', 1), ('Shoulder', 'C157A1', 1), ('Base', 'C153A0', 2)])
        self.assertEqual((metadata['first_date'], metadata['last_date'], len(metadata['context'])),
                         ('2026-04-01', '2026-04-02', 1))
        # A rotation can split one incident's two variants without repeating the header.
        events, _, _ = parse(rotated, line('C153A0:5') + line('C157A1:6', uptime='3s'))
        self.assertEqual([event['session'] for event in events], [1, 1])

    @proves('LOG-01')
    def test_repeated_or_undated_starts_are_separate_sessions(self):
        for header in ('******** Log start\n', '******** Log start (2026-04-01 00:00:00) ********\n'):
            with self.subTest(header):
                self.assertEqual(len(parse((header + line()) * 2)[0]), 2)
        # Without a date there is no proof that a rotation repeated the same start.
        undated = '******** Log start\n' + line()
        self.assertEqual(len(parse(undated, undated)[0]), 2)

    @proves('LOG-04')
    def test_malformed_records_are_counted(self):
        events, skipped, _ = parse(line(time='not a time') + 'a :: b :: c\n' + 'free text\n' + line())
        self.assertEqual((len(events), skipped), (1, 2))

    @proves('LOG-07')
    def test_controller_warnings_never_become_joint_incidents(self):
        codes = ('C150A0:6', 'C151A1:6', 'C152A5:6', 'C171A1:5', 'C171A1:6', 'C171A10:6', 'C171A4:6', 'C171A14:6',
                 'C171A99:6')
        events, _, metadata = parse(''.join(map(line, codes)))
        self.assertEqual((len(events), {event['joint'] for event in events}, metadata['unmapped']),
                         (8, {'Controller'}, 0))
        described = {event['code']: event['description'] for event in events}
        for code, words in (('C171A1', 'too small'), ('C171A4', 'overlap'), ('C171A14', 'MoveL'),
                            ('C171A99', 'exact controller subtype')):
            self.assertIn(words, described[code])
        self.assertTrue(all(card['total'] == 0 for card in summarize(events, JOINTS, metadata)['all']['cards']))

    @proves('LOG-07')
    def test_signals_without_a_joint_are_counted_not_guessed(self):
        text = (line('C75A1:6', source='114') + line('C75A1:6', source='-3') + line('C261A4:6', source='115')
                + line('C62A1:6', source='arm') + line('C163A7:6'))
        events, _, metadata = parse(text)
        self.assertEqual([event['joint'] for event in events], ['Wrist 2', 'Wrist 3'])
        self.assertEqual(metadata['unmapped'], 3)
        events, _, metadata = parse(text + line('C999A1:0') + line('C0A0:0') + line('C100A3:0', message='Mode'),
                                    include_unmapped=True)
        self.assertEqual([event['joint'] for event in events],
                         ['Wrist 2', 'Unknown', 'Wrist 3', 'Unknown', 'Unknown', 'Unknown'])
        self.assertEqual(events[-1]['category'], 'Uninterpreted controller code')
        self.assertEqual(metadata['context'][-1]['message'], 'Mode')

    @proves('LOG-07')
    def test_torque_variants_name_the_same_joints(self):
        events, _, _ = parse(line('C174A0:6') + line('C174A11:6') + line('C174A12:6'))
        self.assertEqual([event['joint'] for event in events], ['Base', 'Wrist 3'])

    @proves('LOG-08')
    def test_joint_totals_cover_the_log_and_peaks_stay_within_a_session(self):
        times = ('2026-04-01 00:00:00', '2026-04-01 07:59:59', '2026-04-01 08:00:00')
        text = ''.join(line(time=time, uptime=f'{index}s') for index, time in enumerate(times))
        text += '******** Log start\n' + line(time='2026-04-01 08:00:01') + line('C0A0:0', time='2026-05-01 00:00:00')
        events, _, metadata = parse(text)
        report = summarize(events, JOINTS, metadata)
        card = report['all']['cards'][0]
        self.assertEqual((card['total'], card['peak'], card['status']), (4, 2, 'Investigate repeated stops'))
        self.assertEqual((report['30']['cards'][0]['total'], card['recent'], card['previous']), (0, 0, 4))
        self.assertEqual(report['all']['end'], '2026-05-01')
        self.assertFalse(card['comparison_available'])


def event(day, joint='Base', code='C153A0', category='Position deviation'):
    return dict(date=day, joint=joint, code=code, category=category)


class ChartTests(unittest.TestCase):
    @proves('LOG-05')
    def test_filters_combine_and_reject_impossible_dates(self):
        events = [event('2026-04-01'), event('2026-04-02', 'Shoulder', 'C157A1', 'Collision'),
                  event('2026-04-03', 'Controller', 'C171A1')]
        self.assertEqual(select_events(events, 'Shoulder', 'C157A1', 'Collision', '2026-04-02', '2026-04-02'),
                         events[1:2])
        self.assertEqual(select_events(events, start='2026-04-02'), events[1:])
        self.assertEqual(select_events(events, joint='Controller'), events[2:])
        for start, end in (('bad', ''), ('', '20260401'), ('2026-02-30', ''), ('2026-04-02', '2026-04-01')):
            with self.subTest((start, end)), self.assertRaises(ValueError):
                select_events(events, start=start, end=end)

    @proves('LOG-05')
    def test_empty_periods_count_as_zero(self):
        events = [event('2026-01-31'), event('2026-03-01')]
        labels, series, _ = chart_series(events, 'Month')
        self.assertEqual(([str(day) for day in labels], series),
                         (['2026-01-01', '2026-02-01', '2026-03-01'], {'Base': [1, 0, 1]}))
        labels, series, _ = chart_series(events, 'Week')
        self.assertTrue(all(day.weekday() == 0 for day in labels))
        self.assertEqual((series['Base'][0], sum(series['Base'][1:-1]), series['Base'][-1]), (1, 0, 1))
        labels, series, _ = chart_series(events[:1], 'Day', '2026-01-29', '2026-02-01')
        self.assertEqual(series, {'Base': [0, 0, 1, 0]})

    @proves('LOG-05')
    def test_long_ranges_widen_and_many_series_combine_without_losing_incidents(self):
        events = [event('1900-01-01'), event('2100-01-01')]
        for period, words in (('Day', '-day bins'), ('Week', '-day bins'), ('Month', '-month bins')):
            labels, series, description = chart_series(events, period, '1900-01-01', '2100-01-01')
            with self.subTest(period):
                self.assertLessEqual(len(labels), 366)
                self.assertEqual(sum(series['Base']), 2)
                self.assertIn(words, description)
        self.assertEqual(len(chart_series(events[:1], 'Day', end='1901-01-01')[0]), 366)
        many = [event('2026-04-01', code=str(number)) for number in range(30) for _ in range(1 + (number == 29))]
        _, series, _ = chart_series(many, split_code=True)
        self.assertEqual((len(series), list(series)[-1], sum(map(sum, series.values()))), (18, 'Other series', 31))
        self.assertEqual(series['Base · 29'], [2])

    @proves('LOG-06')
    def test_running_total_carries_across_empty_periods_within_the_filters(self):
        events = [event('2026-04-01')] * 5 + [event('2026-04-02')] * 10 + [event('2026-04-02', 'Shoulder')]
        _, series, _ = chart_series(events, end='2026-04-03', aggregate=True)
        self.assertEqual(series, {'Base': [5, 15, 15], 'Shoulder': [0, 1, 1]})
        self.assertEqual(chart_series(select_events(events, 'Base', start='2026-04-02'), aggregate=True)[1],
                         {'Base': [10]})
        self.assertEqual(chart_series([], aggregate=True), ([], {}, 'Day'))
