from dataclasses import replace
import unittest

from armchair.domain.installation import InstallationData
from armchair.domain.program_checks import (ACCELERATION, BLEND_OVERLAP, CATEGORIES, DIAGNOSTICS, MANUAL, OBSERVED,
                                            PAYLOAD,
                                            PAYLOAD_CHANGES, PROCESS, REFERENCES, REVIEW, TCP, TRANSITION, VELOCITY,
                                            Ref)
from armchair.domain.program_findings import program_report
from armchair.domain.program_review import review_program
from armchair.domain.program_sources import ProgramPair, LoadedProgram
from tests.rebuild.programs import script_program
from tests.spec import proves


class ProgramReviewTests(unittest.TestCase):
    def review(self, *lines, **options):
        return review_program(script_program('demo', '\n'.join(lines), saved_in='5.24.0'), **options)

    def findings(self, review, category, line=None):
        return [found for found in review.findings if found.category == category and line in (None, found.line)]

    @proves('PRG-03')
    def test_every_topic_is_checked_and_findings_name_line_value_and_reference(self):
        review = self.review('set_payload(3.6, [0,0,.1])', 'set_tcp(p[0,0,.2,0,0,0])',
                             'movel(p[0,0,0,0,0,0], a=3, v=.5, r=.01)', 'sleep(1)')
        self.assertEqual({found.category for found in review.findings}, set(CATEGORIES))
        self.assertEqual(review.counts, {'set_payload': 1, 'set_tcp': 1, 'movel': 1, 'sleep': 1})
        found, = self.findings(review, ACCELERATION)
        self.assertEqual((found.line, found.evidence), (3, 'movel(p[0,0,0,0,0,0], a=3, v=.5, r=.01)'))
        self.assertIn('a=3 m/s²', found.detail)
        self.assertEqual(REFERENCES[found.reference][0], 'UR Important Deployment Points (CB-Series/e-Series)')
        self.assertEqual(len(REFERENCES), len(Ref))
        self.assertEqual(dict(review.checklist)[ACCELERATION], REVIEW)

    @proves('PRG-03')
    def test_payload_and_tcp_values_are_checked_with_their_units(self):
        review = self.review('set_target_payload(3.6, [.001,0,.132], [.013,.013,.013,0,0,0])',
                             'set_tcp(p[0,0,.247,0,3.1414,0])',
                             'set_target_payload(-2, [0,0], [-1,0,0,0,0,0], transition_time=-1)')
        first, = self.findings(review, PAYLOAD)
        self.assertEqual(first.status, OBSERVED)
        for text in ('Mass: 3.6 kg', 'm from tool mount', 'kg·m²', 'transition_time: 0 s'):
            self.assertIn(text, first.detail)
        self.assertIn('rotation vector in rad', self.findings(review, TCP)[0].detail)
        second = self.findings(review, PAYLOAD_CHANGES, 3)[0]
        self.assertEqual(second.status, REVIEW)
        for text in ('Mass must be', 'cog: expected 3', 'Inertia is outside', 'transition_time must be'):
            self.assertIn(text, second.detail)

    @proves('PRG-05')
    def test_payloads_from_later_initializers_are_estimates(self):
        review = self.review('def program():', ' def routine():', '  set_target_payload(LOAD.FULL.M, LOAD.FULL.COG)',
                             ' end',
                             ' LOAD=struct(FULL=struct(M=6.3,COG=[0,-.01,.1]))', 'end')
        found, = self.findings(review, PAYLOAD)
        self.assertIn('Mass: 6.3 kg; cog: [0.0, -0.01, 0.1]', found.detail)
        self.assertIn('Source-definition estimate using LOAD (line 5)', found.detail)

    @proves('PRG-04')
    def test_a_missing_script_is_reported_once(self):
        review = review_program(LoadedProgram(ProgramPair('demo'), {'lastSavedIn': '5.24'}))
        self.assertTrue(all(status == MANUAL for _category, status in review.checklist))
        report = program_report(review)
        self.assertEqual((report.findings, report.values), ([], []))
        observation, = report.observations
        self.assertEqual((observation.category, len(observation.items)), ('Source files', 1))
        self.assertIn('metadata alone cannot establish', observation.items[0])

    @proves('PRG-03', 'PRG-04')
    def test_the_saved_installation_is_context_not_proof(self):
        program = replace(script_program('demo', 'movej(q)'), installation_note='URP references default',
                          installation_version='5.24.0',
                          installation=InstallationData(tcp=(0., 0., .2, 0., 0., 0.), tcp_name='tip', payload_mass=2.,
                                                        payload_cog=(0., 0., .1),
                                                        warnings=('Payload center of gravity missing',)))
        review = review_program(program)
        self.assertIn('2.0 kg', self.findings(review, PAYLOAD)[0].detail)
        self.assertIn('do not prove the physical tool', self.findings(review, PAYLOAD)[0].detail)
        self.assertIn('tip', self.findings(review, TCP)[0].detail)
        self.assertIn('not interpreted as an active speed', self.findings(review, VELOCITY)[0].detail)
        self.assertEqual(self.findings(review, ACCELERATION)[0].status, 'Within guideline',
                         'its version confirms the family')

    @proves('PRG-05')
    def test_version_two_overlaps_are_not_called_skipped_waypoints(self):
        review = self.review('motion_version_set(2)', 'movel(p[0,0,0,0,0,0], r=.2)', 'movel(p[.1,0,0,0,0,0], r=.2)')
        texts = [found.detail for found in self.findings(review, BLEND_OVERLAP)]
        self.assertTrue(any('line 1: motion_version_set(2)' in text
                            and 'must not be presented as a proven skipped waypoint' in text for text in texts))
        self.assertTrue(any('potential geometric overlap' in text and 'does not prove a skipped waypoint' in text
                            for text in texts))

    @proves('PRG-03')
    def test_small_blends_are_a_prompt_for_general_paths_only(self):
        lines = ('movel(pose, r=0)', 'movel(pose, r=.01)', 'movej(q, r=.015)', 'movep(pose, r=.002)',
                 'movel(pose, r=process_radius)')
        small = [found for found in self.review(*lines).findings if 'about 15 mm' in found.detail]
        self.assertEqual([(found.line, found.status) for found in small], [(2, MANUAL)])
        self.assertFalse(any('about 15 mm' in found.detail
                             for found in self.review(*lines, profile='Other / unconfirmed').findings))

    @proves('PRG-03')
    def test_transitions_waits_and_diagnostics(self):
        review = self.review('set_target_payload(2, [0,0,.1])',
                             'set_target_payload(3, [0,0,.1], [.1,.1,.1,0,0,0], transition_time=1.5)',
                             'set_target_payload(2, [0,0,.1], transition_time=runtime)', 'movep(pose, r=.002)',
                             'sleep(.1)',
                             'position_deviation_warning(True, .4)', 'socket_open("192.0.2.1", 1)')
        instant, timed, unknown = self.findings(review, TRANSITION)
        self.assertIn('instantaneous transition (0 s). Zero/default inertia', instant.detail)
        self.assertIn('specifies 1.5 s. Verify inertia', timed.detail)
        self.assertIn('unresolved', unknown.detail)
        process, = self.findings(review, PROCESS)
        self.assertEqual((process.line, 'controlled stopl before a required wait' in process.detail), (4, True))
        self.assertEqual([(found.line, found.status) for found in self.findings(review, DIAGNOSTICS)],
                         [(7, MANUAL), (0, MANUAL), (6, OBSERVED)])
