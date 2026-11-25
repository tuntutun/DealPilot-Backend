"""Replay the real coupon-checkout footer without rewriting its button text."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping
import guided_cart_footer as footer
import guided_user_cart as cart
import guided_pages as pages

FIXTURE=json.loads((Path(__file__).parent/'fixtures/taobao-cart-footer-055.json').read_text())


class CouponCheckoutFooterTests(unittest.TestCase):
    def setUp(self):
        self.records=copy.deepcopy(FIXTURE['records'])
        self.frame={'width':FIXTURE['width'],'height':FIXTURE['height'],
                    'observation_id':FIXTURE['observation_id'],'targets':[],
                    'screenshot_path':'saved-cart.png'}

    def test_exact_incident_ocr_recovers_total_count_and_coupon_condition(self):
        facts=cart.footer_facts(self.records,self.frame['height'])
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(facts['cart_total_minor'],1090000)
        self.assertEqual(facts['checkout_label'],'领券结算(1)')
        self.assertIn('尚未核实',facts['checkout_condition'])
        self.assertTrue(facts['total_evidence'])

    def test_prefix_variants_and_whitespace_do_not_change_reading(self):
        for label in ['结算(1)','去结算(1)','领券结算(1)','领券并结算(1)','优惠结算（1）','立即结算（ 1 件 ）']:
            with self.subTest(label=label):
                records=[{**r,'text':label} if '结算' in r['text'] else r for r in self.records]
                facts=cart.footer_facts(records,self.frame['height'])
                self.assertEqual((facts['selected_count'],facts['cart_total_minor']),(1,1090000))
        for label in ['结算失败(1)','无法结算(1)','结算(1)可省100元','共减20','全选','1件商品即将售罄']:
            self.assertFalse(footer.checkout_control(label),label)

    def test_read_pipeline_can_quote_without_fabricating_product_details(self):
        runtime=Mock()
        runtime._frame_words.return_value=self.records
        runtime.engine.call.return_value=FIXTURE['model']
        with patch.object(cart,'reading_fingerprint',return_value='same-image'), \
                patch.object(cart,'visible_image_rows',return_value=[]):
            facts=cart.read(runtime,'task',{'platform':'TAOBAO_FAMILY','user_cart_ack':'confirmed'},self.frame,lambda:True)
        self.assertEqual(cart.gaps(facts),[])
        self.assertEqual(facts['basket_total_minor'],1090000)
        self.assertFalse(facts['item_details_complete'])
        self.assertEqual(facts['selected_items'],[])
        self.assertEqual(facts['checkout_label'],'领券结算(1)')
        self.assertEqual(facts['total_evidence'][0]['source_frame_ref'],self.frame['observation_id'])
        runtime.text_reader.read_crop.assert_not_called()
        runtime.device.tap.assert_not_called()

    def test_cart_heading_and_stock_count_do_not_establish_selected_count(self):
        records=[r for r in self.records if '结算' not in r['text']]
        records.append({'text':'购物车(17)','bounds':[63,199,374,255]})
        facts=cart.footer_facts(records,self.frame['height'])
        self.assertIsNone(facts['selected_count'])
        # Without a checkout/selection anchor this could be a shop subtotal.
        self.assertIsNone(facts['cart_total_minor'])

    def test_nonfooter_and_conflicting_counts_cannot_verify_a_basket(self):
        records=[{**r,'bounds':[r['bounds'][0],500,r['bounds'][2],550]} if '结算' in r['text'] else r for r in self.records]
        self.assertIsNone(cart.footer_facts(records,self.frame['height'])['selected_count'])
        records=self.records+[{'text':'已选2件商品','bounds':[80,2550,320,2590]}]
        self.assertIsNone(cart.footer_facts(records,self.frame['height'])['selected_count'])

    def test_conflicting_totals_stay_unknown_instead_of_using_model_candidate(self):
        records=self.records+[{'text':'总计:¥10920','bounds':[400,2500,700,2544]}]
        facts=cart.footer_facts(records,self.frame['height'])
        self.assertIsNone(facts['cart_total_minor'])
        self.assertIn('cart_total_minor',facts['footer_conflicts'])
        reader=Mock(return_value=[{'text':'¥10900','bounds':[522,2579,796,2623]}])
        cart.recover_footer_total(facts,{'selected_count':1,'total_minor':1090000},records,self.frame,reader)
        self.assertIsNone(facts['cart_total_minor'])
        reader.assert_not_called()

    def test_unlabelled_price_fallback_uses_same_checkout_semantics(self):
        records=[{**r,'text':'¥10900'} if r['text'].startswith('合计') else r for r in self.records]
        facts=cart.footer_facts(records,self.frame['height'])
        self.assertIsNone(facts['cart_total_minor'])
        cart.recover_footer_total(facts,{'selected_count':1,'total_minor':1090000},records,self.frame,None)
        self.assertEqual(facts['cart_total_minor'],1090000)
        self.assertEqual(facts['total_evidence'][0]['source_frame_ref'],self.frame['observation_id'])

    def test_ocr_conflicts_survive_native_and_model_agreement(self):
        for row,field in [({'text':'总计:¥10920','bounds':[400,2500,700,2544]},'cart_total_minor'),
                          ({'text':'已选2件商品','bounds':[80,2550,320,2590]},'selected_count')]:
            runtime=Mock()
            runtime._frame_words.return_value=self.records+[row]
            runtime.engine.call.return_value=FIXTURE['model']
            with patch.object(cart,'reading_fingerprint',return_value='frame'), \
                    patch.object(cart,'visible_image_rows',return_value=[]), \
                    patch.object(pages,'cart_rows',return_value=[]):
                facts=cart.read(runtime,'task',{'platform':'TAOBAO_FAMILY','user_cart_ack':'ack'},
                                {**self.frame,'targets':self.records},lambda:True)
            self.assertIsNone(facts[field])
            self.assertIn(field,facts['footer_conflicts'])
            self.assertTrue(cart.gaps(facts))


if __name__=='__main__':unittest.main()
