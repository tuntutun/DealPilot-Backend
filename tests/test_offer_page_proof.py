"""A visible offer sheet must not be replaced by its background detail label."""
import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
from runtime import Runtime
from pc_navigation import same_promotion_identity


class OfferPageProofTests(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime.__new__(Runtime)
        self.runtime.store = Mock()
        self.raw = {'status': 'SUCCESS', 'summary': '已读取优惠', 'conflicts': [],
                    'data': {'page': {'platform': 'TAOBAO_FAMILY', 'page_type': 'PRODUCT_DETAIL',
                                     'page_loaded': True, 'overlays': []},
                             'discount': {'offers': [{'label': '店铺券', 'threshold_minor': 100000,
                                                     'amount_minor': 50000}]}}}
        self.proof = {'platform': 'TAOBAO_FAMILY', 'page_type': 'OFFER_PANEL', 'page_loaded': True,
                      'observation_id': 'current', 'evidence_source': 'pc_offer_panel',
                      'overlays': [{'type': 'OFFER_PANEL', 'blocking': False}],
                      'landmarks': [{'label': '关闭优惠面板', 'x': 1198, 'y': 587}]}

    def test_current_panel_proof_preserves_terms_and_original_model_output(self):
        original = copy.deepcopy(self.raw)
        result = self.runtime._apply_offer_page_proof('t', self.raw, self.proof, ['current'])
        self.assertEqual(result['data']['page']['page_type'], 'OFFER_PANEL')
        self.assertEqual(result['data']['discount'], original['data']['discount'])
        self.assertEqual(self.raw, original)
        self.assertEqual(self.runtime.store.event.call_args.args[1], 'PAGE_FACTS_RECONCILED')

    def test_unproven_old_frame_or_missing_close_never_overrides_model(self):
        for proof in (None, {**self.proof, 'observation_id': 'older'}, {**self.proof, 'landmarks': []}):
            with self.subTest(proof=proof):
                self.assertIs(self.runtime._apply_offer_page_proof('t', self.raw, proof, ['current']), self.raw)

    def test_login_or_verification_is_not_overridden_by_underlying_sheet(self):
        for kind in ('LOGIN', 'VERIFICATION'):
            self.raw['data']['page']['page_type'] = kind
            self.assertIs(self.runtime._apply_offer_page_proof('t', self.raw, self.proof, ['current']), self.raw)

    def test_terms_reader_continues_without_false_open_panel_handoff(self):
        self.runtime._record_page = Mock()
        self.runtime._save = Mock()
        self.runtime._human = Mock(side_effect=AssertionError('visible panel must not hand off'))
        self.runtime.store.get_task.return_value = {'experiment': {}}
        self.runtime._call = Mock(side_effect=lambda *args: self.runtime._apply_offer_page_proof(
            't', self.raw, self.proof, ['current']))
        context = {'runtime': {'side': 'TARGET', 'stage': 'detail_offer'}, 'target_platform': 'TAOBAO_FAMILY'}
        result = self.runtime._info('t', context, 1, {'observation_id': 'current'}, 'READ_OFFERS')
        self.assertTrue(self.runtime._page_matches(result['data']['page'], 'OFFER_PANEL', 'TAOBAO_FAMILY'))
        self.runtime._human.assert_not_called()
        self.assertEqual(len(result['data']['discount']['offers']), 1)

    def test_blocking_verification_above_the_panel_remains_manual(self):
        self.raw['data']['page']['overlays'] = [{'type': 'VERIFICATION', 'blocking': True}]
        self.assertIs(self.runtime._apply_offer_page_proof('t', self.raw, self.proof, ['current']), self.raw)

    def test_richer_ocr_identity_does_not_authorize_claiming_same_coupon_again(self):
        short = 'com.taobao.taobao|CLAIM_PROMOTION|领取|店鋪优惠券(限领3张)'
        complete = 'com.taobao.taobao|CLAIM_PROMOTION|领取|¥500|店铺优惠券（限领3张）|满1000可用'
        self.assertTrue(same_promotion_identity(short, complete))
        self.assertTrue(same_promotion_identity(complete, short))
        different = 'com.taobao.taobao|CLAIM_PROMOTION|领取|¥50|店铺优惠券（限领3张）|满500可用'
        self.assertFalse(same_promotion_identity(complete, different))


if __name__ == '__main__':
    unittest.main()
