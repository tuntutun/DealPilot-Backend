"""Frozen-date rule maintenance tests; no internet or model calls."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Algorithm')]
import offer_interpretation
from offer_rule_retrieval import RULES, freshness, retrieve


class RuleMaintenanceTests(unittest.TestCase):
    def test_history_keeps_one_revision_known_on_observation_date(self):
        for day, expected in [('2026-12-01', '20261201'), ('2026-12-08', '20261201'),
                              ('2026-12-09', '20261209'), ('2027-01-01', '20261209'),
                              ('2027-01-08', '20261209')]:
            with self.subTest(day=day):
                rows = retrieve('JD', '购后预计返239京豆', day)
                self.assertEqual([r['id'] for r in rows], ['jd.beans.redemption.' + expected])
        self.assertEqual(retrieve('JD', '京豆', '2027-01-09'), [])

    def test_expired_latest_cannot_fall_back_to_older_more_permissive_rule(self):
        rules = copy.deepcopy(RULES)
        rules[0]['review_until'] = '2028-01-01'
        diagnostics = {}
        self.assertEqual(retrieve('JD', '京豆', '2027-01-09', rules, diagnostics), [])
        self.assertEqual(diagnostics['status'], 'expired')
        self.assertEqual(diagnostics['expired'], 1)

    def test_reason_distinguishes_missing_expired_and_not_applicable(self):
        for platform, query, day, expected in [
            ('TAOBAO_FAMILY', '淘金币88VIP', '2026-12-09', 'no_rules'),
            ('JD', '京豆', '2027-01-09', 'expired'),
            ('JD', '京豆', '2026-11-30', 'not_applicable'),
            ('JD', '京豆', 'not-a-date', 'invalid_observation_date'),
        ]:
            with self.subTest(expected=expected):
                info = {}
                self.assertEqual(retrieve(platform, query, day, diagnostics=info), [])
                self.assertEqual(info['status'], expected)
        info = {}
        future = {**RULES[-1], 'effective_from': '2026-12-20'}
        self.assertEqual(retrieve('JD', '京豆', '2026-12-09', [future], info), [])
        self.assertEqual(info['status'], 'not_applicable')

    def test_expiry_removes_reference_only_and_diagnostics_are_not_model_input(self):
        report = json.loads((ROOT / 'tests/fixtures/offer-interpretation-087.json').read_text())
        current = offer_interpretation.build(report)
        report['purchase']['baseline']['observed_at'] = '2027-01-09T10:00:00+08:00'
        report['cart_observed_at'] = '2027-01-09T10:00:00+08:00'
        diagnostics = {}
        expired = offer_interpretation.build(report, diagnostics)
        self.assertEqual(diagnostics['status'], 'expired')
        self.assertEqual(expired['baseline']['amount_minor'], current['baseline']['amount_minor'])
        self.assertEqual(expired['baseline']['savings_minor'], current['baseline']['savings_minor'])
        self.assertEqual(expired['sources'], [{k: v for k, v in s.items() if k != 'rule_reference_value'}
                                             for s in current['sources']])
        self.assertEqual(expired['rules'], [])
        self.assertNotIn('rule_diagnostics', expired)
        self.assertEqual(expired, offer_interpretation.build(report))

    def test_deadline_warning_uses_fixed_clock_and_ignores_superseded_revision(self):
        self.assertEqual([r['id'] for r in freshness('2026-12-30')], ['jd.beans.redemption.20261209'])
        self.assertEqual(freshness('2026-12-25')[0]['status'], 'current')  # exactly 14 days
        self.assertEqual(freshness('2026-12-26')[0]['status'], 'due_soon')
        self.assertEqual(freshness('2027-01-08')[0]['status'], 'due_soon')
        self.assertEqual(freshness('2027-01-09')[0]['status'], 'expired')

    def test_monitor_warns_without_failing_until_expired(self):
        spec = importlib.util.spec_from_file_location('rule_check', ROOT / 'tools/check_rule_freshness.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for day, expected_code, annotation in [('2026-12-09', 0, None),
                                              ('2026-12-26', 0, '::warning::'),
                                              ('2027-01-09', 1, '::error::')]:
            with self.subTest(day=day), contextlib.redirect_stdout(io.StringIO()) as captured:
                self.assertEqual(module.main(['--date', day]), expected_code)
            if annotation:
                self.assertIn(annotation, captured.getvalue())
            else:
                self.assertNotIn('::warning::', captured.getvalue())

    def test_source_review_is_auditable_and_not_a_platform_expiry_claim(self):
        review = json.loads((ROOT / 'docs/offer-rule-review-20261209.json').read_text())
        rule = RULES[-1]
        self.assertEqual(review['rule_id'], rule['id'])
        self.assertEqual(review['checked_at'], rule['checked_at'])
        self.assertEqual(review['review_until'], rule['review_until'])
        self.assertEqual(review['source']['url'], rule['url'])
        self.assertEqual(review['source']['html_sha256'], rule['source_sha256'])
        self.assertIn('不是京东规则失效日', review['review_until_meaning'])


if __name__ == '__main__':
    unittest.main()
