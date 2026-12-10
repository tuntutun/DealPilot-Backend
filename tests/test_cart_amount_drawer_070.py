"""Replay 79b4cab0's actual f8641d cart sheet without correcting its OCR or pixels."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
import test_cart_amount_drawer_060  # Shared repository imports.
import guided_offer_surface as viewer
from guided_offer_scan import OfferScan, surface_name
from guided_offer_proof import read_offers
from guided_user_cart import capture_binding
from dealpilot_algorithm.purchase import purchase_report


FIXTURE=Path(__file__).parent/'fixtures/cart-amount-070'
DATA=json.loads((FIXTURE/'ocr.json').read_text())


class CartAmount070Tests(unittest.TestCase):
    def setUp(self):
        self.words=copy.deepcopy(DATA['records'])
        self.frame={key:DATA[key] for key in ('width','height','observation_id')}
        self.frame.update(package='com.taobao.taobao',targets=[],
            screenshot_path=str(FIXTURE/'amount-details.png'),
            screenshot_url='/artifacts/cart/amount-details.png',
            native_state={'packageName':'com.taobao.taobao','width':1280,'height':2772,
                          'windowId':1,'observerEpoch':'fixture'})
        self.observation={**self.frame,'cart_offer_probe':True}

    def bound(self, words=None, **changes):
        return viewer.bind({**self.observation,**changes},self.frame,
                           self.words if words is None else words)

    def altered(self, original, **changes):
        return [{**row,**changes} if row['text']==original else row for row in self.words]

    def test_original_title_and_summary_bind_real_modal_without_rewriting_money(self):
        before=copy.deepcopy(self.words)
        self.assertEqual(hashlib.sha256((FIXTURE/'amount-details.png').read_bytes()).hexdigest(),
                         DATA['image_sha256'])
        self.assertIn('金額明细',[r['text'] for r in self.words])
        self.assertIn('优惠共减¥1405台计24594',[r['text'] for r in self.words])
        surface=self.bound()['offer_surface']
        self.assertEqual(surface['kind'],'cart_amount_breakdown')
        self.assertEqual(surface['name'],'金额明细')
        self.assertEqual(surface['bounds'],[0,490,1280,2590])
        self.assertEqual(surface['heading_bounds'],[520,558,754,618])
        self.assertEqual(surface['close_bounds'],[1170,597,1221,650])
        self.assertEqual(self.words,before)
        for heading in ('金额明细','金額明细','金颧明细'):
            for total_label in ('合计','台计'):
                words=self.altered('金額明细',text=heading)
                words=[{**r,'text':r['text'].replace('台计',total_label)} for r in words]
                self.assertEqual(self.bound(words)['offer_surface']['kind'],'cart_amount_breakdown')

    def test_label_variants_still_need_cart_binding_independent_rows_and_unique_close(self):
        for changes in ({'cart_offer_probe':False},{'package':'com.jingdong.app.mall'}):
            self.assertNotIn('offer_surface',self.bound(**changes))
        for label in ('金額明细','商品总价','店鋪优惠','优惠共减¥1405台计24594'):
            with self.subTest(missing=label):
                self.assertNotIn('offer_surface',self.bound([r for r in self.words if r['text']!=label]))
        for original,text in (('金額明细','金钱明细'),
                              ('优惠共减¥1405台计24594','优惠共减¥1405结算24594'),
                              ('优惠共减¥1405台计24594','优惠共减¥1405支付24594')):
            self.assertNotIn('offer_surface',self.bound(self.altered(original,text=text)))
        for extra in ({'text':'X','bounds':[1140,730,1190,780]},
                      {'text':'金額明细','bounds':[520,700,754,760]},
                      {'text':'请输入验证码','bounds':[200,800,700,850]}):
            self.assertNotIn('offer_surface',self.bound(self.words+[extra]))

    def test_current_geometry_and_modal_pixels_remain_required(self):
        variants=[self.altered('金額明细',source_frame_ref='old'),
                  self.altered('金額明细',bounds=[10,558,240,618]),
                  self.altered('金額明细',bounds=[520,850,754,910]),
                  self.altered('优惠共减¥1405台计24594',bounds=[369,2500,1166,2558])]
        for words in variants:
            self.assertNotIn('offer_surface',self.bound(words))
        # An OCR ✕ far from the heading is ignored; the real glyph is found in pixels.
        for words in (self.altered('X',bounds=[1170,2300,1221,2353]),[r for r in self.words if r['text']!='X']):
            self.assertEqual(self.bound(words)['offer_surface']['close_bounds'],[1168,598,1221,651])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'blank.png';Image.new('RGB',(1280,2772),'white').save(path)
            self.frame['screenshot_path']=str(path)
            self.assertNotIn('offer_surface',self.bound())

    def test_summary_never_becomes_an_extra_discount_or_authorizes_uncertain_expansion(self):
        bound=self.bound()
        # The original "-y1405v" is not trusted for its arrow; the ∨ in pixels is.
        self.assertEqual(viewer.cart_discount_state(bound,self.words),'collapsed')
        action=viewer.expand(bound,self.words,[])
        self.assertEqual((action['target_text'],action['visual_offer_control']),('店铺优惠',[1185,1409,1243,1455]))
        self.assertTrue(action['visual_breakdown_row'])
        self.assertFalse(viewer.content_ended(bound,self.words))
        facts,_=read_offers({'surface':bound['offer_surface']},self.words,[],
                           DATA['observation_id'],{'width':1280,'height':2772})
        report=purchase_report({'offers':facts['offers'],'cart_frame_ref':'verified-cart',
            'cart':{'quote_scope':'user_selected_cart','basket_total_minor':2459400,'selected_count':1}},
            quote_verified=True)
        self.assertEqual(report['baseline']['amount_minor'],2459400)
        self.assertFalse(report['offer_ledger'])
        self.assertFalse(report['opportunities'])
        close=viewer.close(bound)
        self.assertEqual(close['native_intent'],'CLOSE_OFFER_VIEW')
        self.assertEqual((close['x'],close['y']),(1195,623))
        checkout=next(r for r in self.words if r['text']=='结算(1)')['bounds']
        self.assertLess(bound['offer_surface']['bounds'][3],checkout[1])

    def test_cart_probe_records_sheet_and_can_restore_through_existing_close_path(self):
        runtime=Mock();runtime._frame_words.return_value=self.words
        context={'guided':{}}
        scan=OfferScan(runtime,'fixture-task',context,1,scope='cart:original')
        scan.package=self.observation['package']
        scan.cart_capture={**capture_binding(self.frame),'frame_ref':'original-cart'}
        scan.capture=Mock(return_value=(self.observation,self.frame))
        opened,frame=scan.probe(self.observation,'cart-view-open:查看明细')
        self.assertEqual(surface_name(opened),'金额明细')
        self.assertNotIn('verified_cart_photo',opened)
        scan.save(opened,frame,'金额明细',viewer.signature(opened,frame))
        self.assertEqual(context['guided']['offer_evidence'][0]['ref'],DATA['observation_id'])
        self.assertEqual(runtime._queue_reading.call_args.args[-1]['surface']['kind'],
                         'cart_amount_breakdown')
        cart={**self.observation,'cart_offer_probe':False,'verified_cart_photo':True}
        scan.observation=opened
        scan.read=Mock(return_value=cart)
        scan.probe=Mock(return_value=(cart,None))
        scan.action=Mock(return_value=True)  # Simulation, not a device click.
        self.assertTrue(scan.restore('CART'))
        scan.action.assert_called_once()
        action=scan.action.call_args.args[1]
        self.assertEqual(action['native_intent'],'CLOSE_OFFER_VIEW')
        self.assertEqual(action['visual_offer_close'],[1170,597,1221,650])


if __name__=='__main__':unittest.main()
