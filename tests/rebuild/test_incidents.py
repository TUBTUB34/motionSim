import unittest

from armchair.domain.guidance import guidance_for_codes
from armchair.domain.incident_review import review_incidents
from armchair.domain.incidents import Incident
from tests.rebuild.evidence import NOON, event, log, recording
from tests.spec import proves


def review(events=(), flights=(), *, serial='', **options):
    """``serial`` is the robot named with the log."""
    return review_incidents([log(*events, serial=serial)] if events else [], list(flights), **options)


def said(*texts):
    return ' '.join(text for group in texts for text in group)


class MatchingTests(unittest.TestCase):
    def matched(self, events, flights, **options):
        return any(incident.codes and incident.flight_names for incident in review(events, flights,
                                                                                   **options).incidents)

    @proves('STA-04')
    def test_a_match_needs_the_same_moment_on_one_clock(self):
        aware = event(time='2026-04-01T10:00:00+00:00')
        for expected, logged, incident_time in (
                (True, event(), NOON), (True, event(), '2026-04-01 12:00:02'), (False, event(), '2026-04-01 12:00:03'),
                (False, event(), '2026-04-02 12:00:00'), (False, event(), '2026-04-01T12:00:00Z'), (False, event(), ''),
                (True, aware, 'Wed Apr 01 12:00:00 CEST 2026'), (False, aware, 'Wed Apr 01 12:00:00 CST 2026')):
            with self.subTest(logged=logged['time'], recorded=incident_time):
                self.assertEqual(self.matched([logged], [recording(incident_time=incident_time)]), expected)

    @proves('STA-04')
    def test_the_time_zone_comes_from_the_operator_and_is_stated(self):
        flight = recording(incident_time='Wed Apr 01 12:00:00 CEST 2026')
        self.assertFalse(self.matched([event()], [flight]))
        self.assertTrue(self.matched([event()], [flight], log_utc_offset='+02:00'))
        self.assertFalse(self.matched([event()], [flight], log_utc_offset='+00:00'))
        self.assertIn('Operator-supplied', said(review([event()], [flight], log_utc_offset='+02:00').coverage))
        self.assertTrue(self.matched([event(time='2026-04-01T10:00:00+00:00')], [flight], log_utc_offset='-05:00'),
                        'a logged zone stands')
        for wrong in ('+22:85', '2', 'CEST', '+14:30'):
            with self.assertRaisesRegex(ValueError, 'Log UTC offset'):
                review(log_utc_offset=wrong)

    @proves('STA-04')
    def test_only_one_controller_and_its_own_wall_clock(self):
        when, printed = '2026-11-19 17:30:12.472', 'Thu Nov 19 17:30:12 CET 2026'
        own = event(time=when)
        report = review([own], [recording(serial='123', incident_time=printed)], serial='123')
        self.assertEqual(len(report.incidents), 1)
        self.assertIn('same robot serial', said(report.incidents[0].observations))
        self.assertIn("controller's local wall-clock", said(report.coverage))
        self.assertTrue(report.incidents[0].association_verified)
        for metadata in ({'serial': '456'}, {}):
            self.assertFalse(self.matched([own], [recording(incident_time=printed, **metadata)], serial='123'))
        self.assertFalse(self.matched([own], [recording(serial='123', incident_time=printed)], serial='123',
                                      log_utc_offset='+05:00'))

    @proves('STA-04')
    def test_a_zone_that_names_several_offsets_still_compares_one_controllers_wall_time(self):
        printed = 'Thu Nov 19 17:30:12 EST 2026'
        flight = recording(serial='123', incident_time=printed)
        own = event(time='2026-11-19 17:30:12', uptime='0d0h1m42.0s')
        for offset in ('', '-05:00'):
            incident, = review([own], [flight], serial='123', log_utc_offset=offset).incidents
            self.assertEqual((incident.flight_names, incident.charts[0].marker_elapsed), (['flight.zip'], 2))
        self.assertFalse(self.matched([event(time='2026-11-19T22:30:12+00:00')], [flight], serial='123'),
                         'the offset of EST is not guessed')
        self.assertFalse(self.matched([own], [flight], serial='456'))

    @proves('STA-04')
    def test_a_log_without_serial_matches_provisionally_when_all_recordings_are_of_one_robot(self):
        logged = event(time='2026-11-19 17:30:12')
        first = recording(serial='123', incident_time='Thu Nov 19 17:30:12 CET 2026')
        report = review([logged], [first])
        incident, = report.incidents
        self.assertFalse(incident.association_verified)
        self.assertIn('confirm the log came from that robot', said(incident.missing_evidence))
        self.assertNotIn('same robot serial', said(incident.observations))
        self.assertIn('provisional', said(report.coverage))
        self.assertFalse(self.matched([logged], [first, recording('b.zip', serial='456',
                                                                  incident_time='Thu Nov 19 09:00:00 CET 2026')]))

    @proves('STA-04')
    def test_ambiguous_matches_stay_unmatched_and_are_named(self):
        for events, flights in (([event()], [recording(), recording('second.zip')]),
                                ([event(), event(session='log:2', uptime='5s')], [recording()])):
            report = review(events, flights)
            self.assertEqual(len(report.incidents), 3)
            self.assertFalse(any(incident.codes and incident.flight_names for incident in report.incidents))
            self.assertIn('ambiguous', said(report.coverage, report.warnings,
                                            *(incident.missing_evidence for incident in report.incidents)).lower())

    def test_the_fault_sample_comes_from_the_log_only_on_a_common_clock(self):
        flight = recording(serial='123', incident_time='Wed Apr 01 12:00:00 CEST 2026')
        logged = event(time='2026-04-01T10:00:00+00:00', uptime='0d0h1m42.0s')
        incident, = review([logged], [flight], serial='123').incidents
        self.assertEqual(incident.charts[0].marker_elapsed, 2)
        self.assertIn('Explicit fault uptime from the log', incident.window_reason)
        for changed in ([{**logged, 'uptime': '0d0h0m5.0s'}], [{**logged, 'uptime': '102'}],
                        [{**logged, 'uptime': '102ms'}],
                        [logged, {**logged, 'code': 'C153A0', 'uptime': '0d0h1m43.0s'}]):
            incident, = review(changed, [flight], serial='123').incidents
            self.assertIsNone(incident.charts[0].marker_elapsed)


class ReviewTests(unittest.TestCase):
    @proves('STA-06')
    def test_events_within_two_seconds_are_one_incident_in_order_of_their_instant(self):
        early, late = event(time='2026-04-01T12:00:00+02:00'), event('C153A0', time='2026-04-01T10:00:01+00:00')
        report = review([late, event('C174A0', time='2026-04-01T10:00:00'), early])
        self.assertEqual([incident.codes for incident in report.incidents], [['C157A0', 'C153A0'], ['C174A0']])
        self.assertIn('causal order is not established', said(report.incidents[0].observations))
        self.assertEqual(len(review([event(), event(time='2026-04-01 12:00:03')]).incidents), 2)

    @proves('STA-01')
    def test_a_repeated_log_row_counts_once_but_different_messages_are_kept(self):
        incident, = review([event(message='line 10'), event(message='line 10', source_path='/evidence/log_history.bak'),
                            event(message='line 11')]).incidents
        self.assertEqual((incident.codes, len(incident.provenance)), (['C157A0'], 2))
        self.assertIn('line 10', said(incident.observations))
        self.assertIn('line 11', said(incident.observations))

    def test_a_marker_gives_measurements_before_and_after_the_fault(self):
        incident, = review([event()], [recording(incident_uptime='102')]).incidents
        self.assertEqual(incident.charts[0].marker_elapsed, 2)
        for text in ('pre/post peak', '1/4 comparable samples', 'velocity tracking error| 1'):
            self.assertIn(text, said(incident.observations))
        self.assertIn('current exceeds the recorded envelope', said(incident.hypotheses))

    def test_without_a_marker_nothing_is_attributed_to_the_moment(self):
        incident, = review([event()], [recording()]).incidents
        self.assertEqual((incident.charts[0].marker_elapsed, incident.charts[0].scope), (None, 'Recording-level'))
        self.assertIn('not a conversion', said(incident.observations))
        self.assertIn('cannot be attributed', said(incident.missing_evidence))
        self.assertIn('not proof', said(incident.counterevidence))

    def test_a_recorded_fault_signal_marks_only_one_clear_transition(self):
        for values, expected in (([0, 0, 1, 1, 1], 2), ([1, 1, 1, 1, 1], None), ([0, 1, 0, 1, 0], None)):
            incident, = review(flights=[recording(columns={'Fault active': values})]).incidents
            self.assertEqual(incident.charts[0].marker_elapsed, expected)

    def test_a_gap_creates_no_acceleration_transition_or_marker(self):
        columns = {'Actual velocity j0 [rad/s]': [0, 0, 10, 10, 10], 'Fault active': [0, 0, 1, 1, 1]}
        for metadata in ({}, {'incident_uptime': '110'}):
            incident, = review(flights=[recording(times=(100, 101, 120, 121, 122), columns=columns,
                                                  **metadata)]).incidents
            self.assertIsNone(incident.charts[0].marker_elapsed)
            self.assertIn('peak |derived acceleration| 0', said(incident.observations))
            self.assertIn('data gaps', said(incident.missing_evidence))

    def test_inverted_current_bounds_are_reported_not_exceeded(self):
        columns = {'Actual current j0 [A]': [10] * 5, 'Current lower j0 [A]': [3] * 5, 'Current upper j0 [A]': [-3] * 5}
        incident, = review(flights=[recording(columns=columns)]).incidents
        self.assertIn('inverted', said(incident.missing_evidence))
        self.assertNotIn('exceeds', said(incident.hypotheses))

    def test_the_same_code_reads_differently_with_different_motion(self):
        times = [100 + index / 4 for index in range(9)]
        common = {'Target velocity j0 [rad/s]': [1] * 9, 'Current lower j0 [A]': [-3] * 9,
                  'Current upper j0 [A]': [3] * 9}
        quiet, stop = (review([event()], [recording(times=times, incident_uptime='101.5', columns={
            **common, 'Actual velocity j0 [rad/s]': velocity, 'Actual current j0 [A]': current})]).incidents[0]
                       for velocity, current in (([1] * 9, [1] * 9), ([1] * 6 + [0] * 3, [1] * 6 + [5] * 3)))
        self.assertIn('stays within', said(quiet.observations))
        self.assertIn('consistent with stopping', said(stop.observations))
        self.assertIn('coincide', stop.actions[0])
        self.assertNotEqual(quiet.actions[0], stop.actions[0])

    def test_no_channels_are_missing_evidence(self):
        incident, = review(flights=[recording(columns={})]).incidents
        self.assertIn('No usable joint', said(incident.missing_evidence))

    def test_the_narrative_tells_each_fact_once(self):
        incident = Incident(observations=['Recorded 2 A.', 'Recorded 2 A.', 'Recorded 3 A.'],
                            hypotheses=['Recorded 2 A.', 'Contact is possible.'])
        self.assertEqual(incident.sections(), [('What the evidence shows', ['Recorded 2 A.', 'Recorded 3 A.']),
                                               ('Possible contributors', ['Contact is possible.'])])


class GuidanceTests(unittest.TestCase):
    def assertSays(self, texts, wanted, unwanted=None):
        self.assertIn(wanted, said(texts))
        if unwanted:
            self.assertNotIn(unwanted, said(texts))

    def test_advice_follows_the_code_and_its_subtype(self):
        for code in ('C158A2', 'C159A5:6'):
            result = guidance_for_codes([code])
            self.assertSays(result['hypotheses'], 'configured payload of zero')
            self.assertSays(result['counterevidence'], 'not itself proof')
        self.assertSays(guidance_for_codes(['C171A1', 'C171A10'])['actions'], 'larger radius', 'smaller radius')
        self.assertSays(guidance_for_codes(['C171A11'])['actions'], 'smaller radius')
        family = guidance_for_codes(['C171'])
        self.assertSays(family['counterevidence'], 'C171 alone does not establish', 'larger radius')
        self.assertSays(guidance_for_codes(['C154'])['actions'], 'straight TCP path')
        limits = guidance_for_codes(['C150', 'C151', 'C152'])
        self.assertSays(limits['actions'], 'Preserve the risk-assessed limits')
        self.assertEqual(len(limits['references']), 3)

    def test_mixed_codes_keep_distinct_advice_once(self):
        result = guidance_for_codes(['C153A0', 'C157A2', 'C163A2', 'C174A8', 'C174A8'])
        self.assertSays(result['actions'], 'qualified UR service')
        for field in ('hypotheses', 'actions', 'counterevidence', 'references'):
            self.assertEqual(len(result[field]), len(set(result[field])))

    @proves('STA-06')
    def test_an_unknown_code_gets_no_invented_meaning(self):
        result = guidance_for_codes(['C1570A1', 'prefix C157A1', 'C999A0'])
        self.assertFalse(result['hypotheses'])
        self.assertSays(result['counterevidence'], 'no validated')
        self.assertSays(result['actions'], 'complete error message')


if __name__ == '__main__':
    unittest.main()
