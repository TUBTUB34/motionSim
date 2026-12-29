import math
import unittest

from armchair.domain.program_checks import (ACCELERATION, BLEND_OVERLAP, DISTANCE, MANUAL, OBSERVED, REVIEW, VELOCITY,
                                            WITHIN)
from armchair.domain.program_motion import distance
from armchair.domain.program_review import CB_E_SERIES, OTHER, review_program
from armchair.domain.program_sources import calls_in
from armchair.domain.program_values import Pose, definition_estimate, resolve, source_definitions
from tests.rebuild.programs import script_program
from tests.spec import proves


def findings(script, category, line=None, *, limits=None, profile=CB_E_SERIES):
    review = review_program(script_program('demo', script), profile, limits)
    return [found for found in review.findings if found.category == category and line in (None, found.line)]


class UnitsTests(unittest.TestCase):
    @proves('PRG-06')
    def test_units_defaults_and_argument_positions(self):
        script = '\n'.join(('movej(q, a=d2r(800))', 'movej(q, a=14)', 'movel(p, 2.5, .25, 0, .02)',
                            'movep(p, 1.2, 0.25, 0.02)', 'movej(q)',
                            'movec(p, p, 3, .5, .1)'))
        byline = {found.line: found for found in findings(script, ACCELERATION)}
        self.assertEqual([byline[line].status for line in range(1, 7)],
                         [WITHIN, REVIEW, WITHIN, WITHIN, WITHIN, REVIEW])
        self.assertIn('a=13.9626 rad/s²', byline[1].detail)
        self.assertIn('a=2.5 m/s²', byline[3].detail)
        self.assertIn('a=1.4 rad/s²', byline[5].detail)
        for line, radius in ((3, '0.02'), (4, '0.02'), (6, '0.1')):
            self.assertIn(f'r={radius} m', findings(script, BLEND_OVERLAP, line)[0].detail)

    @proves('PRG-06')
    def test_a_duration_replaces_velocity_and_acceleration(self):
        script = 'duration=2\nmovel(pose, a=99, v=99, t=duration)'
        for category in (ACCELERATION, VELOCITY):
            found, = findings(script, category, 2, limits={'tcp_velocity': 1})
            self.assertEqual(found.status, MANUAL)
            self.assertIn('t=2 s overrides a/v', found.detail)

    @proves('PRG-06')
    def test_calls_in_comments_strings_labels_and_definitions_are_not_counted(self):
        script = ('# movej(q)\ntextmsg("movel(p, a=8) # not a comment")\n$ 1 "movej(q)"\ndef movej(q):\nend\n'
                  'movel(\n pose_trans(p[0,0,0,0,0,0], p[1,0,0,0,0,0]),\n'
                  ' a=3, # speedj(q), "\n r=0.02)\ntextmsg(\'it\\\'s sync()\')\nsync()')
        self.assertEqual([(call.name, call.line) for call in calls_in(script)], [('movel', 6), ('sync', 11)])
        self.assertIn('a=3 m/s²', findings(script, ACCELERATION)[0].detail)
        self.assertIn('r=0.02 m', findings(script, BLEND_OVERLAP)[0].detail)
        with self.assertRaisesRegex(ValueError, 'Unclosed movej call at line 2'):
            calls_in('sync()\nmovej(q')

    @proves('PRG-03', 'PRG-06')
    def test_speed_vectors_fractions_and_servo_commands(self):
        script = ('speedj([0,-2,0,0,0,0],3)\nspeedl([.3,.4,0,0,0,1],2,aRot=-1)\n'
                  'optimovej(q,a=1.2,v=.5)\noptimovel(pose,a=.5,v=2)\n'
                  'servoj(q,a=999,v=999)')
        limits = {'joint_velocity': 1, 'tcp_velocity': .4}
        self.assertEqual(findings(script, VELOCITY, 1, limits=limits)[0].status, REVIEW)
        rotation, linear = findings(script, VELOCITY, 2, limits=limits)
        self.assertIn('rotational velocity magnitude=1 rad/s', rotation.detail)
        self.assertEqual((linear.status, 'v=0.5 m/s' in linear.detail), (REVIEW, True))
        self.assertIn('aRot=-1', findings(script, ACCELERATION, 2)[1].detail)
        self.assertEqual(findings(script, ACCELERATION, 3)[0].status, REVIEW)
        self.assertEqual(findings(script, VELOCITY, 4)[0].status, REVIEW)
        self.assertIn('unused', findings(script, VELOCITY, 5)[0].detail)


class LimitTests(unittest.TestCase):
    @proves('PRG-07')
    def test_own_limits_replace_the_guidance_and_are_named(self):
        script = 'movej(q, a=2, v=1)\nmovel(pose, a=1, v=.1)'
        limits = {'joint_acceleration': 1, 'joint_velocity': .5, 'tcp_acceleration': 5, 'tcp_velocity': .5}
        for category, line, status, text in ((ACCELERATION, 1, REVIEW, 'Exceeds user-supplied specification ≤1 rad/s²'),
                                             (VELOCITY, 1, REVIEW, 'Exceeds user-supplied specification ≤0.5 rad/s'),
                                             (ACCELERATION, 2, OBSERVED, 'Within user-supplied specification ≤5 m/s²'),
                                             (VELOCITY, 2, OBSERVED, 'Within user-supplied specification ≤0.5 m/s')):
            found, = findings(script, category, line, limits=limits)
            self.assertEqual(found.status, status)
            self.assertIn(text, found.detail)
        self.assertIn('UR suggested starting value ≤2.5', findings(script, ACCELERATION, 2)[0].detail)
        self.assertEqual(findings(script, VELOCITY, 2)[0].status, MANUAL)

    @proves('PRG-07')
    def test_a_limit_must_be_a_positive_number(self):
        for value in (-1, 0, math.inf, math.nan, True, '1'):
            with self.subTest(value), self.assertRaisesRegex(ValueError, 'finite positive'):
                findings('movej(q)', VELOCITY, limits={'joint_velocity': value})


class UncertaintyTests(unittest.TestCase):
    @proves('PRG-05')
    def test_values_that_flow_or_helpers_can_change_stay_unresolved(self):
        scripts = ('a=1\nif input:\n a=20\nend\nmovel(pose,a=a)', 'a=1\ndef helper(a):\n movel(pose,a=a)\nend',
                   'a=1\nmovel(pose,a=a+helper())',
                   'a=1; a=20; movel(pose,a=a)', 'a=1\nthread mutator():\n a=20\nend\nmovel(pose,a=a)',
                   'def sqrt(x):\n return 20\nend\na=sqrt(1)\nmovel(pose,a=a)',
                   'x=[1,2]\ny=x\nx[0]=20\nmovel(pose,a=y[0])')
        for script in scripts:
            with self.subTest(script):
                found, = findings(script, ACCELERATION)
                self.assertEqual(found.status, MANUAL)
                self.assertIn('unresolved', found.detail)

    @proves('PRG-05')
    def test_a_value_after_an_unknown_helper_is_only_an_estimate(self):
        for script in ('a=1\nhelper()\nmovel(pose,a=a)', 'h=run external_thread()\na=1\nmovel(pose,a=a)'):
            found, = findings(script, ACCELERATION)
            self.assertEqual(found.status, MANUAL)
            self.assertIn('Source-definition estimate using a=1', found.detail)

    @proves('PRG-05')
    def test_initializers_after_a_routine_give_labelled_estimates(self):
        script = '''def program():
  def routine():
    movel(target, v=v2*v_scale, a=a2*a_scale)
    movej(q, v=v2*v_scale, a=a2*a_scale)
  end
  a_scale=2.5
  v_scale=4
  v2=1.25
  a2=1.25
  routine()
end'''
        above, within = findings(script, ACCELERATION)
        self.assertEqual((above.status, within.status), (REVIEW, MANUAL),
                         'an estimate can fail a check but never pass it')
        self.assertIn('a=3.125 m/s²', above.detail)
        self.assertIn('Source-definition estimate using a2=1.25 (line 9), a_scale=2.5 (line 6)', above.detail)

    @proves('PRG-05')
    def test_initializers_that_may_change_are_not_used(self):
        for script in ('a=1\nif input:\n a=3\nend', 'if input:\n a=1\nend', 'a=1\ndef helper(a):\n return a\nend',
                       'a=[1,2]\nb=a\na[0]=3',
                       'a=struct(value=1)\na.value=3', 'local a=1', 'a=b*2\nb=1',
                       'def unrelated():\n a=1\nend\nmovel(target,a=a)'):
            with self.subTest(script):
                self.assertNotIn('a', source_definitions(script))
        definitions = source_definitions('scale=2\ndef d2r(x):\n return 9\nend')
        self.assertIsNone(definition_estimate('d2r(60)*scale', definitions)[0])

    @proves('PRG-05', 'NFR-10')
    def test_an_unconfirmed_family_gets_no_numeric_pass(self):
        for profile in (OTHER, 'Auto (URP version)'):
            self.assertEqual([found.status for found in findings('movej(q, a=1)', ACCELERATION, profile=profile)],
                             [MANUAL])
        self.assertEqual(findings('movej(q, a=1)', ACCELERATION)[0].status, WITHIN)

    @proves('PRG-05')
    def test_only_a_small_numeric_subset_is_evaluated(self):
        for expression in ('__import__("os").system("false")', '1e999', '2**10000000', '[1]*10000000', '1/0', 'True',
                           'x.y', 'sqrt(-1)',
                           'v.__class__', 'struct(**x)', '(' * 300 + '1' + ')' * 300, '+'.join('1' * 300), ''):
            self.assertIsNone(resolve(expression, {'v': 1.}), expression[:40])
        self.assertAlmostEqual(resolve('d2r(180)', {}), math.pi)
        self.assertEqual(resolve('v[1]*2', {'v': (1., 3.)}), 6.)
        self.assertEqual(resolve('LOAD.FULL.M', {'LOAD': resolve('struct(FULL=struct(M=6.3))', {})}), 6.3)
        self.assertEqual(resolve('p[0,0,.1,0,0,0]', {}), Pose((0., 0., .1, 0., 0., 0.)))


class GeometryTests(unittest.TestCase):
    @proves('PRG-03')
    def test_distances_and_blend_overlap(self):
        script = ('first=p[0,0,0,\n0,0,0]\nx=.03\nsecond=p[x, .04, 0, 0,0,0]\nradius=.03\n'
                  'movel(first,r=radius)\nmovel(second,r=radius)\n'
                  'movel(p[.04,.04,0,0,0,0],r=0)')
        self.assertIn('move distance=0.05 m', findings(script, DISTANCE, 7)[0].detail)
        blend, = findings(script, BLEND_OVERLAP, 7)
        self.assertEqual(blend.status, REVIEW)
        self.assertIn('Radius exceeds outgoing', blend.detail)
        self.assertIn('potential geometric overlap', blend.detail)
        self.assertIn('distance=0.06 m across 2 of 3', findings(script, DISTANCE, 0)[0].detail)

    @proves('PRG-03')
    def test_arcs(self):
        script = 'movel(p[1,0,0,0,0,0])\nmovec(p[0,1,0,0,0,0],p[-1,0,0,0,0,0],3,.5,.1)'
        self.assertIn('distance=3.14159 m', findings(script, DISTANCE, 2)[0].detail)
        far = [Pose((x, y, 0., 0., 0., 0.)) for x, y in ((1e100, 0.), (0., 1e100), (-1e100, 0.))]
        self.assertAlmostEqual(distance(far[0], far[2], far[1]) / 1e100, math.pi)
        self.assertIsNone(distance(far[0], far[2], far[0]))

    @proves('PRG-05')
    def test_joint_moves_runtime_poses_and_branches_have_no_distance(self):
        for script, moves in (('q=[0,0,0,0,0,0]\nmovej(q,r=.1)\nmovej([1,0,0,0,0,0],r=.1)', 2),
                              ('movel(pose,r=radius)\nmovel(other)', 2),
                              ('movel(p[0,0,0,0,0,0])\nif input:\n movel(p[.01,0,0,0,0,0],r=.1)\nend\nmovel(p[.02,0,0,0,0,0])', 3),
                              ('if input:\n movel(p[0,0,0,0,0,0],r=.05)\nelse:\n movel(p[0,.04,0,0,0,0],r=.05)\nend',
                               2),
                              ('movel(target)\ntarget=runtime()\nmovel(pose_trans(target,p[.01,0,0,0,0,0]))', 2),
                              ('movel(get_actual_tcp_pose())\nmovel(pose_trans(get_actual_tcp_pose(),p[.01,0,0,0,0,0]))', 2)):
            with self.subTest(script):
                self.assertTrue(all(found.status == MANUAL for found in findings(script, DISTANCE)))
                self.assertIn(f'across 0 of {moves}', findings(script, DISTANCE, 0)[0].detail)
                self.assertNotIn(REVIEW, [found.status for found in findings(script, BLEND_OVERLAP)])

    @proves('PRG-05')
    def test_a_rigid_offset_of_one_named_pose_has_a_distance(self):
        script = 'movel(pick, r=.0025)\nmovel(pose_trans(pick, p[0,-.021,.042,0,0,0]), r=.0025)'
        found, = findings(script, DISTANCE, 2)
        self.assertIn('distance=0.0469574 m', found.detail)
        self.assertIn('runtime pose stability', found.detail)
        self.assertIn('Adjacent radii total=0.005 m', findings(script, BLEND_OVERLAP, 2)[0].detail)
