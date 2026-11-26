"""Actual right-clipped JD amount stays unknown; complete inputs are separate cases."""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers, merge_repair
from guided_readings import offer_summary
from guided_offer_recovery import pending_source_text

FIXTURE=Path(__file__).parent/'fixtures/offer-clipped-071'
DATA=json.loads((FIXTURE/'evidence.json').read_text())


class ClippedOfferAmountTests(unittest.TestCase):
    def read_real(self):
        return read_offers({},DATA['records'],[DATA['model']],DATA['ref'],DATA)[0]

    def test_real_model_null_and_clipped_ocr_cannot_become_one_yuan(self):
        self.assertIsNone(DATA['model']['amount_minor'])
        self.assertEqual(hashlib.sha256((FIXTURE/'clipped-card.png').read_bytes()).hexdigest(),DATA['crop_sha256'])
        self.assertTrue(any('限时立减1' in r['text'] for r in DATA['records']))
        facts=self.read_real()
        self.assertEqual(facts['offers'],[])
        self.assertEqual(facts['issues'][0]['reason'],'amount_explicitly_unconfirmed')
        self.assertEqual(facts['candidates'][0]['source_text'],DATA['model']['source_text'])
        self.assertIsNone(facts['candidates'][0]['amount_minor'])
        self.assertEqual(facts['issues'][0]['ref'],DATA['ref'])
        self.assertTrue(facts['issues'][0]['evidence_bounds'])

    def test_repair_with_same_explicit_unknown_cannot_promote_the_partial_digits(self):
        facts=self.read_real();extra=self.read_real()
        merge_repair(facts,extra)
        self.assertEqual(facts['offers'],[])
        self.assertTrue(facts['candidates'])
        self.assertTrue(facts['issues'])

    def test_same_clipped_native_phrase_cannot_bypass_the_explicit_unknown(self):
        for text in (DATA['model']['source_text'], '限时立减1'):
            with self.subTest(text=text):
                facts,_=read_offers({'offers':[{'text':text}]},DATA['records'],
                    [DATA['model']],DATA['ref'],DATA)
                self.assertEqual(facts['offers'],[])
                self.assertTrue(any(i['source']=='native' and
                    i['reason']=='amount_explicitly_unconfirmed' for i in facts['issues']))

    def test_conflicting_model_duplicates_remain_unknown_in_both_orders(self):
        guessed={**DATA['model'],'amount_minor':100}
        for rows in ([DATA['model'],guessed],[guessed,DATA['model']]):
            facts,_=read_offers({},DATA['records'],rows,DATA['ref'],DATA)
            self.assertEqual(facts['offers'],[])
            self.assertTrue(facts['issues'])

    def test_repair_cannot_clear_unknown_by_filling_a_number_without_new_evidence(self):
        guessed={**DATA['model'],'amount_minor':100}
        for reverse in (False,True):
            facts=self.read_real()
            extra,_=read_offers({},DATA['records'],[guessed],DATA['ref'],DATA)
            self.assertEqual(extra['offers'][0]['amount_minor'],100)
            if reverse:facts,extra=extra,facts
            merge_repair(facts,extra)
            self.assertEqual(facts['offers'],[])
            self.assertTrue(any(i['reason']=='amount_explicitly_unconfirmed' for i in facts['issues']))
            self.assertTrue(any(o.get('amount_minor') is None for o in facts['candidates']))

    def test_different_evidence_frame_is_not_vetoed_by_prior_unknown(self):
        facts=self.read_real()
        extra=self.complete(1)
        merge_repair(facts,extra)
        self.assertEqual(facts['offers'][0]['amount_minor'],100)
        self.assertEqual(facts['offers'][0]['evidence_ref'],'complete')

    def test_separate_complete_native_amount_is_not_vetoed_by_clipped_model_text(self):
        text='限时立减1元';box=[100,600,500,650]
        facts,_=read_offers({'offers':[{'text':text}]},
            [*DATA['records'],{'text':text,'bounds':box}],
            [DATA['model']],DATA['ref'],DATA)
        self.assertEqual(len(facts['offers']),1)
        self.assertEqual(facts['offers'][0]['amount_minor'],100)
        self.assertEqual(facts['offers'][0]['text'],text)

    def test_public_pending_text_does_not_present_the_clipped_digit_as_a_value(self):
        facts=self.read_real();issue=facts['issues'][0]
        self.assertEqual(pending_source_text(issue),'优惠金额待核')
        facts['missing_information']=[{'reason':issue['reason'],'source_text':issue['text'],
                                      'evidence_ref':DATA['ref']}]
        result=offer_summary({'offers':{'ref':DATA['ref'],'state':'partial','facts':facts}}, {})
        self.assertEqual(result['offers'],[])
        self.assertEqual(result['missing_information'][0]['source_text'],'优惠金额待核')
        self.assertIn('限时立减1',result['issues'][0]['text'])  # Diagnostics stay verbatim.

    @staticmethod
    def complete(value, explicit=True, native=False):
        text='限时立减'+str(value)+'元';box=[100,100,500,150]
        row={'source_text':text,'kind':'DIRECT_DISCOUNT','evidence_ref':'complete',
             'source_fragments':[text],'evidence_bounds':box}
        if explicit:row['amount_minor']=value*100
        return read_offers({'offers':[{'text':text}]} if native else {},
            [{'text':text,'bounds':box}],[] if native else [row],'complete',{'width':600,'height':1000})[0]

    def test_complete_same_frame_explicit_amounts_remain_verified(self):
        for value in (1,100,1200,1500):
            with self.subTest(value=value):
                facts=self.complete(value)
                self.assertEqual(facts['offers'][0]['amount_minor'],value*100)
                self.assertEqual(facts['offers'][0]['verification'],'image_verified')
                self.assertEqual(facts['offers'][0]['checks'],[])

    def test_absent_field_and_native_complete_text_keep_existing_extraction(self):
        for native in (False,True):
            facts=self.complete(1200,explicit=False,native=native)
            self.assertEqual(facts['offers'][0]['amount_minor'],120000)

    def test_non_cash_reward_null_is_not_mistaken_for_an_unknown_cash_discount(self):
        text='订单完成后最高可返1,000京豆';box=[100,100,600,150]
        row={'source_text':text,'kind':'COINS','amount_minor':None,'evidence_ref':'reward',
             'source_fragments':[text],'evidence_bounds':box}
        facts,_=read_offers({},[{'text':text,'bounds':box}],[row],'reward',{'width':800,'height':1000})
        verified=[o for o in facts['offers'] if o['verification']=='image_verified']
        self.assertEqual(len(verified),1)
        self.assertIsNone(verified[0]['amount_minor'])


if __name__=='__main__':unittest.main()
