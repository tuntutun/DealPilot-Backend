import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers, display_price, offer_page_supported
from guided_offer_regions import texts_match, resolve
import guided_offer_surface as viewer
import guided_cart_image as cart_image
import guided_pages as pages


class IncidentRegressionTests(unittest.TestCase):
    def setUp(self):
        self.fixture=json.loads((ROOT/'tests/fixtures/offer-incident-043.json').read_text())

    def test_original_wrong_coordinates_and_ocr_typo_recover_without_changing_input(self):
        f=self.fixture[0]; original=copy.deepcopy(f)
        facts,_=read_offers({},f['ocr'],f['answer']['data']['discount']['offers'],f['ref'])
        coupon=facts['offers'][0]
        self.assertEqual((coupon['amount_minor'],coupon['threshold_minor']),(500,501))
        self.assertEqual(coupon['evidence_bounds'],[71,1706,1199,1941])
        self.assertEqual(coupon['applied'],'CONDITIONAL')
        self.assertEqual(facts['candidates'],[])
        self.assertEqual(f,original)

    def test_wrong_units_are_never_repaired_by_guessing(self):
        f=self.fixture[0]; d=f['answer']['data']['discount']
        price=display_price(d['display_price'],f['ocr'],f['ref'])
        self.assertEqual(price['amount_minor'],849400)
        self.assertFalse(price['cart_verified'])
        self.assertIsNone(display_price({**d['display_price'],'amount_minor':8494},f['ocr'],f['ref']))
        row={**d['offers'][0],'amount_minor':5000}
        facts,_=read_offers({},f['ocr'],[row],f['ref'])
        self.assertIsNone(facts['offers'][0]['amount_minor'])
        self.assertTrue(facts['candidates'])

    def test_ambiguous_repeated_coupon_regions_are_not_rebound(self):
        f=self.fixture[0]; row=f['answer']['data']['discount']['offers'][0]
        words=f['ocr']+[dict(r,bounds=[r['bounds'][0],r['bounds'][1]+400,r['bounds'][2],r['bounds'][3]+400])
                         for r in f['ocr'] if 1700<=r['bounds'][1]<1950]
        self.assertIsNone(resolve(row,words))

    def test_numbers_and_negative_conditions_do_not_fuzzy_match(self):
        self.assertFalse(texts_match('¥5','¥50'))
        self.assertFalse(texts_match('满5.01可用','满50.1可用'))
        self.assertFalse(texts_match('可叠加','不可叠加'))

    def test_unresolved_condition_is_retained(self):
        f=self.fixture[2]
        facts,_=read_offers({},f['ocr'],f['answer']['data']['discount']['offers'],f['ref'])
        self.assertEqual(facts['offers'],[])
        self.assertTrue(facts['candidates'])

    def test_detail_label_does_not_discard_a_visible_drawer_but_protected_pages_do(self):
        page=self.fixture[1]['answer']['data']['page']
        self.assertEqual(page['page_type'],'PRODUCT_DETAIL')
        self.assertTrue(offer_page_supported(page,'TAOBAO_FAMILY',True))
        self.assertFalse(offer_page_supported(page,'TAOBAO_FAMILY',False))
        self.assertFalse(offer_page_supported({**page,'overlays':[{'type':'LOGIN','blocking':True}]},'TAOBAO_FAMILY',True))

    def test_drawer_gesture_and_fingerprint_exclude_background(self):
        with tempfile.TemporaryDirectory() as folder:
            paths=[str(Path(folder)/f'{n}.png') for n in range(2)]
            for index,path in enumerate(paths):
                im=Image.new('RGB',(1280,2772),(80+index*30,)*3)
                ImageDraw.Draw(im).rectangle((0,505,1279,2771),fill='white')
                im.save(path)
            f=self.fixture[0]
            observation={'targets':[], 'width':1280,'height':2772}
            frames=[{'width':1280,'height':2772,'observation_id':str(n),'screenshot_path':path} for n,path in enumerate(paths)]
            bound=[viewer.bind(observation,frame,f['ocr']) for frame in frames]
            action=viewer.scroll(bound[0]); self.assertNotIn('target_id',action)
            self.assertGreater(action['y2'],600)
            self.assertLess(action['y1'],2500)
            self.assertEqual(viewer.signature(bound[0],frames[0]),viewer.signature(bound[1],frames[1]))
            self.assertTrue(viewer.background_moved(bound[0],frames[0],bound[1],frames[1]))
            expand=viewer.expand(bound[0],f['ocr'],[])
            self.assertEqual(expand['target_text'],'已享优惠详情')
            self.assertTrue(viewer.inside(expand['visual_offer_control'],bound[0]['offer_surface']['bounds']))


class OpaqueCartTests(unittest.TestCase):
    def test_split_footer_total_stays_separate_from_item_price(self):
        facts=pages.cart_facts({'targets':[],'height':1000},'示例商品',1)
        words=[{'text':'合计','bounds':[120,900,170,930]},{'text':'¥','bounds':[174,900,190,930]},
            {'text':'280.00','bounds':[191,900,280,930]},{'text':'¥300.00','bounds':[191,500,280,530]},
            {'text':'结算','bounds':[350,900,400,930]},{'text':'(1)','bounds':[402,900,440,930]}]
        pages.read_cart_total(facts,words,1000,1)
        self.assertEqual(facts['cart_total_minor'],28000)
        self.assertEqual(facts['selected_count'],1)

    def test_opaque_row_requires_title_configuration_quantity_and_checkbox_pixels(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'cart.png')
            im=Image.new('RGB',(500,1000),'white'); draw=ImageDraw.Draw(im)
            draw.ellipse((20,340,44,364),outline=(150,150,150),width=2); im.save(path)
            frame={'width':500,'height':1000,'observation_id':'cart','screenshot_path':path}
            title='示例商品 Pro 手机'
            words=[{'text':title,'bounds':[100,310,460,340]}, {'text':'白色512GB','bounds':[100,360,300,390]},
                   {'text':'1','bounds':[420,410,440,440]}, {'text':'结算(0)','bounds':[400,920,490,950]},
                   {'text':'合计：¥0.00','bounds':[100,920,280,950]}]
            model={'target_found':True,'product_title':title,'configuration':[{'value':'白色512GB'}],
                'quantity':1,'row_bounds':[10,300,490,470],'checkbox_bounds':[18,338,46,366],'quantity_bounds':[415,405,445,445]}
            facts=pages.cart_facts({'targets':[],'height':1000},title,1)
            cart_image.supplement(facts,model,words,frame,title,1)
            self.assertEqual(facts['quantity'],1); self.assertIs(facts['selected'],False)
            action=cart_image.selection_action(facts,frame)
            self.assertEqual(action['native_intent'],'SELECT_CART_ROW')
            self.assertIsNone(facts['target_total_minor'])
            facts['selected_count']=2
            self.assertIsNone(cart_image.selection_action(facts,frame))
            facts=pages.cart_facts({'targets':[],'height':1000},title,1)
            cart_image.supplement(facts,{**model,'quantity':2},words,frame,title,1)
            self.assertIsNone(facts['title'])
            cart_image.supplement(facts,model,words+[dict(words[0],bounds=[100,510,460,540])],frame,title,1)
            self.assertIsNone(facts['title'])
