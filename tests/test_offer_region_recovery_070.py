"""Real saved TB pixels/OCR; independent crop engine is offline macOS Vision."""
import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers, pixel_evidence
from guided_offer_regions import resolve, clipped_card_region
from guided_offer_recovery import recover_reward_rows
from guided_readings import HandoffReadings

FIXTURE=Path(__file__).parent/'fixtures/offer-proof-070'
DATA=json.loads((FIXTURE/'evidence.json').read_text())


class OfferRegionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.data=copy.deepcopy(DATA)
        self.frame={'observation_id':DATA['ref'],'width':1280,'height':2772}
        self.coin=next(r for r in self.data['model'] if r['kind']=='COINS')
        self.discount=next(r for r in self.data['model'] if r['kind']=='DIRECT_DISCOUNT')
        self.reader=Mock(return_value=self.data['crop_records'])

    def facts(self, records=None, model=None):
        return read_offers({},self.data['records'] if records is None else records,
                           self.data['model'] if model is None else model,DATA['ref'],self.frame)[0]

    def test_real_strip_hashes_and_independent_engine_are_explicit(self):
        self.assertEqual(DATA['crop_engine'],'macOS Vision')
        self.assertEqual(hashlib.sha256((FIXTURE/'offer-strip.png').read_bytes()).hexdigest(),DATA['strip_sha256'])
        self.assertEqual(hashlib.sha256((FIXTURE/'coins-2x.png').read_bytes()).hexdigest(),DATA['crop_sha256'])
        self.assertTrue(any('25999元' in r['text'] for r in DATA['records']))
        self.assertTrue(any('259.99元' in r['text'] for r in DATA['crop_records']))

    def test_seven_pixel_clipped_status_is_completed_on_same_card(self):
        row=pixel_evidence(self.discount,self.frame)
        self.assertEqual(row['evidence_bounds'],[44,1963,1235,2140])
        bound=resolve(row,self.data['records'])
        self.assertEqual(bound['bounds'],[44,1956,1242,2140])
        self.assertEqual(bound['binding'],'model_region_complete_ocr_edge')
        offer=self.facts(model=[self.discount])['offers'][0]
        self.assertEqual((offer['amount_minor'],offer['threshold_minor'],offer['applied']), (140000,0,'APPLIED'))
        self.assertEqual(offer['checks'],[])

    def test_edge_does_not_pull_status_from_other_card_or_change_negative_status(self):
        for change in ({'bounds':[1080,1910,1242,1951]}, {'text':'未亨优惠'},
                       {'source_frame_ref':'older'}):
            with self.subTest(change=change):
                records=[{**r,**change} if r['text']=='已享优惠' else r for r in self.data['records']]
                self.assertIsNone(resolve(pixel_evidence(self.discount,self.frame),records))
                self.assertEqual(self.facts(records=records,model=[self.discount])['offers'],[])

    def test_card_needs_its_own_unique_label_and_amount_anchor(self):
        row=pixel_evidence(self.discount,self.frame)
        for records in ([r for r in self.data['records'] if r['text']!='立减优惠'],
                        [r for r in self.data['records'] if r['text']!='1400'],
                        self.data['records']+[{'text':'店铺优惠券','bounds':[400,2100,650,2130]}]):
            self.assertIsNone(clipped_card_region(row,records))

    def test_saved_crop_recovers_decimal_only_after_exact_independent_read(self):
        facts=self.facts()
        self.assertFalse(any(o['kind']=='COINS' for o in facts['offers']))
        recover_reward_rows(facts,self.data['records'],self.frame,self.reader)
        coin=next(o for o in facts['offers'] if o['kind']=='COINS')
        self.assertEqual(coin['amount_minor'],25999)
        self.assertIn('259.99',coin['text'])
        self.assertEqual(coin['amount_resolution'],'integer_ocr_missing_decimal')
        self.assertEqual(coin['evidence_origin'],'saved_image_crop_ocr')
        self.reader.assert_called_once_with(self.frame,DATA['crop_bounds'])
        self.assertEqual(facts['region_rereads'][0]['reason'],'supported')
        self.assertTrue(any('25999' in r['text'] for r in facts['region_rereads'][0]['original_records']))
        self.assertFalse(any('25999' in i.get('text','') for i in facts['issues']))

    def test_existing_explicit_decimal_conflict_never_prefers_crop_or_model(self):
        records=[{**r,'text':r['text'].replace('25999','259.98')} for r in self.data['records']]
        facts=self.facts(records=records)
        recover_reward_rows(facts,records,self.frame,self.reader)
        self.assertFalse(any(o['kind']=='COINS' for o in facts['offers']))
        self.assertEqual(facts['region_rereads'][0]['reason'],'explicit_amount_conflict')

    def test_wrong_integer_different_crop_digits_or_model_amount_stays_pending(self):
        for replacement in ('259.98','25999','259.9'):
            with self.subTest(replacement=replacement):
                crop=[{**r,'text':r['text'].replace('259.99',replacement)} for r in DATA['crop_records']]
                facts=self.facts()
                recover_reward_rows(facts,self.data['records'],self.frame,Mock(return_value=crop))
                self.assertFalse(any(o['kind']=='COINS' for o in facts['offers']))
                self.assertTrue(facts['candidates'])
        self.coin.update(amount_minor=2599900,source_text='淘金币 淘金币可抵25999元',
                         source_fragments=['淘金币','淘金币可抵25999元'])
        facts=self.facts()
        recover_reward_rows(facts,self.data['records'],self.frame,self.reader)
        self.assertFalse(any(o['kind']=='COINS' for o in facts['offers']))

    def test_foreign_missing_or_ambiguous_crop_and_cross_card_bounds_are_rejected(self):
        records=self.data['crop_records']
        cases=[[],[{**r,'source_frame_ref':'old'} for r in records],
               [{**r,'crop_ref':None} for r in records],
               [{**r,'bounds':[47,2300,595,2341]} for r in records],
               records+[{'text':'淘金币可抵259.98元','bounds':[44,2210,590,2250],
                         'source_frame_ref':DATA['ref'],'crop_ref':'same'}]]
        for crop in cases:
            facts=self.facts()
            recover_reward_rows(facts,self.data['records'],self.frame,Mock(return_value=crop))
            self.assertFalse(any(o['kind']=='COINS' for o in facts['offers']))
        self.coin.update(evidence_bounds=[0,1900,1280,2400],coordinate_space='pixels')
        facts=self.facts()
        recover_reward_rows(facts,self.data['records'],self.frame,self.reader)
        self.reader.assert_not_called()

    def test_crop_exception_is_diagnostic_and_does_not_erase_pending(self):
        facts=self.facts()
        recover_reward_rows(facts,self.data['records'],self.frame,Mock(side_effect=OSError('unavailable')))
        self.assertEqual(facts['region_rereads'][0]['reason'],'crop_unavailable')
        self.assertTrue(facts['candidates'])
        self.assertTrue(facts['issues'])

    def test_saved_reading_pipeline_projects_real_crop_value_without_reducing_cart_total(self):
        ref=DATA['ref'];key=('task','source','offers:'+ref,ref)
        reading={'section':'offers','ref':ref,'state':'pending','reading_epoch':'epoch',
                 'platform':'TAOBAO_FAMILY','title':'示例商品','width':1280,'height':2772,
                 'native':{'surface':{'bounds':[0,1945,1280,2285]},'offers':[]}}
        guide={'platform':'TAOBAO_FAMILY','step':'read_offers','reading_epoch':'epoch',
               'offer_evidence':[{'ref':ref,'scope':'detail'}]}
        task={'status':'RUNNING','context':{'guided':guide,'runtime':{'side':'SOURCE'},
              'guided_readings':{'source':{key[2]:copy.deepcopy(reading)}}}}
        with tempfile.TemporaryDirectory() as folder:
            runtime=Mock();runtime._stopping.is_set.return_value=False
            runtime._condition=threading.RLock();runtime._reading_jobs={key}
            runtime.store.data_dir=Path(folder);runtime.store.get_task.return_value=task
            runtime.store.update_task.side_effect=lambda _,patch:task.update(patch)
            runtime._frame_words.return_value=self.data['records']
            runtime.text_reader.read_crop.return_value=self.data['crop_records']
            runtime.engine.call.return_value={'data':{'page':{'platform':'TAOBAO_FAMILY',
                'page_type':'OFFER_PANEL','page_loaded':True},'discount':{'offers':self.data['model']}}}
            HandoffReadings._read_saved(runtime,key,reading)
        saved=task['context']['guided_readings']['source'][key[2]]
        self.assertEqual(saved['state'],'read')
        self.assertEqual(saved['facts']['region_rereads'][0]['reason'],'supported')
        public=task['context']['guided']
        self.assertIn('259.99',public['background_note'])
        self.assertNotIn('25999',public['background_note'])
        self.assertEqual(public['purchase']['baseline']['status'],'pending')
        self.assertEqual(public['purchase']['missing_information'],[])
        self.assertEqual(runtime.text_reader.read_crop.call_count,1)


if __name__=='__main__':unittest.main()
