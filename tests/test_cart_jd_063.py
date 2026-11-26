"""Replay saved JD rows/footer; unknown SKU text must remain unknown."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping
from PIL import Image, ImageDraw
import guided_cart_image as image
import guided_cart_isolation as isolation
import guided_cart_promotions as promotions
import guided_offer_surface as surface
import guided_pages as pages
import guided_user_cart as basket

FIXTURES=Path(__file__).parent/'fixtures/cart-jd-063'
EVIDENCE=json.loads((FIXTURES/'evidence.json').read_text())


def frame(key):
    return {'width':1280,'height':2772,'observation_id':EVIDENCE[key]['ref'],
        'screenshot_path':str(FIXTURES/(key+'-rows.png')),'targets':[],
        'package':'com.jingdong.app.mall'}


def crop(current,bounds):
    ref=hashlib.sha256((current['observation_id']+':'+str(bounds)+':2x').encode()).hexdigest()[:32]
    saved=EVIDENCE['crops'].get(ref)
    if not saved or bounds!=saved['bounds']:return []
    l,t,_,_=bounds
    return [{**row,'bounds':[l+round(row['bounds'][0]/2),t+round(row['bounds'][1]/2),
                            l+round(row['bounds'][2]/2),t+round(row['bounds'][3]/2)],
             'source_frame_ref':current['observation_id'],'crop_ref':ref} for row in saved['records']]


class JD063CartTests(unittest.TestCase):
    def read(self,key):
        runtime=Mock();runtime._frame_words.return_value=copy.deepcopy(EVIDENCE[key]['records'])
        runtime.engine.call.return_value=copy.deepcopy(EVIDENCE[key]['answer'])
        runtime.text_reader.read_crop.side_effect=crop
        return basket.read(runtime,'task',{'platform':'JD','user_cart_ack':'user-confirmed'},frame(key),lambda:True)

    def test_two_item_snapshot_keeps_two_selected_rows_and_exact_footer_total(self):
        before=json.dumps(EVIDENCE,ensure_ascii=False)
        facts=self.read('two')
        self.assertEqual(facts['basket_total_minor'],1999300)
        self.assertEqual(facts['selected_count'],2)
        self.assertEqual(len(facts['selected_items']),2)
        self.assertFalse(facts['item_details_complete'])
        first,second=facts['selected_items']
        self.assertIn('MateBook Pro 麒麟X90',first['title'])
        self.assertIsNone(first['spec']);self.assertIsNone(first['quantity'])
        self.assertEqual(first['details_missing'],['规格原文','商品数量'])
        self.assertIn('MateBook Pro S',second['title']);self.assertEqual(second['quantity'],1)
        self.assertEqual(second['spec'],'仲夏紫，标准版')
        self.assertEqual(facts['threshold_promotions']['discount_total_minor'],150400)
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(json.dumps(EVIDENCE,ensure_ascii=False),before)

    def test_changed_selection_keeps_only_the_checked_pro_row_not_the_unchecked_pro_s(self):
        facts=self.read('one')
        self.assertEqual(facts['basket_total_minor'],1099500)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(len(facts['selected_items']),1)
        item=facts['selected_items'][0]
        self.assertIn('MateBook Pro 麒麟X90',item['title']);self.assertNotIn('Pro S',item['title'])
        self.assertEqual(item['quantity'],1);self.assertIsNone(item['spec'])
        self.assertFalse(facts['item_details_complete'])
        self.assertEqual(item['row_evidence']['ref'],EVIDENCE['one']['ref'])
        self.assertEqual(facts['threshold_promotions']['discount_total_minor'],150400)
        self.assertEqual(basket.gaps(facts),[])

    def test_partial_fields_do_not_enable_legacy_selection_or_fill_a_hidden_spec(self):
        current=frame('one');words=EVIDENCE['one']['records'];model=EVIDENCE['one']['answer']['data']['cart']
        self.assertEqual(isolation.visible_image_rows(model,words,current,crop),[])
        rows=isolation.visible_image_rows(model,words,current,crop,partial_details=True)
        self.assertEqual([row['selected'] for row in rows],[True,False])
        self.assertTrue(all(row['spec'] is None for row in rows))
        for row in rows:
            self.assertNotIn('selected_sku_in_cart',row)
            self.assertNotIn('checkbox_bounds',row)
            self.assertIsNone(image.selection_action(row,current))

    def test_partial_geometry_still_needs_unique_visible_title_and_pixel_checkbox(self):
        current=frame('one');original=EVIDENCE['one']['answer']['data']['cart']['visible_items'][0]
        model={**copy.deepcopy(original),'coordinate_space':'normalized_1000','target_found':True}
        words=EVIDENCE['one']['records']
        for bounds in ([0,200,999,800],[0,0,999,1000],[0,10,999,190],[]):
            self.assertIsNone(image.visible_partial_row({**model,'row_bounds':bounds},words,current,crop))
        self.assertIsNone(image.visible_partial_row({**model,'product_title':'另一型号手机'},words,current,crop))
        row=image.visible_partial_row({**model,'quantity':2},words,current,crop)
        self.assertIsNone(row['quantity']);self.assertIn('商品数量',row['details_missing'])

    def test_merged_quantity_plus_requires_current_row_and_both_pixel_bars(self):
        current=frame('two');rect=[0,1673,1280,2135]
        words=crop(current,[832,1673,1280,2135]);self.assertTrue(any(row['text']=='1 +' for row in words))
        found=image._stepper_quantities(words,current,rect)
        self.assertEqual([value for value,_ in found],[1])
        self.assertEqual(image._stepper_quantities([{**row,'source_frame_ref':'old'} for row in words],current,rect),[])
        for value in ('满1件+','1.5 +','1 + 2','-1 +'):
            changed=[{**row,'text':value} if row['text']=='1 +' else row for row in words]
            self.assertEqual(image._stepper_quantities(changed,current,rect),[])
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'missing-plus.png'
            with Image.open(current['screenshot_path']) as picture:
                ImageDraw.Draw(picture).rectangle((1145,1972,1190,2030),fill='white');picture.save(path)
            self.assertEqual(image._stepper_quantities(words,{**current,'screenshot_path':str(path)},rect),[])

    def test_partial_row_rejects_repeated_title_or_two_physical_checkboxes(self):
        current=frame('one');words=copy.deepcopy(EVIDENCE['one']['records'])
        original=EVIDENCE['one']['answer']['data']['cart']['visible_items'][0]
        model={**copy.deepcopy(original),'coordinate_space':'normalized_1000','target_found':True}
        repeated=words+[{'text':'华为MateBook Pro 麒麟X90 Plu','bounds':[523,822,1183,864]}]
        self.assertIsNone(image.visible_partial_row(model,repeated,current,crop))
        both={**model,'row_bounds':[35,268,940,765]}
        self.assertIsNone(image.visible_partial_row(both,words,current,crop))
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'second-checkbox.png'
            with Image.open(current['screenshot_path']) as picture:
                ImageDraw.Draw(picture).ellipse((65,1055,117,1107),fill=(255,55,25));picture.save(path)
            self.assertIsNone(image.visible_partial_row(model,words,{**current,'screenshot_path':str(path)},crop))

    def test_lower_title_cannot_borrow_the_preceding_items_checkbox_or_quantity(self):
        current=frame('one');words=copy.deepcopy(EVIDENCE['one']['records'])
        original=EVIDENCE['one']['answer']['data']['cart']['visible_items'][1]
        model={**copy.deepcopy(original),'coordinate_space':'normalized_1000','target_found':True,
               'row_bounds':[0,310,999,650]}
        self.assertIsNone(image.visible_partial_row(model,words,current,crop))
        model['row_bounds']=[0,310,999,765]
        row=image.visible_partial_row(model,words,current,crop)
        self.assertFalse(row['selected'])
        self.assertGreater(row['row_evidence']['checkbox_bounds'][1],1706)
        self.assertGreater(row['row_evidence']['quantity_bounds'][1],1706)
        self.assertEqual(row['quantity'],1)
        model['quantity']=2
        row=image.visible_partial_row(model,words,current,crop)
        self.assertIsNone(row['quantity'])

    def test_jd_bare_details_has_exact_left_hand_target_for_both_real_frames(self):
        for key,box,point in [('two',[828,2658,875,2689],(851,2673)),('one',[836,2657,884,2688],(860,2672))]:
            current=frame(key);words=EVIDENCE[key]['records']
            self.assertEqual(pages.cart_photo_kind(current,words),'cart_screenshot')
            action=surface.cart_entry(current,words)
            self.assertEqual(action['target_text'],'明细');self.assertEqual(action['native_intent'],'OPEN_DISCOUNT_PANEL')
            self.assertEqual(action['visual_cart_offer_entry'],box)
            self.assertEqual((action['x'],action['y']),point)
            self.assertLess(box[2],action['cart_checkout_bounds'][0]-1280*.04)
            self.assertEqual(action['visual_offer_ref'],current['observation_id'])

    def test_jd_footer_proof_rejects_ambiguous_identity_price_and_purchase_text(self):
        original=EVIDENCE['one']['records'];current=frame('one')
        self.assertIsNone(surface.cart_entry({**current,'package':'com.taobao.taobao'},original))
        def replace(old,next):return [{**row,'text':next} if old in row['text'] else row for row in original]
        for rows in [replace('购物车','订单详情(20)'),replace('去结算','去结算(0)'),replace('10995.00','优惠前10995.00'),
            replace('全选','选择'),replace('共減','明细'),replace('共減','共減¥1504.00 明细并结算'),
            replace('共減','领券共減¥1504.00 明细'),replace('共減','共減¥1504.00 支付明细'),
            original+[next(row for row in original if '购物车' in row['text'])],
            original+[{'text':'10995.00','bounds':[500,2577,700,2629]}],
            [{**row,'bounds':[113,2360,186,2395]} if row['text']=='全选' else row for row in original],
            [{**row,'bounds':[1000,2657,1250,2688]} if '共減' in row['text'] else row for row in original]]:
            self.assertIsNone(surface.cart_entry(current,rows))

    def test_traditional_discount_caption_is_explanation_not_subtracted_again(self):
        result=promotions.read(frame('one'),EVIDENCE['one']['records'],EVIDENCE['one']['ref'])
        self.assertEqual(result['discount_total_minor'],150400)
        self.assertEqual(result['discount_summary'][0]['text'],'共減¥1504.00 1明细へ')
        self.assertEqual(self.read('one')['basket_total_minor'],1099500)
