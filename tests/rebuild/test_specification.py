import unittest

from tests.spec import proven_ids, proves, scenario_ids


class SpecificationTests(unittest.TestCase):
    @proves('NFR-15')
    def test_every_scenario_is_proven_and_every_proof_names_a_scenario(self):
        scenarios, proven = scenario_ids(), proven_ids()
        self.assertEqual(sorted(set(proven) - scenarios), [], 'tests name unknown scenarios')
        self.assertEqual(sorted(scenarios - set(proven)), [], 'scenarios without a test')
