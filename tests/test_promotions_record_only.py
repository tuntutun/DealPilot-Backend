"""Packets/coupons are observable facts, never executable claim permissions."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'kernel/DealPilot-Backend'), str(ROOT / 'app/src/main/python')]
from adb import ADBError, DeviceController
from mobile_host import mobile_runtime_type
from native_navigation import visual_operation
from pc_navigation import promotional_popup
from runtime import Runtime


def frame():
    return {'observation_id': 'o', 'task_id': 't', 'package': 'com.taobao.taobao',
            'width': 1280, 'height': 2772, 'input_allowed': True,
            'targets': [], 'screenshot_path': '/tmp/record-only-fixture.png'}


class RecordOnlyTests(unittest.TestCase):
    def test_legacy_verified_flags_cannot_enable_claim_actions(self):
        gate = DeviceController.__new__(DeviceController)
        for intent in ('CLAIM_PROMOTION', 'CLAIM_FREE_RED_PACKET'):
            with self.subTest(intent=intent), self.assertRaises(ADBError):
                gate._business_check('tap', {'native_intent': intent, 'target_text': '领取',
                    'verified_promotion_claim': True, 'verified_free_global_red_packet': True})

    def test_live_receipt_label_blocks_a_mislabelled_navigation_tap(self):
        gate = DeviceController.__new__(DeviceController)
        for label in ('领取', '领取免费红包', '一键领券', '立即领取', '开心收下', '收下', '拆红包'):
            with self.subTest(label=label), self.assertRaises(ADBError):
                gate._business_check('tap', {'native_intent': 'OPEN_DISCOUNT_PANEL', 'target_text': '优惠明细'},
                                     [{'text': label}])

    def test_offer_entry_and_explicit_close_are_still_permitted(self):
        gate = DeviceController.__new__(DeviceController)
        gate._business_check('tap', {'native_intent': 'OPEN_DISCOUNT_PANEL', 'target_text': '优惠明细'})
        gate._business_check('tap', {'native_intent': 'CLOSE_AD', 'target_text': '关闭领取结果弹窗'})

    def test_packet_with_claim_button_and_close_only_plans_close(self):
        obs = frame()
        obs['targets'] = [{'id': 'close', 'text': '关闭按钮', 'bounds': [570, 2050, 710, 2190],
                           'clickable': True, 'enabled': True}]
        ocr = {'observation_id': 'o', 'records': [
            {'text': '免费红包10元', 'bounds': [350, 800, 900, 860]},
            {'text': '开心收下', 'bounds': [400, 1500, 880, 1600]}]}
        page = promotional_popup(obs, ocr)
        self.assertEqual(page['promotion_observation']['handling'], 'RECORD_ONLY')
        self.assertIsNone(page.get('promotion_claim'))
        self.assertIsNone(page.get('verified_free_red_packet'))
        action = visual_operation(obs, page, {'navigation_intent': 'HANDLE_POPUP'})['action']
        self.assertEqual((action['native_intent'], action['target_id']), ('CLOSE_AD', 'close'))
        self.assertNotEqual((action['x'], action['y']), (640, 1550))

    def test_coupon_panel_is_recorded_once_without_any_phone_input(self):
        obs = frame()
        ocr = json.loads((ROOT / 'tests/fixtures/offer-panel-ocr.json').read_text())
        page = promotional_popup(obs, ocr)
        runtime = Runtime.__new__(Runtime)
        runtime.store, runtime._save, runtime._check = Mock(), Mock(), Mock()
        runtime._recover_unavailable_candidate = Mock()
        runtime._fast_page = Mock(return_value=page)
        runtime._execute = Mock()
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'source_selected_candidate': {'id': 'c'}}
        for _ in range(3):
            self.assertIs(runtime._settle_page_popups('t', context, 1, obs, preserve_offer_panel=True), obs)
        runtime._execute.assert_not_called()
        self.assertEqual(len(context['promotion_observations']), 1)
        self.assertEqual(context['promotion_observations'][0]['handling'], 'RECORD_ONLY')
        self.assertIn('优惠券', context['promotion_observations'][0]['source_text'])

    def test_legacy_visual_claim_evidence_no_longer_produces_a_claim(self):
        page = {'platform': 'TAOBAO_FAMILY', 'page_type': 'UNKNOWN', 'page_loaded': True,
                'evidence_source': 'pc_promotional_overlay', 'overlays': [{'blocking': True}],
                'promotion_claim': {'label': '领取', 'x': 640, 'y': 1500},
                'verified_free_red_packet': True, 'landmarks': [{'label': '领取免费红包', 'x': 640, 'y': 1500}]}
        self.assertIsNone(visual_operation(frame(), page, {'navigation_intent': 'HANDLE_POPUP'}))

    def test_mobile_host_blocks_legacy_claim_before_base_execution(self):
        class Base:
            _execute = Mock()
        runtime = mobile_runtime_type(Base, None)()
        with self.assertRaisesRegex(RuntimeError, '仅记录'):
            runtime._execute('t', {}, 1, {'native_intent': 'CLAIM_PROMOTION', 'verified_promotion_claim': True}, frame(), 'claim')
        Base._execute.assert_not_called()

    def test_ocr_claim_button_blocks_a_mislabelled_visual_navigation_tap(self):
        obs = frame()
        runtime = Runtime.__new__(Runtime)
        runtime.execution_profile = 'pc_fused_v1'
        runtime.store = Mock()
        runtime._reserve_action_attempt = Mock(return_value={})
        runtime._capture = Mock(return_value=obs)
        runtime._settle_page_popups = Mock(return_value=obs)
        runtime._fast_page = Mock(return_value=None)
        runtime.text_reader = Mock()
        runtime.text_reader.read.return_value = {'observation_id': 'o', 'records': [
            {'text': '领取', 'bounds': [1000, 1841, 1180, 1920]}]}
        action = {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL', 'target_text': '优惠详情',
                  'x': 1093, 'y': 1881}
        result = runtime._rebind_fused_action('t', {'runtime': {'serial': 'phone'}}, 1, action, obs, {}, 'read')
        self.assertIsNone(result)
        self.assertEqual(runtime.store.event.call_args.kwargs['data'],
                         {'sent': False, 'reason': 'claim_control_under_point'})

    def test_unknown_close_requests_manual_close_without_claiming(self):
        runtime = Runtime.__new__(Runtime)
        runtime.store, runtime._save, runtime._check = Mock(), Mock(), Mock()
        runtime._recover_unavailable_candidate = Mock()
        runtime._fast_page = Mock(return_value={'page_type': 'UNKNOWN', 'platform': 'TAOBAO_FAMILY',
            'overlays': [{'type': 'RED_PACKET', 'blocking': True}], 'promotion_observation': {
                'kind': 'RED_PACKET', 'handling': 'RECORD_ONLY', 'source_text': '红包10元 开心收下'}})
        runtime._local_operation = Mock(return_value=None)
        runtime._human = Mock(side_effect=RuntimeError('handoff'))
        runtime._execute = Mock()
        with self.assertRaisesRegex(RuntimeError, 'handoff'):
            runtime._settle_page_popups('t', {'runtime': {'side': 'SOURCE', 'stage': 'side_start'}}, 1, frame())
        self.assertIn('关闭', runtime._human.call_args.args[4])
        self.assertIn('无需领取', runtime._human.call_args.args[5])
        runtime._execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
