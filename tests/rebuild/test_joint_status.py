from dataclasses import replace
import unittest

from armchair.domain.incident_review import review_incidents
from armchair.domain.incidents import DiagnosticReport, Incident, JointEvidence, ProgramEvidence
from armchair.domain.joint_status import build_robot_status
from armchair.domain.robots import JOINTS
from tests.rebuild.evidence import event, log, recording
from tests.spec import proves

COMPLETE = JointEvidence('Base', 'one.zip', sample_count=5, channels=['position', 'velocity', 'current'],
                         current_comparable_samples=5, current_both_bound_samples=5)


def status_of(events=(), flights=()):
    return build_robot_status(review_incidents([log(*events)], list(flights)))


def said(texts):
    return ' '.join(texts)


class JointStatusTests(unittest.TestCase):
    def joint(self, status, name='Base'):
        return next(joint for joint in status.joints if joint.joint == name)

    def measured(self, *evidence, **report):
        incident = Incident(id='REC-001', joint_evidence=list(evidence))
        return self.joint(build_robot_status(DiagnosticReport(**{'log_source_count': 1, 'incidents': [incident],
                                                                 **report})))

    @proves('STA-05')
    def test_without_evidence_all_six_joints_are_not_assessed(self):
        status = build_robot_status(DiagnosticReport())
        self.assertEqual([(joint.joint, joint.status) for joint in status.joints],
                         [(name, 'Not assessed') for name in JOINTS])
        self.assertEqual(status.overall_status, 'Insufficient evidence')
        self.assertIn('do not contain enough', said(status.assessment))

    @proves('STA-05')
    def test_good_needs_complete_evidence(self):
        good = self.measured(COMPLETE)
        self.assertEqual(good.status, 'Good')
        self.assertIn('does not establish present mechanical condition', good.summary)
        for evidence in ([replace(COMPLETE, current_both_bound_samples=4)], [replace(COMPLETE, has_gaps=True)],
                         [replace(COMPLETE, channels=['velocity', 'current'])],
                         [COMPLETE, JointEvidence('Base', 'two.zip', sample_count=5, channels=['velocity'])]):
            self.assertEqual(self.measured(*evidence).status, 'Limited evidence')
        self.assertEqual(self.measured(COMPLETE, warnings=['One file could not be read']).status, 'Limited evidence')
        self.assertEqual(self.measured(COMPLETE, log_source_count=0).status, 'Limited evidence')

    @proves('STA-05')
    def test_missing_bounds_and_temperatures_are_never_a_pass(self):
        for columns in ({'Actual velocity j0 [rad/s]': [0] * 5, 'Actual current j0 [A]': [1] * 5},
                        {'Temperature j0 [C]': [30, 31, 32, 33, 34]}):
            self.assertEqual(self.joint(status_of(flights=[recording(columns=columns)])).status, 'Limited evidence')
        self.assertIn('no current-limit check', said(self.joint(status_of(flights=[recording(columns={
            'Actual velocity j0 [rad/s]': [0] * 5, 'Actual current j0 [A]': [1] * 5})])).limitations))

    @proves('STA-05')
    def test_a_fault_code_is_not_called_a_joint_failure(self):
        self.assertEqual(status_of([event()], [recording()]).overall_status, 'Monitor')
        status = status_of([event(), event(time='2026-04-02 09:00:00')], [recording()])
        self.assertEqual(status.overall_status, 'Attention required')
        self.assertIn('Controller warnings recur on Base.', status.assessment[0])
        self.assertIn('does not establish that the joints need replacement', said(status.assessment))
        self.assertIn('do not establish that the joint is damaged', status.joints[0].summary)
        self.assertIn('match is provisional', said(status.joints[0].limitations))

    def test_one_critical_event_is_not_said_to_recur(self):
        status = status_of([event('C163A0')])
        self.assertIn('Controller warnings were logged for Base.', status.assessment[0])

    def test_each_joint_keeps_its_own_codes_in_a_shared_burst(self):
        status = status_of([event(), event('C174A2', joint='Elbow')])
        self.assertIn('collision', self.joint(status).summary)
        self.assertNotIn('torque-demand', self.joint(status).summary)
        self.assertIn('torque-demand', self.joint(status, 'Elbow').summary)
        self.assertEqual(self.joint(status, 'Wrist 1').status, 'Limited evidence')
        shared = [action for action in status.actions if 'at the affected motion stage:' in action]
        self.assertEqual(len(shared), 1, 'one motion review for both joints')
        self.assertIn('Review Base, Elbow', shared[0])
        self.assertTrue(any(action.startswith('Review Elbow at')
                            for action in self.joint(status, 'Elbow').recommendations))

    def test_only_a_matched_recording_supports_a_joint_warning(self):
        matched = self.joint(status_of([event()], [recording()]))
        self.assertIn('associated recording also contains current outside', matched.summary)
        self.assertIn('link is provisional because source robot identity is unverified', matched.summary)
        unmatched = self.joint(status_of([event()], [recording(incident_time='2026-04-02 12:00:00')]))
        self.assertIn('No matched joint telemetry', unmatched.summary)

    def test_a_recorded_excursion_without_a_log_is_watched(self):
        status = build_robot_status(review_incidents([], [recording()]))
        self.assertEqual(self.joint(status).status, 'Monitor')
        self.assertIn('No validated joint-specific fault', self.joint(status).summary)
        self.assertIn('Controller log coverage is unavailable.', self.joint(status).limitations)
        self.assertEqual(self.joint(status, 'Elbow').status, 'Not assessed')

    @proves('STA-06')
    def test_unknown_and_controller_codes_never_become_a_joint_fault(self):
        status = status_of([event('C999A0')])
        self.assertEqual((self.joint(status).status, status.overall_status),
                         ('Limited evidence', 'Controller review required'))
        self.assertIn('cannot reliably classify', self.joint(status).summary)
        for code, area in (('C171A10', 'Blend configuration and waypoint continuity'),
                           ('C152', 'Path margin to configured limits')):
            status = build_robot_status(DiagnosticReport(incidents=[Incident(id='INC-001', codes=[code])]))
            self.assertEqual([(found.area, found.program) for found in status.program_areas],
                             [(area, 'Program not identified')])
            self.assertFalse({joint.status for joint in status.joints} & {'Critical', 'Attention required', 'Monitor'})

    @proves('STA-07')
    def test_a_program_is_named_only_for_events_its_recording_matches(self):
        columns = {'Actual velocity j0 [rad/s]': [0, 1, 2, 0, 0], 'Script control line': [2, 2, 3, 3, 4]}
        flight = recording(columns=columns, script='# header\nmovej(a)\nmovel(b, a=2)\nstopj(2)', incident_uptime='102',
                           program='Pickup')
        area, = status_of([event('C174A0')], [flight]).program_areas
        self.assertEqual((area.program, area.area), ('Pickup', 'Move transitions and blending'))
        self.assertIn(3, area.script_lines)
        other = status_of([event('C174A0')], [recording(incident_time='2026-04-02 12:00:00', program='Other')])
        transitions = next(area for area in other.program_areas if area.area == 'Move transitions and blending')
        self.assertEqual(transitions.program, 'Program not identified')
        self.assertNotIn('Other', {spot.location for spot in other.health.hot_spots})

    def test_a_recurring_case_is_one_program_area_without_repeated_actions(self):
        case = Incident(id='INC-001', codes=['C174A0'], program_evidence=[ProgramEvidence(program='Pickup')])
        status = build_robot_status(DiagnosticReport(incidents=[case, replace(case, id='INC-002')]))
        self.assertEqual(len(status.program_areas), 1)
        self.assertEqual(len(status.actions), len(set(status.actions)))

    @proves('STA-08')
    def test_two_robots_get_no_common_status(self):
        report = review_incidents([log(event())], [recording()])
        for context in ([{'serial': 'R1'}, {'serial': 'R2'}], [{'robot_id': 'A'}, {'robot_id': 'B'}]):
            report.robot_context = context
            status = build_robot_status(report)
            self.assertEqual((status.overall_status, status.program_areas), ('Separate robot datasets', []))
            self.assertEqual({joint.status for joint in status.joints}, {'Not assessed'})
            self.assertFalse(status.health.findings)
        report.robot_context = [{'serial': 'R1', 'robot_id': 'robot-0a1b'}, {'serial': 'R1', 'robot_id': 'R1'}]
        self.assertEqual(build_robot_status(report).overall_status, 'Monitor',
            'one serial is one robot, however its files name it')

    @proves('STA-09')
    def test_the_client_texts_hold_no_paths_or_internal_limits(self):
        report = DiagnosticReport(source='/private/folder', coverage=['Memory 128 MiB; /private/source'],
                                  warnings=['/private/broken.zip: failed'], log_source_count=1)
        status = build_robot_status(report)
        text = said(status.coverage + status.assessment + status.limitations)
        self.assertNotIn('/private', text)
        self.assertNotIn('128 MiB', text)
        self.assertIn('Source warnings', text)
        dates = dict(status_of([event()]).robot_details)
        self.assertEqual(dates['Incident dates'], '2026-04-01')


if __name__ == '__main__':
    unittest.main()
