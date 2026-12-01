"""Replay one saved JD offer card: preserve terms and identify price components."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers, pixel_evidence, price_breakdown_relation
from dealpilot_algorithm.purchase import offer_ledger
from offer_interpretation import build, fallback

DATA=json.loads((ROOT/'tests/fixtures/offer-card-090/offer.json').read_text())


class OfferCardTests(unittest.TestCase):
    def setUp(self):
        self.data=copy.deepcopy(DATA)
        self.return_row=next(r for r in self.data['model'] if r['label']=='满30元返5元券')

    def read(self, row=None, records=None):
        return read_offers({},self.data['records'] if records is None else records,
                           [row or self.return_row],self.data['ref'],self.data['dimensions'])[0]

    def test_real_wrapped_return_preserves_timing_threshold_and_limit(self):
        facts=self.read()
        row=next(r for r in facts['offers'] if r.get('evidence_binding')=='ocr_wrapped_return_card')
        self.assertIn('收货后 8天返满30-5元券',row['text'])
        self.assertIn('先到先得',row['text'])
        self.assertNotIn('实付满30',row['text'])  # no invented OCR correction
        ledger=offer_ledger([row])
        self.assertEqual(ledger[0]['benefit_type'],'later_reward')
        self.assertIsNone(ledger[0]['amount_minor'])
        self.assertEqual(ledger[0]['application_basis'],'not_cash')
        result=fallback(build({'purchase':{'offer_ledger':ledger}}))
        self.assertEqual(result['sources'][0]['section'],'rewards')
        self.assertTrue(any('8' in r['condition'] for r in result['rows']))

    def test_wrong_digit_decimal_status_or_foreign_frame_cannot_support_model(self):
        for before,after in [('8天','9天'),('5元券','5.1元券'),('先到先得','已抵扣先到先得')]:
            with self.subTest(after=after):
                row=copy.deepcopy(self.return_row)
                row['source_fragments']=[s.replace(before,after) for s in row['source_fragments']]
                row['source_text']=row['source_text'].replace(before,after)
                self.assertFalse(any(r.get('evidence_binding')=='ocr_wrapped_return_card' for r in self.read(row)['offers']))
        records=[{**r,'source_frame_ref':'another-frame'} for r in self.data['records']]
        self.assertFalse(any(r.get('evidence_binding')=='ocr_wrapped_return_card' for r in self.read(records=records)['offers']))

    def test_moved_continuation_or_wide_two_card_region_is_not_one_paragraph(self):
        records=copy.deepcopy(self.data['records'])
        next(r for r in records if r['text'].startswith('到先得'))['bounds']=[360,2200,1095,2241]
        self.assertFalse(any(r.get('evidence_binding')=='ocr_wrapped_return_card' for r in self.read(records=records)['offers']))
        row={**self.return_row,'evidence_bounds':[0,600,1000,900]}
        self.assertFalse(any(r.get('evidence_binding')=='ocr_wrapped_return_card' for r in self.read(row)['offers']))

    def test_formula_summary_and_named_part_are_never_extra_saving(self):
        summary=next(r for r in self.data['model'] if r['source_text']=='领取国补购买立减¥532')
        facts=self.read(summary)
        row=next(r for r in facts['offers'] if r['source_text']=='领取国补购买立减¥532')
        self.assertEqual(row['relation'],'price_component_summary')
        part={'text':'限时立减32','amount_minor':3200,'verification':'image_verified'}
        part.update(price_breakdown_relation(part,self.data['records'],self.data['ref'],self.data['dimensions']))
        self.assertEqual(part['relation'],'price_component')
        payload=build({'purchase':{'offer_ledger':offer_ledger([row,part]),
                      'baseline':{'amount_minor':406700,'status':'verified'}}})
        self.assertEqual(len(payload['price_components']),2)
        self.assertEqual(payload['sources'],[])
        self.assertEqual(payload['baseline']['amount_minor'],406700)

    def test_conflicting_arithmetic_or_unrelated_same_amount_is_not_a_relationship(self):
        row={'text':'领取国补购买立减¥532','amount_minor':53200}
        for old,new in [('4599','4598'),('4067','4066'),('¥532','¥533')]:
            records=[{**r,'text':r['text'].replace(old,new)} for r in self.data['records']]
            self.assertEqual(price_breakdown_relation(row,records,self.data['ref'],self.data['dimensions']),{})
        for text in ('满100减32','学生优惠32','限时立减32，需购买会员','减32'):
            self.assertEqual(price_breakdown_relation({'text':text,'amount_minor':3200},self.data['records'],self.data['ref'],self.data['dimensions']),{})
        independent={'text':'支付优惠¥500；满8000元可用','bounds':[50,2300,1000,2380]}
        self.assertEqual(price_breakdown_relation({**independent,'amount_minor':50000},
                         self.data['records']+[independent],self.data['ref'],self.data['dimensions']),{})
        duplicate={'text':'领取国补购买立减¥532','bounds':[50,2300,1000,2380]}
        self.assertEqual(price_breakdown_relation({'text':duplicate['text'],'amount_minor':53200,
                         'evidence_bounds':duplicate['bounds']},self.data['records']+[duplicate],
                         self.data['ref'],self.data['dimensions']),{})
        records=[{**r,'bounds':[r['bounds'][0],2200,r['bounds'][2],2230]} if r['text']=='限时立减32' else r for r in self.data['records']]
        self.assertEqual(price_breakdown_relation({'text':'限时立减32','amount_minor':3200},records,self.data['ref'],self.data['dimensions']),{})


if __name__=='__main__':unittest.main()
