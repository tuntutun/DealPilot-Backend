import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'), str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers
from guided_readings import offer_summary

class OfferProofTests(unittest.TestCase):
    def read(self, native, words, model=()):
        return read_offers({'offers':[{'text':s} for s in native]}, [{'text':s} for s in words], model, 'frame')[0]

    def test_actual_occluded_subsidies_are_not_facts(self):
        facts = self.read(['领政府补贴省339.96','领取政府补贴4%'],
            ['¥8499','商品价格','更多优惠','天猫积分','购买预计可得849积分'],
            [{'source_text':'购买预计可得849积分','evidence_ref':'frame','state':'AUTO_APPLIED'}])
        self.assertEqual([o['text'] for o in facts['offers']], ['购买预计可得849积分'])
        self.assertEqual(facts['offers'][0]['state'], 'UNKNOWN')
        self.assertEqual(len(facts['issues']), 2)

    def test_wrong_amount_and_percent_are_rejected(self):
        facts = self.read(['满300减200优惠券'], ['满300减20优惠券','领取国家补贴15%'],
            [{'source_text':'领取国家补贴4%','evidence_ref':'frame'}])
        self.assertEqual(facts['offers'], [])
        self.assertGreaterEqual(len(facts['issues']), 2)

    def test_same_image_text_and_original_condition_survive(self):
        facts=self.read(['满300减20优惠券，可领取'], ['满300减20优惠券','可领取'])
        self.assertEqual(facts['offers'][0]['text'], '满300减20优惠券，可领取')
        self.assertEqual(facts['offers'][0]['verification'], 'image_verified')

    def test_no_pixel_text_never_accepts_native_or_model(self):
        facts=self.read(['已抵扣500元'], [], [{'source_text':'已抵扣500元','evidence_ref':'frame'}])
        self.assertEqual(facts['offers'], [])
        self.assertEqual(len(facts['issues']),2)

    def test_pending_native_is_not_projected_as_verified_offer(self):
        result=offer_summary({'offers':{'ref':'frame','state':'pending','native':{'offers':[{'text':'满300减200'}]}}}, {})
        self.assertEqual(result['offers'], [])
        self.assertEqual(result['state'], 'pending')

    def test_wrong_frame_reference_is_not_accepted(self):
        facts=self.read([], ['满300减20优惠券'], [{'source_text':'满300减20优惠券','evidence_ref':'other'}])
        self.assertEqual(facts['offers'], [])

    def test_offer_name_ocr_glyphs_do_not_drop_correct_cash_or_change_decimals(self):
        from guided_offer_regions import texts_match
        self.assertTrue(texts_match('超级立减75元','超級级立减75元'))
        self.assertTrue(texts_match('新品礼金','新品札金'))
        self.assertFalse(texts_match('超级立减75元','超級级立减7.5元'))
        self.assertFalse(texts_match('已享优惠','未享优惠'))
        self.assertFalse(texts_match('积分抵259.99元','积分抵25999元'))
