import unittest

from armchair.domain.program_checks import (ACCELERATION, BLEND_OVERLAP, DISTANCE, MANUAL, OBSERVED, PAYLOAD, REVIEW,
                                            VELOCITY,
                                            WITHIN, Finding)
from armchair.domain.program_findings import SCORE_RULE, fix_for, group_findings, line_ranges, program_report
from armchair.domain.program_review import ProgramReview, review_program
from tests.rebuild.programs import script_program
from tests.spec import proves

ESTIMATE = 'Source-definition estimate using {}. Initialization order, runtime changes and execution are not proven. '


def report(*findings):
    return program_report(ProgramReview(script_program('demo', 'sync()'), [], findings, ''))


def fast(line, note='', value='3', status=REVIEW, unit='m/s²', limit='2'):
    detail = f'Configured a={value} {unit}. Exceeds user-supplied specification ≤{limit} {unit}. {note}'
    return Finding(ACCELERATION, status, detail,
                   line, f'movel(target{line}, a=speed{line})')


class ProgramFindingsTests(unittest.TestCase):
    @proves('PRG-08')
    def test_findings_are_numbered_rated_and_given_a_fix(self):
        result = report(
            Finding(DISTANCE, REVIEW, 'Zero-length move.', 5, 'movel(p)'),
            Finding(ACCELERATION, REVIEW, 'Configured a=3 m/s². Exceeds UR suggested starting value ≤2.5 m/s². '
                    'This is not a safety limit or measured acceleration.', 448, 'movel(p, a=3.0)'),
            Finding(PAYLOAD, REVIEW, 'First source occurrence; invalid mass.', 12, 'set_payload(-1)', 4),
            Finding(VELOCITY, MANUAL, 'Enter the applicable TCP velocity specification to check this value.', 20),
            Finding(ACCELERATION, WITHIN, 'Configured a=1 m/s².', 30), Finding(PAYLOAD, OBSERVED, 'Mass: 1 kg', 31))
        self.assertEqual([(found.id, found.severity, found.location) for found in result.findings],
                         [('P-01', 'High', 'Script line 12'), ('P-02', 'Medium', 'Script line 448'),
                          ('P-03', 'Low', 'Script line 5')])
        self.assertIn('Lower a to 2.5 m/s² or less (UR suggested starting value)', result.findings[1].fix)
        self.assertEqual(result.findings[1].evidence, 'Line 448: movel(p, a=3.0)')
        self.assertTrue(result.actions()[0].endswith('[P-01]'))
        self.assertEqual([observation.category for observation in result.observations], [VELOCITY])
        self.assertEqual(len(result.values), 2)

    @proves('PRG-08')
    def test_the_score_follows_the_printed_rule(self):
        self.assertIn('10 per High, 5 per Medium and 1 per Low', SCORE_RULE)
        mixed = report(Finding(PAYLOAD, REVIEW, 'a', 1), Finding(VELOCITY, REVIEW, 'b', 2),
                       Finding(DISTANCE, REVIEW, 'c', 3))
        self.assertEqual(mixed.score, 100 - 10 - 5 - 1)
        self.assertEqual(report(*(Finding(PAYLOAD, REVIEW, f'issue {n}', n) for n in range(1, 20))).score, 0)

    @proves('PRG-08')
    def test_a_program_without_issues_scores_100(self):
        clean = review_program(script_program('demo', 'set_payload(1, [0,0,.1])\nmovej(q, a=1)', saved_in='5.24'))
        self.assertEqual((program_report(clean).score, program_report(clean).findings), (100, []))

    @proves('PRG-08')
    def test_equal_findings_are_combined_with_all_their_lines_and_evidence(self):
        group, = group_findings([fast(10), fast(10), fast(20)])
        self.assertEqual(group.lines, (10, 20))
        self.assertEqual([found.evidence for found in group.findings], [fast(10).evidence, fast(20).evidence])
        self.assertEqual(line_ranges([1, 2, 3, 7, 9, 10]), '1–3, 7, 9–10')

    @proves('PRG-08')
    def test_different_values_units_limits_status_or_basis_are_never_combined(self):
        findings = [fast(1), fast(2, value='4'), fast(3, unit='rad/s²'), fast(4, status=MANUAL), fast(5, limit='1'),
                    fast(6, ESTIMATE.format('x=1.5 (line 2)')), fast(7, ESTIMATE.format('y=3 (line 3)'))]
        groups = group_findings(findings)
        self.assertEqual(len(groups), 6)
        self.assertEqual(groups[-1].assumptions, ('x=1.5 (line 2)', 'y=3 (line 3)'))

    @proves('PRG-08')
    def test_fixes_name_the_limit_that_was_exceeded(self):
        self.assertIn('Lower v to 0.5 m/s or less, or update the specification',
                      fix_for(VELOCITY, 'Configured v=0.8 m/s. Exceeds user-supplied specification ≤0.5 m/s. '))
        self.assertIn('half of each neighbouring move distance',
                      fix_for(BLEND_OVERLAP, 'Adjacent radii exceed connecting move distance'))
        self.assertIn('fraction between 0 and 1', fix_for(VELOCITY,
                                                          'Exceeds the documented OptiMove fraction range (0, 1].'))
