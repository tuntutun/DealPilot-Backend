"""Regressions for the observed claim -> read -> close failure chain."""
import copy
import unittest
from unittest.mock import Mock, patch
from agents import validate_shape, EngineError
from dealpilot_algorithm.fused_workflow import FusedWorkflow
from dealpilot_algorithm.roles import schema_for
from pc_navigation import promotional_popup, offer_panel
from runtime import Runtime


def frame():
    return {'observation_id': 'o', 'task_id': 't', 'width': 1280, 'height': 2772,
            'package': 'com.taobao.taobao', 'input_allowed': True, 'targets': []}


def record(text, y, x=40):
    return {'text': text, 'bounds': [x, y, x + 120, y + 40]}


class LiveOfferRegressions(unittest.TestCase):
    def test_home_activity_uses_visible_close(self):
        obs = frame()
        obs['targets'] = [{'id': 'close', 'text': '关闭按钮', 'clickable': True, 'bounds': [578, 2160, 701, 2283]}]
        ocr = {'observation_id': 'o', 'records': [record('红包消费券能叠加', 950), record('立即去领', 1900)]}
        page = promotional_popup(obs, ocr)
        self.assertEqual(page['landmarks'][0]['target_id'], 'close')
        self.assertIsNone(page.get('promotion_claim'))

    def test_claimed_coupon_does_not_hide_other_claimable_coupon(self):
        records = [record('店铺优惠后', 800), record('优惠前', 1200), record('更多优惠', 1570),
                   record('商品优惠券（限领2张）', 1810), record('已领', 1790),
                   record('领取', 1840, 1000), record('店铺优惠券（限领2张）', 2040), record('领取', 2080, 1000)]
        ocr = {'observation_id': 'o', 'records': records}
        page = promotional_popup(frame(), ocr)
        self.assertEqual(page['promotion_claim']['bounds'][1], 2080)
        self.assertEqual(offer_panel(frame(), ocr)['page_type'], 'OFFER_PANEL')
        self.assertIsNone(offer_panel(frame(), {**ocr, 'observation_id': 'stale'}))

    def test_intended_panel_is_saved_without_dismiss_or_second_model_read(self):
        runtime = FusedWorkflow()
        runtime.store = Mock()
        runtime.store.get_task.return_value = {'experiment': {}}
        runtime._record_page = Mock()
        runtime._save = Mock()
        runtime._human = Mock(side_effect=AssertionError('unexpected handoff'))
        runtime._settle_page_popups = Mock(side_effect=AssertionError('must preserve successful read'))
        response = {'status': 'SUCCESS', 'data': {'page': {'page_type': 'OFFER_PANEL', 'page_loaded': True,
                    'platform': 'TAOBAO_FAMILY', 'overlays': [{'type': 'PANEL', 'blocking': True}]},
                    'discount': {'offers': [{'condition': None}]}}}
        runtime._call = Mock(return_value=copy.deepcopy(response))
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}}
        first = runtime._info('t', context, 1, frame(), 'READ_OFFERS')
        again = runtime._info('t', context, 1, frame(), 'READ_OFFERS')
        self.assertEqual(first, again)
        runtime._call.assert_called_once()
        runtime._settle_page_popups.assert_not_called()

    def test_skipped_claim_never_backs_out_of_business_panel(self):
        runtime = object.__new__(Runtime)
        runtime.store = Mock()
        runtime._check = Mock()
        runtime._recover_unavailable_candidate = Mock()
        runtime._promotion_failure = Mock(return_value=None)
        runtime._local_operation = Mock(return_value=None)
        runtime._fast_page = Mock(return_value={'page_type': 'OFFER_PANEL', 'overlays': [{'blocking': True}]})
        runtime._execute = Mock(side_effect=AssertionError('panel must remain open'))
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'skipped_promotion_scopes': ['source:detail_offer:']}
        result = runtime._settle_page_popups('t', context, 1, frame(), preserve_offer_panel=True)
        self.assertEqual(result['observation_id'], 'o')
        runtime._execute.assert_not_called()

    def test_unknown_offer_condition_is_nullable_but_other_fields_stay_strict(self):
        schema = schema_for('page_info', 'READ_OFFERS')
        condition = schema['properties']['data']['properties']['discount']['properties']['offers']['items']['properties']['condition']
        validate_shape(None, condition)
        validate_shape('满3000可用', condition)
        with self.assertRaises(EngineError):
            validate_shape(123, condition)
        with self.assertRaisesRegex(EngineError, 'extra'):
            validate_shape({'extra': 1}, {'type': 'object', 'properties': {}, 'additionalProperties': False})

    def test_research_contract_error_does_not_start_offline_fallback(self):
        from dealpilot_algorithm.workflow import AlgorithmWorkflow
        from agents import ModelOutputError
        runtime = AlgorithmWorkflow()
        runtime.store = Mock()
        runtime.store.get_task.return_value = {'input': {'text': '最新苹果笔记本'}}
        runtime.engine = Mock(supports_goal_options=True, supports_web_research=True)
        runtime._call = Mock(side_effect=ModelOutputError('data missing'))
        with self.assertRaises(ModelOutputError):
            runtime._demand('t', {}, 1)
        runtime._call.assert_called_once()

    def test_recorded_coupon_rows_keep_receipts_without_hiding_second_coupon(self):
        from pathlib import Path
        import json
        from mobile_host import page_claim_identity
        ocr = json.loads((Path(__file__).parent / 'fixtures/offer-panel-ocr.json').read_text())
        first = promotional_popup(frame(), ocr)
        received = page_claim_identity(frame(), first)
        second = promotional_popup(frame(), ocr, [received])
        self.assertEqual(first['promotion_claim']['y'], 1878)
        self.assertEqual(second['promotion_claim']['y'], 2094)
        second_key = page_claim_identity(frame(), second)
        self.assertIsNone(promotional_popup(frame(), ocr, [received, second_key]))
        panel = offer_panel(frame(), ocr)
        self.assertEqual(panel['landmarks'], [{'label': '关闭优惠面板', 'x': 1195, 'y': 590}])
