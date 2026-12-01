import json
import unittest

from project_receipt import ReceiptRejected, protect_dependency_outcomes


class DiagnosticTests(unittest.TestCase):
    inventory = {
        'visual-contract': {'dependsOn': [], 'timeoutSeconds': 30},
        'service-health-contract': {'dependsOn': [], 'timeoutSeconds': 30},
        'media-tests': {'dependsOn': ['visual-contract', 'service-health-contract'], 'timeoutSeconds': 120},
        'media-report': {'dependsOn': ['media-tests'], 'timeoutSeconds': 30},
        'local-tools': {'dependsOn': [], 'timeoutSeconds': 5},
    }

    def setUp(self):
        self.rows = [
            {'id': 'visual-contract', 'exitCode': 1, 'attempts': 1, 'diagnostic': 'never print me'},
            {'id': 'service-health-contract', 'exitCode': None, 'attempts': 2, 'diagnostic': 'sensitive'},
            {'id': 'media-tests', 'exitCode': None, 'attempts': 0},
            {'id': 'media-report', 'exitCode': None, 'attempts': 0},
            {'id': 'local-tools', 'exitCode': 0, 'attempts': 1},
        ]
        self.statuses = dict(zip([row['id'] for row in self.rows], ['failed', 'failed', 'not_run', 'not_run', 'passed']))

    def test_projection_has_only_reviewed_metadata(self):
        result = protect_dependency_outcomes(self.rows, self.inventory, self.statuses)
        self.assertEqual(result, {
            'failedCheckDetails': [
                {'id': 'service-health-contract', 'attempts': 2, 'reason': 'timeout', 'exitCode': None, 'timeoutSeconds': 30},
                {'id': 'visual-contract', 'attempts': 1, 'reason': 'nonzero_exit', 'exitCode': 1, 'timeoutSeconds': 30},
            ],
            'blockedCheckDetails': [
                {'id': 'media-report', 'blockedBy': ['media-tests']},
                {'id': 'media-tests', 'blockedBy': ['service-health-contract', 'visual-contract']},
            ],
        })
        self.assertNotIn('never print me', json.dumps(result))
        self.assertNotIn('sensitive', json.dumps(result))

    def test_reject_bogus_skip(self):
        self.statuses['local-tools'] = 'not_run'
        with self.assertRaisesRegex(ReceiptRejected, 'dependency_outcome_invalid'):
            protect_dependency_outcomes(self.rows, self.inventory, self.statuses)

    def test_reject_false_downstream_pass(self):
        self.statuses['media-tests'] = 'passed'
        with self.assertRaisesRegex(ReceiptRejected, 'dependency_outcome_invalid'):
            protect_dependency_outcomes(self.rows, self.inventory, self.statuses)

    def test_missing_dependency_is_a_blocker(self):
        self.statuses['service-health-contract'] = 'unavailable'
        result = protect_dependency_outcomes(self.rows, self.inventory, self.statuses)
        self.assertEqual(result['blockedCheckDetails'][1]['blockedBy'],
                         ['service-health-contract', 'visual-contract'])
        self.assertEqual([item['id'] for item in result['failedCheckDetails']], ['visual-contract'])


if __name__ == '__main__':
    unittest.main()
