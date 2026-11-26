"""Real 1299-point omission: saved OCR -> guide offers -> non-cash benefits."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers, merge_repair, needs_offer_reread
from guided_readings import offer_summary
from dealpilot_algorithm.purchase import purchase_report


class RewardOmissionTests(unittest.TestCase):
    def fixture(self):
        return json.loads((ROOT/'tests/fixtures/taobao-reward-1299-20261125.json').read_text())

    def test_actual_ocr_reward_omitted_by_model_reaches_purchase_benefits(self):
        data=self.fixture()
        self.assertIn('1299积分',data['collected_reward_fact']['text'])
        self.assertFalse(any('1299积分' in row['source_text'] for row in data['model']))
        facts,_=read_offers({'surface':{'bounds':[0,505,1280,2582]}},data['ocr'],data['model'],data['ref'],data['dimensions'])
        reward=next(row for row in facts['offers'] if row['kind']=='POINTS')
        self.assertEqual(reward['evidence_bounds'],[47,2129,687,2170])
        self.assertEqual(reward['source_text'],'天猫积分购买预计可得1299积分')
        self.assertEqual(reward['condition'],reward['source_text'])
        self.assertEqual(reward['verification'],'image_observed')
        self.assertIsNone(reward['amount_minor'])
        self.assertIn(reward,facts['candidates'])
        guide={'platform':'TAOBAO_FAMILY','offer_evidence':[{'ref':data['ref'],'scope':'detail'}],
               'cart_frame_ref':'cart','cart':{'quote_scope':'user_selected_cart','basket_total_minor':1445100,'selected_count':2}}
        summary=offer_summary({'offers':{'ref':data['ref'],'state':'partial','facts':facts}},guide)
        guide['offers']=summary['offers']
        report=purchase_report(guide,quote_verified=True)
        self.assertEqual(len(report['benefits']),1)
        self.assertEqual(report['baseline']['amount_minor'],1445100)
        item=report['benefits'][0]
        self.assertEqual(item['evidence_bounds'],[47,2129,687,2170])
        self.assertEqual(item['reward']['quantity'],1299)
        self.assertEqual(item['reward']['unit'],'积分')
        self.assertEqual(item['reward']['quantity_basis'],'estimated')
        self.assertEqual(item['reward']['status'],'conditional')
        self.assertEqual(item['reward']['evidence_refs'],[data['ref']])
        self.assertIsNone(item['reward']['expiry_text'])
        self.assertIsNone(item['reward']['cash_equivalent_minor'])

    def test_a_reward_found_by_ocr_or_a_plain_price_label_does_not_cost_a_reread(self):
        data=self.fixture()
        facts,_=read_offers({'surface':{'bounds':[0,505,1280,2582]}},data['ocr'],data['model'],data['ref'],data['dimensions'])
        # The OCR reward is kept as a candidate, but it is not a row the model got wrong.
        self.assertTrue(facts['candidates'])
        self.assertEqual(facts['repairable_candidates'],0)
        self.assertFalse(needs_offer_reread(facts,{}))
        plain={'amount_minor':599900,'label':'商品价格'}
        self.assertFalse(needs_offer_reread({**facts,'display_price':None},{'display_price':plain}))
        placed={'amount_minor':549900,'label':'券后价'}
        self.assertTrue(needs_offer_reread({**facts,'display_price':None},{'display_price':placed}))
        self.assertFalse(needs_offer_reread({**facts,'display_price':{'amount_minor':549900}},{'display_price':placed}))
        unsupported=copy.deepcopy(data['model'][0])
        unsupported.update(source_text='满999减100',source_fragments=['满999减100'])
        missed,_=read_offers({'surface':{'bounds':[0,505,1280,2582]}},data['ocr'],data['model']+[unsupported],
                             data['ref'],data['dimensions'])
        self.assertEqual(missed['repairable_candidates'],1)
        self.assertTrue(needs_offer_reread(missed,{}))

    def test_ocr_only_cash_balances_and_ambiguous_rewards_do_not_enter_offers(self):
        for text in ['立减1299元','账户积分余额1299积分','预计可得12.99积分','预计可得129,9积分',
                     '预计可得1299积分或预计可得299积分']:
            facts,_=read_offers({},[{'text':text,'bounds':[40,500,700,550]}],[],'saved',{'width':1280,'height':2772})
            self.assertFalse(facts['offers'],text)

    def test_reward_units_without_clear_quantity_remain_visible_gaps(self):
        for text in ['购买可得积分，数量以实际订单为准','返京豆，具体数量待订单完成后确认','淘金币使用规则未展示']:
            facts,_=read_offers({},[{'text':text,'bounds':[40,500,700,550]}],[],'saved',{'width':1280,'height':2772})
            self.assertFalse(facts['offers'])
            self.assertTrue(any(issue['reason']=='reward_details_unconfirmed' and issue['text']==text
                                and issue['ref']=='saved' and issue['evidence_bounds']==[40,500,700,550]
                                for issue in facts['issues']))

    def test_reward_requires_current_valid_image_region_and_valid_page(self):
        row={'text':'天猫积分购买预计可得1299积分','bounds':[47,2129,687,2170]}
        for records,dimensions,options in [([{**row,'source_frame_ref':'old'}],{'width':1280,'height':2772},{}),
                ([{**row,'bounds':[47,2129,687,2900]}],{'width':1280,'height':2772},{}),
                ([{**row,'bounds':[]}],{'width':1280,'height':2772},{}),([row],None,{}),
                ([row],{'width':1280,'height':2772},{'allow_observed_rewards':False})]:
            facts,_=read_offers({},records,[],'current',dimensions,**options)
            self.assertFalse(facts['offers'])
        facts,_=read_offers({'surface':{'bounds':[0,505,1280,2000]}},[row],[],'current',{'width':1280,'height':2772})
        self.assertFalse(facts['offers'])

    def test_wrapped_bean_conditions_are_kept_and_do_not_duplicate_verified_model(self):
        records=[{'text':'返京豆京东购物返京豆，订单完成后最高可返539京豆。特殊','bounds':[82,2352,1173,2395]},
                 {'text':'渠道订单不参与购物返豆，以订单实际返豆为准。','bounds':[230,2413,1061,2453]}]
        facts,_=read_offers({},records,[],'saved',{'width':1280,'height':2772})
        self.assertEqual(len(facts['offers']),1)
        row=facts['offers'][0]
        self.assertIn('渠道订单不参与',row['condition'])
        self.assertEqual(row['evidence_bounds'],[82,2352,1173,2453])
        model={**copy.deepcopy(row),'source_text':row['text'],'coordinate_space':'pixels'}
        verified,_=read_offers({},records,[model],'saved',{'width':1280,'height':2772})
        self.assertEqual(len(verified['offers']),1)
        self.assertEqual(verified['offers'][0]['verification'],'image_verified')
        merge_repair(facts,verified)
        self.assertEqual(len(facts['offers']),1)
        self.assertEqual(facts['offers'][0]['verification'],'image_verified')
        self.assertFalse(facts['candidates'])


if __name__=='__main__':unittest.main()
