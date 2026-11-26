"""Real JD footer OCR loses '.', while saved mixed-size price pixels retain it."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping
from PIL import Image, ImageDraw
from guided_footer_decimal import decimal_evidence
from guided_user_cart import recover_footer_total, read
import guided_pages as pages
from dealpilot_algorithm.purchase import purchase_report

FIXTURE=Path(__file__).parent/'fixtures/jd-footer-decimal-067'
EVIDENCE=json.loads((FIXTURE/'evidence.json').read_text())
FOOTER=[256,2517,992,2715]


def frame(case):
    return {'observation_id':case['ref'],'width':1280,'height':2772,
            'package':'com.jingdong.app.mall','screenshot_path':str(FIXTURE/'footer.png')}


def amount_row(case):
    return next(r for r in case['records'] if '2139900' in r['text'])


class FooterDecimalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.case=copy.deepcopy(EVIDENCE['cases'][-1])

    def changed(self, change):
        current=frame(self.case)
        with Image.open(current['screenshot_path']) as source:
            image=source.copy();change(image)
            path=Path(self.temp.name)/'changed.png';image.save(path)
        current['screenshot_path']=str(path)
        return current

    def test_real_three_failed_reads_retain_exact_total_with_independent_dot_evidence(self):
        for case in EVIDENCE['cases']:
            with self.subTest(ref=case['ref']):
                facts={'selected_count':1};crop=Mock(return_value=[])
                recover_footer_total(facts,case['model'],case['records'],frame(case),crop)
                self.assertEqual(facts['cart_total_minor'],2139900)
                evidence=facts['total_evidence'][0]
                self.assertEqual(evidence['text'],amount_row(case)['text'])
                self.assertEqual(evidence['normalized_text'],'21399.00')
                self.assertEqual(evidence['pixel_proof']['decimal_bounds'],[856,2624,862,2629])
                self.assertEqual(len(evidence['pixel_proof']['integer_digit_bounds']),5)
                self.assertEqual(len(evidence['pixel_proof']['fraction_digit_bounds']),2)
                self.assertEqual(evidence['source_frame_ref'],case['ref'])
                self.assertEqual(facts['footer_diagnostic']['attempts'][0]['kind'],'full_frame_ocr')
                crop.assert_not_called()  # The original image already has independent proof.

    def test_unpunctuated_price_does_not_hide_the_independent_readonly_details_link(self):
        from guided_offer_surface import cart_entry
        for case in EVIDENCE['cases']:
            rows=copy.deepcopy(case['records'])
            rows.append({'text':'购物车(22)','bounds':[71,205,370,259]})
            action=cart_entry(frame(case),rows)
            self.assertIsNotNone(action)
            self.assertEqual(action['target_text'],'明细')
            self.assertLess(action['visual_cart_offer_entry'][2],action['cart_checkout_bounds'][0]-1280*.04)

    def test_pixel_amount_does_not_follow_the_model(self):
        case=self.case;facts={'selected_count':1};crop=Mock(return_value=[])
        recover_footer_total(facts,{'selected_count':1,'total_minor':213990000},case['records'],frame(case),crop)
        self.assertNotIn('cart_total_minor',facts)
        self.assertEqual(facts['footer_diagnostic']['reason'],'footer_amount_conflict')
        self.assertEqual(facts['footer_diagnostic']['attempts'][0]['amounts_minor'],[2139900])
        self.assertEqual(crop.call_count,1)
        self.assertNotEqual(crop.call_args.args[1],FOOTER)

    def test_recovered_footer_reaches_the_user_cart_quote_without_claiming_hidden_item_details(self):
        current=frame(self.case)
        runtime=Mock();runtime._frame_words.return_value=self.case['records']
        runtime.text_reader.read_crop.return_value=[]
        runtime.engine.call.return_value={'evidence_refs':[self.case['ref']], 'data':{
            'page':{'page_type':'CART','platform':'JD'},'cart':copy.deepcopy(self.case['model'])}}
        facts=read(runtime,'task',{'platform':'JD','user_cart_ack':'confirmed'},current,lambda:True)
        self.assertEqual(facts['basket_total_minor'],2139900)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(pages.missing_cart(facts),[])
        self.assertEqual(facts['selected_items'],[])
        self.assertFalse(facts['item_details_complete'])
        report=purchase_report({'platform':'JD','cart':facts,'cart_frame_ref':self.case['ref']},quote_verified=True)
        self.assertEqual(report['baseline']['amount_minor'],2139900)
        self.assertEqual(report['baseline']['evidence_ref'],self.case['ref'])

    def test_later_ocr_cannot_shift_a_pixel_proven_decimal_to_match_the_model(self):
        case=self.case;facts={'selected_count':1}
        crop=Mock(return_value=[{**amount_row(case),'text':'¥213990.0',
            'source_frame_ref':case['ref'],'crop_ref':'tight-crop'}])
        recover_footer_total(facts,{'selected_count':1,'total_minor':21399000},
                             case['records'],frame(case),crop)
        self.assertNotIn('cart_total_minor',facts)
        self.assertEqual(facts['footer_diagnostic']['reason'],'footer_amount_conflict')
        self.assertEqual(facts['footer_diagnostic']['attempts'][0]['amounts_minor'],[2139900])

    def test_missing_dot_comma_extra_dot_and_uniform_font_do_not_supply_decimal_evidence(self):
        def remove_dot(im):ImageDraw.Draw(im).rectangle((854,2621,864,2632),fill='white')
        def comma(im):ImageDraw.Draw(im).rectangle((858,2626,861,2636),fill=(255,40,20))
        def two_dots(im):ImageDraw.Draw(im).rectangle((852,2618,854,2622),fill=(255,40,20))
        def uniform(im):
            digit=im.crop((866,2602,883,2629)).resize((17,52))
            im.paste(digit,(866,2577));im.paste(digit,(887,2577))
        for change in (remove_dot,comma,two_dots,uniform):
            with self.subTest(change=change.__name__):
                current=self.changed(change)
                self.assertIsNone(decimal_evidence(current,amount_row(self.case),FOOTER))
                facts={'selected_count':1}
                recover_footer_total(facts,self.case['model'],self.case['records'],current,Mock(return_value=[]))
                self.assertNotIn('cart_total_minor',facts)

    def test_plain_integer_and_thousands_separator_or_wrong_source_do_not_get_a_point_inserted(self):
        row=amount_row(self.case)
        for changes in ({'text':'¥21399'},{'text':'¥2,139,900'},{'text':'¥21399.00'},
                        {'text':'¥1139900'},{'source_frame_ref':'other-frame'},
                        {'bounds':[642,2474,903,2533]}):
            with self.subTest(changes=changes):
                altered={**row,**changes}
                proof=decimal_evidence(frame(self.case),altered,FOOTER)
                if changes=={'text':'¥1139900'}:
                    self.assertEqual(proof['amount_minor'],1139900) # OCR digits, never the model's 2139900.
                else:self.assertIsNone(proof)

    def test_integer_conflict_gets_a_distinct_tight_ocr_retry_and_saves_its_raw_records(self):
        current=frame(self.case);current['screenshot_path']=str(Path(self.temp.name)/'missing.png')
        row=amount_row(self.case)
        reread={**row,'text':'¥21399.00','source_frame_ref':self.case['ref'],'crop_ref':'tight-crop'}
        crop=Mock(return_value=[reread]);facts={'selected_count':1}
        recover_footer_total(facts,self.case['model'],self.case['records'],current,crop)
        self.assertEqual(facts['cart_total_minor'],2139900)
        self.assertNotEqual(crop.call_args.args[1],FOOTER)
        diagnostic=facts['footer_diagnostic']
        self.assertTrue(diagnostic['crop_used'])
        self.assertEqual(diagnostic['attempts'][0]['amounts_minor'],[213990000])
        self.assertEqual(diagnostic['attempts'][1]['kind'],'tight_amount_ocr')
        self.assertEqual(diagnostic['attempts'][1]['records'][0]['crop_ref'],'tight-crop')

    def test_explicit_decimal_conflict_and_different_digits_cannot_be_overwritten_by_model_agreement(self):
        for original in ('¥21398.00','¥1139900'):
            with self.subTest(original=original):
                current=frame(self.case);current['screenshot_path']=str(Path(self.temp.name)/'missing.png')
                rows=copy.deepcopy(self.case['records'])
                rows=[{**r,'text':original} if '2139900' in r['text'] else r for r in rows]
                crop=Mock(return_value=[{**amount_row(self.case),'text':'¥21399.00',
                    'source_frame_ref':self.case['ref'],'crop_ref':'current-crop'}])
                facts={'selected_count':1}
                recover_footer_total(facts,self.case['model'],rows,current,crop)
                self.assertNotIn('cart_total_minor',facts)
                self.assertEqual(facts['footer_diagnostic']['reason'],'footer_amount_conflict')

    def test_wrong_count_multiple_checkout_and_non_jd_cannot_use_pixel_repair(self):
        self.assertIsNone(decimal_evidence({**frame(self.case),'package':'com.taobao.taobao'},amount_row(self.case),FOOTER))
        for facts,rows in [({'selected_count':2},self.case['records']),
                ({'selected_count':1},self.case['records']+[{'text':'去结算(1)','bounds':[1000,2500,1190,2540]}])]:
            recover_footer_total(facts,self.case['model'],rows,frame(self.case),Mock(return_value=[]))
            self.assertNotIn('cart_total_minor',facts)

    def test_crop_failure_keeps_attempt_and_bounds_for_replay(self):
        current=frame(self.case);current['screenshot_path']=str(Path(self.temp.name)/'missing.png')
        facts={'selected_count':1}
        recover_footer_total(facts,self.case['model'],self.case['records'],current,Mock(side_effect=RuntimeError('ocr stopped')))
        self.assertEqual(facts['footer_diagnostic']['reason'],'footer_crop_unavailable')
        self.assertEqual(facts['footer_diagnostic']['attempts'][-1]['error'],'RuntimeError')
        self.assertEqual(len(facts['footer_diagnostic']['attempts'][-1]['bounds']),4)


if __name__=='__main__':unittest.main()
