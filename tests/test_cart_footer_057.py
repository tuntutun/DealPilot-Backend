"""A checkout digit omitted by full-frame OCR must be reread, never guessed."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock,patch

import test_guided_shopping
import guided_cart_footer as footer
import guided_user_cart as cart

FIXTURE=json.loads((Path(__file__).parent/'fixtures/cart-footer-missing-count-057.json').read_text())


class MissingCheckoutCountTests(unittest.TestCase):
    def frame(self):
        return {'observation_id':'current','width':1280,'height':2772,'targets':[],'screenshot_path':'current.png'}

    def crop(self,text='领券结算(1)',**extra):
        return {'text':text,'bounds':[912,2598,1168,2647],
                'source_frame_ref':'current','crop_ref':'local-crop',**extra}

    def test_actual_empty_parentheses_locate_footer_without_inventing_count(self):
        self.assertTrue(footer.checkout_control('领券结算()'))
        self.assertIsNone(footer.checkout_count('领券结算()'))
        self.assertFalse(footer.checkout_control('领券结算(件)'))
        for sample in FIXTURE['frames'].values():
            facts=cart.footer_facts(sample['records'],sample['height'])
            self.assertEqual(facts['cart_total_minor'],1564905)
            self.assertIsNone(facts['selected_count'])

    def test_same_image_crop_restores_count_and_preserves_complete_amount(self):
        for sample in FIXTURE['frames'].values():
            facts=cart.footer_facts(sample['records'],sample['height'])
            reader=Mock(return_value=[self.crop()])
            cart.recover_footer_count(facts,sample['records'],self.frame(),reader)
            self.assertEqual(facts['selected_count'],1)
            self.assertEqual(facts['cart_total_minor'],1564905)
            self.assertEqual(facts['footer_count_diagnostic']['reason'],'supported')
            self.assertEqual(facts['selection_count_evidence'][0]['source_frame_ref'],'current')
            self.assertEqual(facts['selection_count_evidence'][0]['crop_ref'],'local-crop')
            self.assertEqual(reader.call_count,1)

    def test_split_caption_and_parenthesized_count_can_join_only_on_same_line(self):
        sample=FIXTURE['frames']['selected_visible']
        facts=cart.footer_facts(sample['records'],sample['height'])
        rows=[self.crop('领券结算',bounds=[912,2598,1100,2647]),
              self.crop('(1)',bounds=[1105,2598,1168,2647])]
        cart.recover_footer_count(facts,sample['records'],self.frame(),Mock(return_value=rows))
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(len(facts['selection_count_evidence']),2)

    def test_full_footer_provenance_keeps_raw_decimal_text_and_tight_retry_is_bounded(self):
        sample=FIXTURE['frames']['selected_visible']
        facts=cart.footer_facts(sample['records'],sample['height'])
        discount=self.crop('共减1349.95 | 查看明细',bounds=[343,2641,793,2679])
        wrong_frame={**discount,'source_frame_ref':'other'}
        reader=Mock(side_effect=[[self.crop('领券结算()'),discount,wrong_frame],[self.crop()]])
        cart.recover_footer_count(facts,sample['records'],self.frame(),reader)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(reader.call_count,2)
        self.assertEqual([row['text'] for row in facts['footer_ocr_records']],
                         ['领券结算()','共减1349.95 | 查看明细','领券结算(1)'])
        self.assertTrue(all(row['source_frame_ref']=='current' for row in facts['footer_ocr_records']))
        self.assertEqual(reader.call_args_list[0].args[1][::2],[0,1280])

    def test_missing_stale_other_line_or_conflicting_crop_never_uses_model_count(self):
        sample=FIXTURE['frames']['selected_visible']
        for rows in ([],[self.crop('领券结算()')],[self.crop(source_frame_ref='old')],
                     [self.crop(bounds=[912,2400,1168,2450])],
                     [self.crop('结算(2)',bounds=[90,2598,300,2647])],
                     [self.crop(),self.crop('领券结算(2)')],
                     [self.crop('(1)')]):
            facts=cart.footer_facts(sample['records'],sample['height'])
            cart.recover_footer_count(facts,sample['records'],self.frame(),Mock(return_value=rows))
            self.assertIsNone(facts['selected_count'])
            self.assertNotIn('selection_count_evidence',facts)
            self.assertEqual(facts['cart_total_minor'],1564905)

    def test_selected_item_offscreen_does_not_turn_footer_one_into_model_zero(self):
        runtime=Mock();sample=FIXTURE['frames']['selected_offscreen']
        runtime._frame_words.return_value=sample['records']
        runtime.text_reader.read_crop.return_value=[self.crop()]
        runtime.engine.call.return_value={'status':'WAITING_USER','evidence_refs':['current'],
            'data':{'page':{'page_type':'CART','platform':'TAOBAO_FAMILY'},
                    'cart':{'selected_count':0,'total_minor':None,'visible_items':[]}}}
        with patch.object(cart,'reading_fingerprint',return_value='same-image'):
            facts=cart.read(runtime,'task',{'platform':'TAOBAO_FAMILY','user_cart_ack':'explicit-confirm'},self.frame(),lambda:True)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(facts['basket_total_minor'],1564905)
        self.assertEqual(cart.gaps(facts),[])
        self.assertEqual(facts['selected_items'],[])
        self.assertFalse(facts['item_details_complete'])
        runtime.device.execute.assert_not_called()

    def test_existing_count_conflict_is_not_repaired_by_a_convenient_crop(self):
        sample=FIXTURE['frames']['selected_visible']
        facts=cart.footer_facts(sample['records'],sample['height'])
        facts['footer_conflicts']=['selected_count']
        reader=Mock(return_value=[self.crop()])
        cart.recover_footer_count(facts,sample['records'],self.frame(),reader)
        reader.assert_not_called()
        self.assertIsNone(facts['selected_count'])


if __name__=='__main__':unittest.main()
