"""Upgrade saved evidence without background model replay or stale reuse."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_offer_interpretation as original
import guided_interpretation as jobs
import offer_interpretation as output
import offer_fingerprint_v1 as legacy
import offer_history


def report():
    return json.loads((Path(__file__).parent / 'fixtures/output-regression-088.json').read_text())['taobao']


class HistoryTests(unittest.TestCase):
    setUp = original.BackgroundTests.setUp
    tearDown = original.BackgroundTests.tearDown
    flush = original.BackgroundTests.flush

    def legacy_task(self, state='ready'):
        value = report()
        data = legacy.build(value)
        old = {**data, **original.answer(data), 'state': state}
        self.store.task['context']['platform_reports'] = {'source': value}
        self.store.task['result'] = {'platform_reports': {'source': copy.deepcopy(value)}}
        self.store.task['context']['offer_interpretations'] = {
            'source': {'fingerprint': legacy.fingerprint(value), 'result': old}}
        return value, old

    def test_frozen_projection_matches_published_088_fixture_hash(self):
        self.assertEqual(legacy.fingerprint(report()), '5ba63fac80e65da57840476d8031ddc9cdbbd56c862143d2b266fd40877bb4fa')

    def test_upgrade_regroups_saved_rows_without_repeating_editor(self):
        value, old = self.legacy_task()
        for _ in range(3):
            jobs.resume(self.runtime, 't')
        self.assertEqual(self.queued, [])
        self.engine.call.assert_not_called()
        saved = self.store.task['context']['offer_interpretations']['source']
        self.assertEqual(saved['evidence_digest'], output.fingerprint(value))
        result = self.store.task['result']['platform_reports']['source']['interpretation']
        self.assertEqual(result['state'], 'ready')
        self.assertEqual(result['identity'], old['identity'])
        self.assertEqual(result['baseline']['amount_minor'], 799900)
        self.assertIsNone(result['baseline']['savings_minor'])
        self.assertEqual(len(result['sources']), 7)
        self.assertEqual(result['presentation_version'], output.PRESENTATION_VERSION)
        self.assertFalse(any('已读取此项优惠' in row['description'] for row in result['rows']))
        self.assertEqual(self.store.task['status'], 'COMPLETED')

    def test_legacy_pending_and_fallback_settle_without_retry(self):
        for state in ('pending', 'fallback'):
            self.legacy_task(state)
            jobs.resume(self.runtime, 't')
            self.assertEqual(self.queued, [])
            self.assertEqual(self.store.task['context']['offer_interpretations']['source']['result']['state'], 'fallback')

    def test_changed_old_evidence_still_starts_one_new_editor(self):
        for change in ('cart_frame_ref', 'offer', 'amount'):
            with self.subTest(change=change):
                value, _ = self.legacy_task()
                if change == 'cart_frame_ref':
                    value['cart_frame_ref'] = 'new-capture'
                elif change == 'offer':
                    value['purchase']['offer_ledger'][0]['source_text'] += '；仅限指定用户'
                else:
                    value['purchase']['baseline']['amount_minor'] = 700000
                jobs.resume(self.runtime, 't')
                self.assertEqual(len(self.queued), 1)
                self.flush()
                jobs.resume(self.runtime, 't')
                self.assertEqual(self.queued, [])

    def test_new_cache_is_independent_of_output_grouping_and_rule_updates(self):
        self.legacy_task()
        jobs.resume(self.runtime, 't')
        before = copy.deepcopy(self.store.task)
        with patch.object(output, 'build', side_effect=AssertionError('projection not evidence')):
            jobs.resume(self.runtime, 't')
            jobs.project(self.store.task['context'])
        self.assertEqual(self.queued, [])
        self.assertEqual(self.store.task, before)

    def test_saved_rules_and_reference_values_do_not_refresh_on_upgrade(self):
        value, old = self.legacy_task()
        old['rules'] = [{'id': 'historical-rule', 'text': 'original rule snapshot'}]
        old['sources'][0]['rule_reference_value'] = {'amount_minor': 0, 'rule_id': 'historical-rule', 'label': 'historical value'}
        jobs.resume(self.runtime, 't')
        result = self.store.task['context']['offer_interpretations']['source']['result']
        self.assertEqual(result['rules'], old['rules'])
        self.assertTrue(any(s.get('rule_reference_value', {}).get('rule_id') == 'historical-rule' for s in result['sources']))
        self.assertEqual(self.queued, [])

    def test_unknown_old_cache_is_history_not_current_price_or_model_trigger(self):
        value, old = self.legacy_task()
        old['baseline']['amount_minor'] = 1
        saved = self.store.task['context']['offer_interpretations']['source']
        saved['fingerprint'] = 'unknown-old-format'
        jobs.resume(self.runtime, 't')
        migrated = self.store.task['context']['offer_interpretations']['source']
        self.assertEqual(migrated['historical_result']['baseline']['amount_minor'], 1)
        self.assertEqual(migrated['result']['baseline']['amount_minor'], 799900)
        self.assertEqual(migrated['result']['identity']['status'], 'unknown')
        self.assertEqual(self.queued, [])
        value = self.store.task['context']['platform_reports']['source']
        value['cart_frame_ref'] = 'newer-capture'
        jobs.resume(self.runtime, 't')
        self.assertEqual(len(self.queued), 1)

    def current_fingerprint_old_presentation(self, state='fallback'):
        value = report()
        data = output.build(value)
        old = {**data, 'state': state, 'rows': [
            {'source_ids': [s['id']], 'title': s['title'], 'description': s['text'], 'condition': ''}
            for s in data['sources']]}
        old['identity'] = {'status': 'unknown', 'reason': 'historical identity'}
        old['rules'] = [{'id': 'historical-rule', 'text': 'historical rule snapshot'}]
        old['sources'][0]['rule_reference_value'] = {'amount_minor': 0, 'rule_id': 'historical-rule', 'label': 'old reference'}
        digest = output.fingerprint(value)
        self.store.task['context']['platform_reports'] = {'source': value}
        self.store.task['result'] = {'platform_reports': {'source': copy.deepcopy(value)}}
        self.store.task['context']['offer_interpretations'] = {'source': {
            'fingerprint': digest, 'evidence_digest': digest, 'result': old}}
        return old

    def test_089_cached_fallback_and_ready_locally_shorten_once_without_editor(self):
        for state in ('fallback', 'ready', 'pending'):
            with self.subTest(state=state):
                old = copy.deepcopy(self.current_fingerprint_old_presentation(state))
                jobs.resume(self.runtime, 't')
                migrated = self.store.task['context']['offer_interpretations']['source']
                result = migrated['result']
                self.assertEqual(result['presentation_version'], 2)
                self.assertEqual(result['identity'], old['identity'])
                self.assertEqual(result['rules'], old['rules'])
                self.assertEqual(result['baseline'], old['baseline'])
                self.assertEqual(result['membership'], '')
                self.assertEqual(result['sources'][0]['rule_reference_value'], old['sources'][0]['rule_reference_value'])
                self.assertFalse(any(r['description'] == old['sources'][0]['text'] for r in result['rows']))
                before = copy.deepcopy(self.store.task)
                for _ in range(3):
                    jobs.resume(self.runtime, 't')
                    jobs.project(self.store.task['context'])
                self.assertEqual(self.store.task, before)
                self.assertEqual(self.queued, [])
                self.engine.call.assert_not_called()

    def test_089_cache_with_new_evidence_still_calls_editor_exactly_once(self):
        self.current_fingerprint_old_presentation()
        self.store.task['context']['platform_reports']['source']['cart_frame_ref'] = 'new-cart'
        jobs.resume(self.runtime, 't')
        self.assertEqual(len(self.queued), 1)
        self.flush()
        for _ in range(3):
            jobs.resume(self.runtime, 't')
        self.assertEqual(self.queued, [])
        self.engine.call.assert_called_once()

    def test_reprojection_does_not_accept_local_fallback_as_valid_old_editor(self):
        data = output.build(report())
        source = copy.deepcopy(data['sources'][0])
        source['originals'].append('previous alias')
        old = {**copy.deepcopy(data), 'state': 'ready', 'sources': [
            copy.deepcopy(source), {**copy.deepcopy(source), 'id': 'old-alias', 'text': 'previous alias'}],
            'rows': [
                {'source_ids': [source['id']], 'title': '旧优惠', 'description': '再省999999元', 'condition': ''},
                {'source_ids': ['old-alias'], 'title': '已有优惠说明', 'description': '先确认适用条件再使用。', 'condition': ''}]}
        result = offer_history._reproject(old, {**data, 'sources': [source]})
        self.assertEqual(result['rows'][0]['title'], '已有优惠说明')
        self.assertNotIn('999999', json.dumps(result['rows'], ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
