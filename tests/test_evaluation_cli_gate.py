"""Exercise the process contract, so a red score cannot leave CI green."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_evaluation_core import case, candidate
from test_evaluation_dataset import passed_judge
from evaluation.dataset import canonical, freeze, read_json
from evaluation.judge import PROMPT_SHA256
from evaluation.runner import gate_exit_code, main

ROOT = Path(__file__).resolve().parents[1]


class EvaluationCliGateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.manifest = self.root / 'manifest.json'
        freeze([case()], self.manifest, 'cli-gate-fixture', PROMPT_SHA256)

    def score(self, value):
        source, output = self.root / 'candidate.json', self.root / 'score.json'
        source.write_bytes(canonical(value))
        env = {k: v for k, v in os.environ.items() if k not in {'ARK_API_KEY', 'EVAL_JUDGE_ENDPOINT'}}
        result = subprocess.run([sys.executable, '-B', '-m', 'evaluation', 'score',
            '--manifest', str(self.manifest), '--case', 'example', '--candidate', str(source),
            '--output', str(output)], cwd=ROOT, env=env, capture_output=True, text=True)
        return result, read_json(output) if output.exists() else None

    def test_wrong_amount_saves_failed_report_and_exits_two(self):
        value = candidate(); value['reading']['threshold_minor'] = 5000
        result, report = self.score(value)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(report['assessment'], 'fail')
        self.assertTrue(report['deterministic']['critical_failures'])

    def test_correct_fixture_without_judge_is_not_a_successful_release(self):
        result, report = self.score(candidate())
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(report['assessment'], 'not_evaluated')
        self.assertEqual(report['release_verdict'], 'ineligible')

    def test_missing_delivered_output_does_not_pass(self):
        value = candidate(); del value['delivered_output']
        result, report = self.score(value)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(report['deterministic']['stages']['delivered_output']['status'], 'not_evaluated')

    def test_saved_score_cannot_be_overwritten(self):
        self.score(candidate())
        before = (self.root / 'score.json').read_bytes()
        result, _ = self.score(candidate())
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / 'score.json').read_bytes(), before)

    def test_only_verified_release_pass_is_zero(self):
        self.assertEqual(gate_exit_code({'assessment': 'pass', 'release_verdict': 'pass'}), 0)
        for verdict in ('ineligible', 'needs_review', 'not_evaluated', None):
            self.assertEqual(gate_exit_code({'assessment': 'pass', 'release_verdict': verdict}), 3)
        self.assertEqual(gate_exit_code({'assessment': 'fail', 'release_verdict': 'ineligible'}), 2)

    def test_judge_command_does_not_treat_fixture_semantic_pass_as_release_pass(self):
        c, value = case(), candidate()
        source, output = self.root / 'candidate.json', self.root / 'judge.json'
        source.write_bytes(canonical(value))
        with patch('evaluation.runner.call_judge', return_value=(passed_judge(c, value), {'mode': 'live'})):
            code = main(['judge', '--manifest', str(self.manifest), '--case', 'example',
                '--candidate', str(source), '--output', str(output),
                '--endpoint', 'https://example.invalid/chat', '--model', 'test-fixture'])
        self.assertEqual(code, 3)
        self.assertEqual(read_json(output)['scorecard']['assessment'], 'pass')
        self.assertEqual(read_json(output)['scorecard']['release_verdict'], 'ineligible')


if __name__ == '__main__':
    unittest.main()
