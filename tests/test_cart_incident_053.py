"""Replay the JD footer/quantity loss without accepting an OCR decimal guess."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping  # Adds the packaged runtime/kernel paths.
import guided_cart_image as image
import guided_pages as pages
import guided_user_cart as basket
from PIL import Image, ImageDraw

FIXTURES=Path(__file__).parent/'fixtures/cart-053'
EVIDENCE=json.loads((FIXTURES/'evidence.json').read_text())
REF=EVIDENCE['ref']


class JDSelectedCartEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.frame={'width':1280,'height':2772,'observation_id':REF,'targets':[],
                    'screenshot_path':str(FIXTURES/'selected.png')}
        self.words=copy.deepcopy(EVIDENCE['words'])
        self.answer=copy.deepcopy(EVIDENCE['answer'])
        self.model=self.answer['data']['cart']
        # A successful independent crop read is an input contract, not a claim
        # that the archived full-frame MLKit output contained this punctuation.
        self.crop=[{'text':'¥10788.00','bounds':[646,2414,904,2467],
                    'source_frame_ref':REF,'crop_ref':'checkout-crop'}]
        self.runtime=Mock()
        self.runtime._frame_words.return_value=self.words
        self.runtime.engine.call.return_value=self.answer
        self.runtime.text_reader.read_crop.return_value=self.crop

    def read(self, **guide):
        return basket.read(self.runtime,'task',{'platform':'JD','user_cart_ack':'confirmed',**guide},
                           self.frame,lambda:True)

    def test_actual_row_recovers_quantity_but_full_frame_total_stays_unknown(self):
        footer=basket.footer_facts(self.words,2772)
        self.assertEqual(footer['selected_count'],1)
        self.assertIsNone(footer['cart_total_minor'])
        facts=pages.cart_facts({'targets':[],'height':2772},self.model['product_title'],1)
        diagnostic=image.supplement(facts,self.model,self.words,self.frame,self.model['product_title'],1)
        self.assertEqual(diagnostic['reason'],'supported')
        self.assertTrue(facts['selected'])
        self.assertEqual(facts['quantity'],1)
        self.assertEqual(facts['row_evidence']['quantity_bounds'],[1073,1053,1082,1078])
        self.assertEqual(facts['row_evidence']['geometry_source'],'ocr_anchors')
        self.assertIsNone(facts['cart_total_minor'])

    def test_current_crop_agrees_with_model_and_preserves_basket_semantics(self):
        facts=self.read()
        self.assertEqual(facts['basket_total_minor'],1078800)
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(facts['selected_count'],1)
        self.assertTrue(facts['item_details_complete'])
        self.assertEqual(facts['selected_items'][0]['quantity'],1)
        self.assertEqual(facts['selected_items'][0]['title'],self.model['product_title'])
        self.assertEqual(facts['total_evidence'][0]['source_frame_ref'],REF)
        self.assertEqual(facts['total_evidence'][0]['crop_ref'],'checkout-crop')
        self.assertEqual(basket.gaps(facts),[])
        # Retry just the primary amount; the old broad strip lost its decimal.
        self.assertEqual(self.runtime.text_reader.read_crop.call_args.args[1],[638,2406,912,2475])

    def test_currency_only_full_frame_footer_does_not_need_an_ocr_reread(self):
        self.words[:]=[{**r,'text':'¥10788.00'} if r['text']=='1078800' else r for r in self.words]
        facts=self.read()
        self.assertEqual(facts['basket_total_minor'],1078800)
        self.runtime.text_reader.read_crop.assert_not_called()

    def test_missing_decimal_different_total_and_promotions_do_not_verify(self):
        for text in ('1078800','¥1078800','¥10788.01','共减¥211.00','本单预计再省¥10.00'):
            with self.subTest(text=text):
                self.runtime.text_reader.read_crop.return_value=[{**self.crop[0],'text':text}]
                facts=self.read()
                self.assertIsNone(facts['basket_total_minor'])
                self.assertIn('待结算合计',basket.gaps(facts))
        self.runtime.text_reader.read_crop.return_value=self.crop+[{**self.crop[0],'text':'¥10833.80'}]
        self.assertIsNone(self.read()['basket_total_minor'])

    def test_crop_must_belong_to_current_frame_and_checkout_region(self):
        for change in ({'source_frame_ref':'previous-cart'}, {'bounds':[521,1039,908,1097]}):
            self.runtime.text_reader.read_crop.return_value=[{**self.crop[0],**change}]
            self.assertIsNone(self.read()['basket_total_minor'])
        self.runtime.text_reader.read_crop.return_value=self.crop
        self.words[:]=[r for r in self.words if r['text']!='去结算(1)']
        self.assertIsNone(self.read()['basket_total_minor'])

    def test_split_discount_amount_below_checkout_cannot_become_total(self):
        discount={'text':'¥211.00','bounds':[665,2492,796,2524],'source_frame_ref':REF}
        self.runtime.text_reader.read_crop.return_value=self.crop+[discount]
        self.assertEqual(self.read()['basket_total_minor'],1078800)
        self.model['total_minor']=21100
        self.runtime.text_reader.read_crop.return_value=[discount]
        self.assertIsNone(self.read()['basket_total_minor'])

    def test_model_ref_count_or_amount_conflict_cannot_supply_a_quote(self):
        for change in ({'selected_count':2},{'total_minor':107880000}):
            self.model.update(change)
            self.assertIsNone(self.read()['basket_total_minor'])
            self.model.update(copy.deepcopy(EVIDENCE['answer']['data']['cart']))
        self.answer['evidence_refs']=['previous-cart']
        self.runtime.text_reader.read_crop.reset_mock()
        facts=self.read()
        self.assertIsNone(facts['basket_total_minor'])
        self.assertFalse(facts['selected_items'])
        self.runtime.text_reader.read_crop.assert_not_called()

    def test_unchanged_but_incomplete_cart_can_retry_footer_verification(self):
        self.runtime.text_reader.read_crop.return_value=[]
        previous=self.read()
        self.assertIsNone(previous['basket_total_minor'])
        self.runtime.text_reader.read_crop.return_value=self.crop
        facts=self.read(cart_observation_requested=True,cart=previous)
        self.assertEqual(facts['basket_total_minor'],1078800)

    def test_native_and_image_footer_conflict_is_not_overridden(self):
        facts={'selected_count':1,'cart_total_minor':None,'footer_conflicts':['cart_total_minor']}
        reader=Mock(return_value=self.crop)
        basket.recover_footer_total(facts,self.model,self.words,self.frame,reader)
        self.assertIsNone(facts['cart_total_minor'])
        reader.assert_not_called()

    def test_bare_quantity_requires_both_real_stepper_signs(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rect in ([973,1038,1016,1087],[1142,1042,1185,1088]):
                with Image.open(self.frame['screenshot_path']) as source:
                    ImageDraw.Draw(source).rectangle(rect,fill='white')
                    path=Path(tmp)/'missing-sign.png';source.save(path)
                frame={**self.frame,'screenshot_path':str(path)}
                facts=pages.cart_facts({'targets':[],'height':2772},self.model['product_title'],1)
                diagnostic=image.supplement(facts,self.model,self.words,frame,self.model['product_title'],1)
                self.assertEqual(diagnostic['reason'],'quantity_ocr_unsupported')
                self.assertIsNone(facts['quantity'])

    def test_stepper_quantity_must_match_model_and_cannot_borrow_other_row(self):
        for words in ([{**r,'text':'2'} if r['text']=='1' else r for r in self.words],
                      [{**r,'bounds':[1073,1848,1082,1871]} if r['text']=='1' else r for r in self.words]):
            facts=pages.cart_facts({'targets':[],'height':2772},self.model['product_title'],1)
            diagnostic=image.supplement(facts,self.model,words,self.frame,self.model['product_title'],1)
            self.assertEqual(diagnostic['reason'],'quantity_ocr_unsupported')
            self.assertIsNone(facts['quantity'])


if __name__=='__main__':unittest.main()
