"""Regression: a 256GB search card must not override a human-added 512GB SKU."""
import copy
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Algorithm'))
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from runtime import Runtime
from agents import AgentEngine
from dealpilot_algorithm.cart_selection import scope_cart_request
from dealpilot_algorithm.workflow import AlgorithmWorkflow
from dealpilot_algorithm.quote_review import cart_review_gate


def context():
    return {'runtime': {'stage': 'cart', 'side': 'SOURCE'}, 'source_platform': 'TAOBAO_FAMILY',
            'source_selected_candidate': {'id': 'chosen', 'title': 'Phone 256GB 星光白色',
                'shop': '旗舰店', 'attributes': {'容量': '256GB'}},
            'source_detail': {'product_title': 'Phone 多规格', 'shop': '旗舰店', 'configuration': {'容量': '256GB'}},
            'human_notes': [
                {'side': 'SOURCE', 'type': 'choose_candidate', 'note': '用户已明确选择当前候选：Phone 256GB 星光白色'},
                {'side': 'SOURCE', 'type': 'select_spec_and_add', 'implicit': True, 'note': '用户已确认并继续：请在手机上选择实际规格并加购'}]}


def cart():
    return {'target_found': True, 'product_title': 'Phone', 'shop': '旗舰店',
            'configuration': [{'key': '颜色', 'value': '星光白色'}, {'key': '容量', 'value': '512GB'}],
            'quantity': 1, 'selected_count': 0, 'selected_target_only': False, 'total_minor': 0,
            'condition_flags': ['UNSELECTED', 'CAPACITY_MISMATCH']}


class ActualSelectionTests(unittest.TestCase):
    def request(self, ctx, **extra):
        return {'task_input': {'text': '买手机', 'quantity': 1},
                'human_clarifications': ctx['human_notes'],
                'selected_candidate': ctx['source_selected_candidate'],
                'expected_product': ctx['source_detail'], **extra}

    def test_real_runtime_handoff_does_not_promote_listing_fields_to_requirements(self):
        ctx = context()
        runtime = Runtime.__new__(Runtime)
        runtime.store = Mock()
        runtime.store.get_task.return_value = {'input': {'text': '买手机', 'quantity': 1},
                                              'side': 'SOURCE', 'phase': 'CART', 'context': ctx}
        runtime._condition = threading.Condition()
        runtime._check = Mock()
        runtime._flag = Mock(return_value={'cancelled': threading.Event()})
        runtime._role_states = {}
        runtime.execution_profile = 'pc_fused_v1'
        runtime.engine = Mock()
        runtime.engine.call.return_value = {'status': 'SUCCESS', 'data': {'cart': cart()}}
        runtime._call('page_info', 't', 1, {'subtask': 'CART_FACTS', 'expected_product': ctx['source_detail']})
        sent = runtime.engine.call.call_args.args[2]
        self.assertNotIn('selected_candidate', sent)
        self.assertNotIn('configuration', sent['expected_product'])
        self.assertEqual([n['type'] for n in sent['human_clarifications']], ['select_spec_and_add'])
        self.assertEqual(sent['listing_reference']['scope'], 'PRODUCT_LINK_ONLY_NOT_SELECTED_SKU')
        self.assertEqual(ctx['source_selected_candidate']['attributes']['容量'], '256GB')

    def test_512gb_is_recorded_before_selection_and_only_becomes_baseline_after_quote(self):
        ctx = context()
        flow = AlgorithmWorkflow()
        flow.store = Mock()
        flow.store.get_task.return_value = {'input': {'quantity': 1}}
        flow._save = Mock()
        flow._drive = Mock(return_value=({'observation_id': 'cart'}, {}))
        flow._extract_cart = Mock(return_value=({'observation_id': 'cart'}, {}, cart()))
        flow._cart_locate_target('t', ctx, 1, {})
        self.assertEqual(ctx['source_cart_selection']['configuration'][1]['value'], '512GB')
        self.assertEqual(ctx['source_cart_selection']['observation_id'], 'cart')
        self.assertNotIn('source_selection', ctx)  # Not a verified quote yet.
        ctx['runtime']['cart_step'] = 'select'
        flow._cart_isolate_target('t', ctx, 1, {}, ctx['source_cart_target'])
        facts = flow._drive.call_args.args[4]
        scoped = scope_cart_request('navigator', self.request(ctx, subtask='navigate_once', facts=facts), ctx)
        self.assertNotIn('listing_reference', scoped)
        self.assertNotIn('condition_flags', scoped['facts']['target_cart_facts'])
        self.assertEqual(scoped['facts']['expected_product']['configuration'][1]['value'], '512GB')
        self.assertNotIn('256GB', str(scoped))
        verified = {**cart(), 'configuration': {'容量': '512GB'}, 'total_minor': 1799900}
        flow._cart_quote = Mock(return_value=verified)
        flow._promotion_async = Mock()
        flow._cart('t', ctx, 1)
        self.assertEqual(ctx['source_selection']['configuration'], {'容量': '512GB'})

    def test_user_typed_requirements_are_retained(self):
        ctx = context()
        ctx['human_notes'].extend([
            {'side': 'SOURCE', 'type': 'choose_candidate', 'note': '容量至少512GB', 'implicit': False},
            {'side': 'SOURCE', 'type': 'platform_verification', 'note': '我选的是512GB'}])
        request = self.request(ctx, subtask='CART_FACTS', task_input={'text': '只要512GB', 'quantity': 1})
        scoped = scope_cart_request('page_info', request, ctx)
        self.assertEqual(scoped['task_input']['text'], '只要512GB')
        self.assertIn('容量至少512GB', str(scoped['human_clarifications']))
        self.assertIn('我选的是512GB', str(scoped['human_clarifications']))

    def test_target_uses_verified_source_and_keeps_real_conflicts_blocked(self):
        ctx = context()
        ctx['runtime']['side'] = 'TARGET'
        ctx['source_selection'] = {'product_title': 'Phone', 'configuration': {'容量': '512GB'}, 'quantity': 1}
        ctx['target_selected_candidate'] = {'title': 'Phone 256GB'}
        request = self.request(ctx, subtask='verify_cart_quote', actual_cart=cart())
        scoped = scope_cart_request('evidence_reviewer', request, ctx)
        self.assertEqual(scoped['actual_source_selection']['configuration'], {'容量': '512GB'})
        self.assertEqual(scoped['selection_policy']['sku_basis'], 'VERIFIED_SOURCE_CART')
        for conflict in ('目标容量256GB与来源512GB不同', '当前商品型号不同'):
            review = {'status': 'SUCCESS', 'conflicts': [conflict], 'data': {'target_identity_supported': False,
                'quantity_supported': True, 'total_supported': True, 'selected_target_only': True}}
            self.assertFalse(cart_review_gate({**cart(), 'selected_count': 1, 'selected_target_only': True}, review, 1)['passed'])

    def test_non_cart_requests_are_unchanged(self):
        ctx = context()
        ctx['runtime']['stage'] = 'detail_offer'
        request = self.request(ctx, subtask='DETAIL_OFFER_ENTRY')
        original = copy.deepcopy(request)
        self.assertEqual(scope_cart_request('page_info', request, ctx), original)

    def test_cart_scope_reaches_model_even_with_old_prompt_file_and_learned_prompt(self):
        engine = AgentEngine.__new__(AgentEngine)
        engine._pins = Mock()
        engine._pins.load.return_value = {
            'algorithm_sources': {'prompts/evidence_reviewer.txt': 'old generic SKU comparison'},
            'experiences': [{'id': 'old-prompt', 'status': 'active', 'role': 'evidence_reviewer',
                             'platform': 'ANY', 'type': 'prompt', 'content': 'old learned SKU comparison'}]}
        instructions, selected = engine._instructions('evidence_reviewer', 't', {'subtask': 'verify_cart_quote'})
        self.assertIn('其标题中的容量/颜色等不是用户最终规格要求', instructions)
        self.assertIn('actual_source_selection', instructions)
        self.assertNotIn('old generic SKU comparison', instructions)
        self.assertNotIn('old learned SKU comparison', instructions)
        self.assertEqual(selected, [])


if __name__ == '__main__':
    unittest.main()
