from datetime import datetime
import unittest

from armchair.domain.arm_health import INFERENCE, NO_RECORDING, UR_DOCUMENTED, build_arm_health
from armchair.domain.event_classes import CLASSES, METHOD, trend
from armchair.domain.incidents import DiagnosticReport, ProgramEvidence
from armchair.domain.robots import JOINTS
from tests.rebuild.evidence import burst
from tests.spec import proves

SCORES = dict.fromkeys(JOINTS, 'Good')


def health_of(*incidents, statuses=SCORES, **report):
    return build_arm_health(DiagnosticReport(incidents=list(incidents), log_source_count=1, **report), statuses)


class ArmHealthTests(unittest.TestCase):
    @proves('STA-05', 'STA-06')
    def test_findings_group_by_class_and_joint_and_rate_the_joint_by_the_worst(self):
        health = health_of(burst(1, 'C157A2', '07-01', 'Elbow'), burst(2, 'C157A2', '08-01', 'Elbow'),
                           burst(3, 'C157A0', '09-01', 'Base'),
                           burst(4, 'C264A1', '09-02'), burst(5, 'C163A3', '09-03', 'Wrist 1'))
        found = {finding.title: (finding.count, finding.severity, finding.period) for finding in health.findings}
        self.assertEqual(found['Collision detection · Elbow'], (2, 'High', '2026-07-01 to 2026-08-01'))
        self.assertEqual(found['Collision detection · Base'], (1, 'Medium', '2026-09-01'))
        self.assertEqual(found['Uninterpreted controller codes'], (1, 'Info', '2026-09-02'))
        status = {row.joint: row.status for row in health.joints}
        self.assertEqual([status[name] for name in ('Elbow', 'Base', 'Wrist 1', 'Shoulder')],
                         ['Attention required', 'Monitor', 'Critical', 'Good'])
        self.assertEqual((health.overall, health.concerns), ('Critical', ['Elbow', 'Wrist 1']))

    @proves('STA-05')
    def test_one_code_on_two_joints_counts_for_both(self):
        stop = burst(1, 'C157A2', '07-01', 'Base')
        stop.joint_codes['Elbow'] = ['C157A2']
        health = health_of(stop)
        self.assertEqual({finding.joint for finding in health.findings}, {'Base', 'Elbow'})
        self.assertFalse([row.joint for row in health.joints if row.joint in ('Base', 'Elbow') and row.status == 'Good'])

    @proves('STA-05')
    def test_a_joint_the_records_cannot_assess_is_never_good(self):
        health = health_of(burst(1, 'C157A2', '07-01', 'Elbow'),
                           statuses={**SCORES, 'Base': 'Limited evidence', 'Wrist 2': 'Not assessed'})
        status = {row.joint: row.status for row in health.joints}
        self.assertEqual((status['Base'], status['Wrist 2'], status['Shoulder']),
                         ('Limited evidence', 'Not assessed', 'Good'))

    @proves('STA-06')
    def test_a_rising_trend_raises_low_and_medium_one_level(self):
        self.assertIn('Rising trend moves up one level', ' '.join(METHOD))
        rising, = health_of(burst(1, 'C171A11', '07-01'), *(burst(day, 'C171A11', f'11-{day:02d}')
                                                            for day in range(2, 7))).findings
        self.assertEqual((rising.trend, rising.severity, rising.basis), ('Rising', 'High', INFERENCE))
        steady, = health_of(*(burst(month, 'C171A11', f'{month:02d}-01') for month in range(7, 11))).findings
        self.assertEqual((steady.trend, steady.severity, steady.basis), ('Stable', 'Medium', UR_DOCUMENTED))
        high, = health_of(burst(1, 'C157A2', '07-01', 'Elbow'),
                          *(burst(day, 'C157A2', f'11-{day:02d}', 'Elbow') for day in range(2, 7))).findings
        self.assertEqual((high.trend, high.severity), ('Rising', 'High'), 'High is not raised')

    @proves('STA-06')
    def test_a_trend_needs_four_events(self):
        start, end = datetime(2026, 1, 1), datetime(2026, 12, 31)
        early, late = datetime(2026, 2, 1), datetime(2026, 11, 1)
        for times, expected in (([late] * 3, 'Too few'), ([late] * 4, 'Rising'), ([early] * 4, 'Falling'),
                                ([early] * 2 + [late] * 2, 'Stable')):
            self.assertEqual(trend(times, start, end)[0], expected)

    def test_a_payload_note_is_part_of_a_stop(self):
        health = health_of(burst(1, 'C162A0', '07-01'), burst(2, 'C162A0', '08-01'))
        self.assertIn('the controller named the payload', health.findings[0].what)
        self.assertNotIn('Controller', health.hot_spots[0].types.split('(')[1])

    @proves('STA-07')
    def test_a_hot_spot_names_program_lines_and_related_program_checks(self):
        located = burst(1, 'C157A2', '07-01', 'Elbow', flight_names=['rec.zip'], program_evidence=[
            ProgramEvidence(program='Cell_Main', scope='Incident window', script_lines=[8, 9, 10], marker_line=9)])
        checks = [dict(program='Cell_Main', recording='rec.zip', score=85, findings=[
            dict(id='P-01', severity='Medium', category='Acceleration recommendations', location='Script line 9',
                 issue='a=3'),
            dict(id='P-02', severity='Medium', category='Blend radius overlap', location='Script line 12', issue='r')])]
        health = health_of(located, burst(2, 'C157A2', '08-01', 'Elbow'), program_checks=checks)
        spots = {spot.location: spot for spot in health.hot_spots}
        self.assertEqual(spots['Cell_Main'].where, 'Cell_Main · stopped at script lines 9')
        self.assertEqual((spots['Cell_Main'].program_refs, spots['Cell_Main'].findings), (['P-01'], ['F-01']))
        self.assertIn('P-01 acceleration recommendations', health.program[0])
        self.assertEqual((spots[NO_RECORDING].where, spots[NO_RECORDING].program_refs), (NO_RECORDING, []))
        self.assertEqual(health.findings[0].where, 'Cell_Main ×1, 1 not placed')
        located.program_evidence[0].marker_line = None
        self.assertEqual(health_of(located).hot_spots[0].where, 'Cell_Main · stop line not known; script lines '
                                                                'recorded: 8–10')

    @proves('STA-09')
    def test_recommendations_are_split_by_who_acts_on_them(self):
        health = health_of(burst(1, 'C157A2', '07-01', 'Elbow'), burst(2, 'C163A2', '08-01', 'Elbow'))
        groups = dict(health.recommendations)
        self.assertEqual(list(groups), ['Program changes', 'Maintenance and hardware', 'Application and environment',
                                        'Further data needed', 'Monitoring'])
        self.assertTrue(any(CLASSES['Collision detection'].program in text for text in groups['Program changes']))
        self.assertTrue(any('F-01' in text for text in groups['Maintenance and hardware']))


if __name__ == '__main__':
    unittest.main()
