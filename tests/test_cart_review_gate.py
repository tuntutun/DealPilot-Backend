"""Cart quotes are gated by the facts their price depends on (0.5.23)."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Algorithm'))
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from dealpilot_algorithm.quote_review import cart_review_feedback, cart_review_gate
from dealpilot_algorithm.workflow import AlgorithmWorkflow

CART = {'target_found': True, 'selected_target_only': True, 'selected_count': 1, 'quantity': 1,
        'total_minor': 2164400, 'product_title': 'MacBook Pro', 'shop': 'Apple Store 官方旗舰店',
        'configuration': [], 'price_label': '平台加补后', 'condition_flags': ['领国家补贴后']}


def macbook_review(identity=True):
    """The review seen on the phone: details missing from the cart row and a subsidy label."""
    return {'status': 'SUCCESS', 'summary': '标题缺少14英寸，国补状态不明确',
            'missing_fields': ['屏幕尺寸明确标识', '内存容量', '硬盘容量'],
            'conflicts': ["候选标题含'14英寸'而购物车行标题仅显示'MacBook Pro'",
                          "预期价格标签为'国补后'而购物车显示'平台加补后'"],
            'evidence_refs': [],
            'data': {'verdict': 'CONFLICT', 'blocking': True, 'target_identity_supported': identity,
                     'configuration_supported': False, 'quantity_supported': True, 'total_supported': True,
                     'selected_target_only': True, 'conditional_price': True, 'conditions': ['国补'],
                     'issues': ["商品标题缺失'14英寸'关键规格标识", '国补状态不明确导致最终支付价格存疑',
                                '具体内存硬盘配置未在列表展示'], 'candidate_issues': []}}


class GateTests(unittest.TestCase):
    def test_missing_cart_details_and_subsidy_labels_no_longer_block(self):
        gate = cart_review_gate(CART, macbook_review(), 1)
        self.assertTrue(gate['passed'])
        self.assertEqual(gate['identity_source'], 'REVIEW')
        self.assertIn('内存容量', gate['unverified'])

    def test_an_open_identity_asks_one_question_and_the_user_can_answer_it(self):
        gate = cart_review_gate(CART, macbook_review(identity=False), 1)
        self.assertFalse(gate['passed'])
        self.assertEqual(len(gate['blocking']), 1)
        feedback = cart_review_feedback(CART, macbook_review(identity=False), gate)
        self.assertEqual(feedback['issues'], gate['blocking'])
        self.assertEqual(feedback['missing_fields'], [])
        self.assertIn('直接点继续', feedback['next_step'])
        confirmed = cart_review_gate(CART, macbook_review(identity=False), 1, user_confirmed_identity=True)
        self.assertTrue(confirmed['passed'])
        self.assertEqual(confirmed['identity_source'], 'USER')

    def test_numbers_and_selection_always_need_screenshot_evidence(self):
        for field in ('quantity_supported', 'total_supported', 'selected_target_only'):
            review = macbook_review()
            review['data'][field] = False
            gate = cart_review_gate(CART, review, 1, user_confirmed_identity=True)
            self.assertFalse(gate['passed'], field)
            feedback = cart_review_feedback(CART, review, gate)
            self.assertEqual(feedback['conflicts'], [])
            self.assertEqual(feedback['summary'], '')
        self.assertFalse(cart_review_gate({**CART, 'selected_count': 2}, macbook_review(), 1)['passed'])
        self.assertFalse(cart_review_gate({**CART, 'quantity': 2}, macbook_review(), 1)['passed'])
        self.assertFalse(cart_review_gate({**CART, 'total_minor': None}, macbook_review(), 1)['passed'])

    def test_legacy_feedback_is_unchanged_without_a_gate(self):
        feedback = cart_review_feedback(CART, macbook_review())
        self.assertEqual(feedback['category'], 'CONFLICT')
        self.assertEqual(len(feedback['missing_fields']), 3)


class Flow(AlgorithmWorkflow):
    def __init__(self, review):
        self.store = mock.Mock()
        self.store.get_task.return_value = {'input': {'quantity': 1}}
        self.review = review
        self.handoffs = []

    def _extract_cart(self, *args):
        return {'observation_id': 'cart-frame'}, {'missing_fields': []}, copy.deepcopy(CART)

    def _call(self, role, *args):
        return copy.deepcopy(self.review)

    def _save(self, *args, **kwargs):
        pass

    def _human(self, task_id, context, generation, kind, title, instructions, stage, options=None):
        self.handoffs.append(title)
        raise RuntimeError('handoff')


class WorkflowTests(unittest.TestCase):
    def context(self):
        return {'runtime': {'side': 'SOURCE', 'stage': 'cart'}, 'source_platform': 'TAOBAO_FAMILY',
                'source_detail': {'product_title': 'MacBook Pro 14英寸'}, 'human_notes': []}

    def test_the_phone_case_produces_a_valid_partial_quote(self):
        flow, context = Flow(macbook_review()), self.context()
        quote = flow._cart_quote('t', context, 1, {'observation_id': 'o'})
        self.assertEqual(flow.handoffs, [])
        self.assertTrue(AlgorithmWorkflow._cart_quote_valid(quote, 1))
        self.assertTrue(quote['conditional_price'])
        context['source_quote'] = quote
        result = AlgorithmWorkflow._result(context, completed_sides={'source'})
        self.assertEqual(result['price_status']['source'], 'CONDITIONAL')
        self.assertNotIn('source.quote_review', result['missing_fields'])
        report = AlgorithmWorkflow._platform_report(context, 'source')
        self.assertTrue(any('未计入报价判断' in step for step in report['strategy']['steps']))

    def test_continue_after_an_identity_question_confirms_the_item(self):
        flow, context = Flow(macbook_review(identity=False)), self.context()
        with self.assertRaises(RuntimeError):
            flow._cart_quote('t', context, 1, {'observation_id': 'o'})
        self.assertEqual(flow.handoffs, ['购物车报价尚未通过复核'])
        # A note from before the question, or from the other side, is not an answer.
        context['human_notes'].append({'side': 'TARGET', 'type': 'platform_verification', 'implicit': True})
        with self.assertRaises(RuntimeError):
            flow._cart_quote('t', context, 1, {'observation_id': 'o'})
        context['human_notes'].append({'side': 'SOURCE', 'type': 'platform_verification', 'implicit': True})
        quote = flow._cart_quote('t', context, 1, {'observation_id': 'o'})
        self.assertEqual(quote['review_gate']['identity_source'], 'USER')
        self.assertIn('source.identity_user_confirmed', quote['missing_fields'])
        self.assertTrue(AlgorithmWorkflow._cart_quote_valid(quote, 1))
        # A later round about the numbers keeps the answer for the same row only.
        flow.review = macbook_review(identity=False)
        flow.review['data']['total_supported'] = False
        with self.assertRaises(RuntimeError):
            flow._cart_quote('t', context, 1, {'observation_id': 'o'})
        flow.review['data']['total_supported'] = True
        self.assertEqual(flow._cart_quote('t', context, 1, {'observation_id': 'o'})['review_gate']['identity_source'], 'USER')
        context['source_cart_quote_draft']['user_confirmed_row'] = {'product_title': 'Other', 'shop': 'x'}
        context['source_cart_quote_draft']['question_row'] = {'product_title': 'Other', 'shop': 'x'}
        with self.assertRaises(RuntimeError):
            flow._cart_quote('t', context, 1, {'observation_id': 'o'})

    def test_legacy_quotes_keep_their_original_rule(self):
        legacy = {'quantity': 1, 'total_minor': 100, 'selection_isolated': True,
                  'evidence': {'verdict': 'INSUFFICIENT', 'blocking': False, 'quantity_supported': True,
                               'total_supported': True, 'target_identity_supported': True, 'selected_target_only': True}}
        self.assertFalse(AlgorithmWorkflow._cart_quote_valid(legacy, 1))
        legacy['evidence']['verdict'] = 'SUPPORTED'
        self.assertTrue(AlgorithmWorkflow._cart_quote_valid(legacy, 1))


class CartContinuationTests(unittest.TestCase):
    def test_a_cart_stage_task_continues_on_the_new_review_rules(self):
        from store import Store
        from mobile_host import MobileModelEngine

        class FakeAndroid:
            def request(self, method, payload):
                return json.dumps({'ok': True, 'configured': True, 'model': 'doubao-fixture', 'accessibility': True})
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = Store(Path(temp.name) / 'data', Path(temp.name) / 'library')
        self.addCleanup(store.close)
        manifest = json.loads((ROOT / 'kernel/manifest.json').read_text())
        engine = MobileModelEngine(store, ROOT / 'kernel/DealPilot-Algorithm', manifest, FakeAndroid())
        task = store.create_task({'text': 'MacBook', 'quantity': 1})
        engine.pin(task['id'])
        snapshot = engine._pins.path(task['id'])
        saved = json.loads(snapshot.read_text())
        from experiments import digest
        saved['algorithm']['sha256'] = 'previous'
        saved['algorithm']['git_commit'] = manifest['compatible_cart_recovery'][0]
        saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
        snapshot.write_text(json.dumps(saved))
        store.update_task(task['id'], {'status': 'HUMAN_WAIT', 'context': {
            'runtime': {'stage': 'cart', 'side': 'SOURCE', 'cart_step': 'select'},
            'source_selected_candidate': {'id': 'chosen'},
            'source_cart_target': {'condition_flags': ['CAPACITY_MISMATCH']},
            'page_info_cache': {'old': {'conflicts': ['256GB vs 512GB']}}}})
        with self.assertRaises(RuntimeError):
            engine.pin(task['id'])
        continued = engine.continue_demand_handoff(task['id'])
        self.assertEqual(continued['algorithm']['sha256'], engine._pins.algorithm_hash)
        context = store.get_task(task['id'])['context']
        self.assertEqual(context['runtime']['cart_step'], 'open')
        self.assertEqual(context['source_selected_candidate']['id'], 'chosen')
        self.assertNotIn('source_cart_target', context)
        self.assertNotIn('page_info_cache', context)
        self.assertTrue(any(engine._pins.path(task['id']).parent.joinpath('experiment-history').iterdir()))


if __name__ == '__main__':
    unittest.main()
