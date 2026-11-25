"""Replay visible small print from 48b9 without inventing rewards or savings."""
import json
import copy
import unittest
from pathlib import Path
import test_mobile_host
from guided_offer_proof import read_offers
from guided_readings import offer_summary
from guided_offer_rules import observed_rules
from guided_offer_surface import content_ended
import guided_cart_promotions as promotions

FIXTURE=json.loads((Path(__file__).parent/'fixtures/offer-rules-058.json').read_text())

class OfferRules058Tests(unittest.TestCase):
    def test_actual_small_print_survives_model_omission_as_scoped_rules(self):
        f=FIXTURE
        facts,_=read_offers({},f['records'],[],f['ref'],f['dimensions'])
        rules=facts['offer_rules']
        self.assertEqual({r['kind'] for r in rules},{'non_stackable','included_benefits','price_estimate'})
        restricted=next(r for r in rules if r['kind']=='non_stackable')
        self.assertEqual(restricted['scope'],'section')
        self.assertEqual(restricted['scope_label'],'店铺优惠')
        self.assertEqual(restricted['evidence_bounds'],[71,1706,632,1747])
        self.assertFalse(facts['offers'])
        summary=offer_summary({'offers':{'ref':f['ref'],'state':'partial','facts':facts}}, {})
        self.assertEqual(summary['offer_rules'],rules)
        from dealpilot_algorithm.purchase import purchase_report
        report=purchase_report({'offers':summary['offers'],'offer_rules':summary['offer_rules']})
        self.assertEqual({r['kind'] for r in report['offer_rules']},{'non_stackable','included_benefits','price_estimate'})
        self.assertEqual(report['benefits'],[])
        self.assertFalse(any('天猫积分' in r['source_text'] for r in rules))

    def test_rules_cannot_use_foreign_frame_or_hidden_background(self):
        f=FIXTURE;records=[{**r,'source_frame_ref':'old'} for r in f['records']]
        self.assertEqual(observed_rules(records,f['ref'],f['dimensions']),[])
        facts,_=read_offers({'surface':{'bounds':[0,505,1280,1300]}},f['records'],[],f['ref'],f['dimensions'])
        self.assertEqual(facts['offer_rules'],[])
        facts,_=read_offers({},f['records'],[],f['ref'],f['dimensions'],allow_observed_rewards=False)
        self.assertEqual(facts['offer_rules'],[])

    def test_jd_footer_keeps_estimate_warning_in_its_own_panel(self):
        words=[{'text':'以上仅为初步预估，不代表最终价格，点击查看规则','bounds':[167,1700,1110,1740]}]
        facts,_=read_offers({},words,[],'jd',{ 'width':1280,'height':2772})
        self.assertEqual(len(facts['offer_rules']),1)
        self.assertEqual(facts['offer_rules'][0]['kind'],'price_estimate')
        self.assertEqual(facts['offer_rules'][0]['scope'],'section')
        self.assertFalse(facts['offers'])
        from dealpilot_algorithm.purchase import purchase_report
        self.assertEqual(len(purchase_report({'offer_rules':facts['offer_rules']})['offer_rules']),1)

    def test_split_tmall_reward_and_explicit_coin_redemption_keep_distinct_semantics(self):
        rows=[{'text':'天猫积分','bounds':[40,500,220,540]},
              {'text':'购买预估可得','bounds':[40,548,320,588]},
              {'text':'1299天猫积分','bounds':[40,596,390,636]},
              {'text':'可使用200淘金币抵扣，适用条件以结算页为准','bounds':[40,800,900,840]}]
        facts,_=read_offers({},rows,[],'saved',{'width':1280,'height':2772})
        points=[r for r in facts['offers'] if r['kind']=='POINTS'];coins=[r for r in facts['offers'] if r['benefit_type']=='coin_redemption']
        self.assertEqual(len(points),1)
        self.assertEqual(points[0]['observed_reward'],{'quantity':1299,'unit':'天猫积分'})
        self.assertEqual(len(coins),1)
        self.assertIsNone(coins[0]['amount_minor'])
        self.assertEqual(coins[0]['evidence_binding'],'ocr_benefit_region')
        from dealpilot_algorithm.purchase import purchase_report
        report=purchase_report({'offers':facts['offers']})
        self.assertEqual(len(report['benefits']),2)
        earned=next(r for r in report['benefits'] if r['benefit_type']=='points')
        spent=next(r for r in report['benefits'] if r['benefit_type']=='coin_redemption')
        self.assertEqual(earned['reward']['quantity'],1299)
        self.assertEqual(earned['reward']['program'],'天猫积分')
        self.assertEqual(spent['reward']['direction'],'redemption')
        self.assertEqual(spent['reward']['quantity'],200)
        self.assertIsNone(spent['reward']['cash_equivalent_minor'])
        summary=offer_summary({'detail':{'ref':'detail','facts':{'benefit_offers':[points[0]]}},
            'offers':{'ref':'saved','state':'read','facts':{'offers':[points[0]]}}},{})
        self.assertEqual(len(summary['offers']),1)
        self.assertEqual(summary['offers'][0]['evidence_refs'],['saved','detail'])
        from guided_readings import project
        detail_facts,_=read_offers({},rows,[],'detail',{'width':1280,'height':2772})
        context={'runtime':{'side':'SOURCE'},'guided':{'step':'detail'},'guided_readings':{'source':{
            'detail':{'ref':'detail','state':'read','facts':{'title':'商品','benefit_offers':detail_facts['offers']}}}}}
        project(context,{}, {'status':'HUMAN_WAIT'})
        self.assertEqual(len(context['guided']['purchase']['benefits']),2)
        self.assertTrue(all(o['evidence_refs']==['detail'] for o in context['guided']['offers']))

    def test_direct_reduction_survives_real_expiry_glyph_error_without_changing_digits(self):
        f=FIXTURE;facts,_=read_offers({},f['records'],f['model'],f['ref'],f['dimensions'])
        direct=[o for o in facts['offers'] if o.get('kind')=='DIRECT_DISCOUNT']
        self.assertEqual(len(direct),1)
        self.assertEqual(direct[0]['amount_minor'],84995)
        self.assertEqual(direct[0]['evidence_bounds'],[79,2033,1242,2184])
        bad=copy.deepcopy(f['model']);bad[0]['source_fragments'][0]='¥849.85 立减优惠'
        rejected,_=read_offers({},f['records'],bad,f['ref'],f['dimensions'])
        self.assertFalse(rejected['offers'])

    def test_sticky_disclaimer_does_not_prove_clipped_card_is_end(self):
        surface={'offer_surface':{'bounds':[0,505,1280,2585],'content_bounds':[76,614,1203,2577]}}
        self.assertTrue(content_ended(surface,FIXTURE['records']))
        clipped=[{'text':'商品优惠券(限领3张)','bounds':[391,2261,829,2303]},
                 {'text':'满8000可用','bounds':[127,2335,327,2370]},
                 {'text':'以上优惠为系统根据可享活动优惠的预估值,查看详情>','bounds':[35,2446,1059,2487]}]
        self.assertFalse(content_ended(surface,clipped))

    def test_discount_decimal_requires_current_crop_and_preserves_raw_text(self):
        frame={'width':1280,'height':2772,'targets':[]};row={'text':'共减134995 1查看明细へ','bounds':[343,2641,793,2679]}
        proof={'text':'共减1349.95 | 查看明细','bounds':[343,2641,793,2679],'source_frame_ref':'f','crop_ref':'crop'}
        actual=promotions.read(frame,[row],'f',[proof])
        self.assertEqual(actual['discount_total_minor'],134995)
        self.assertEqual(actual['discount_summary'][0]['original_text'],row['text'])
        for records in ([],[{**proof,'source_frame_ref':'old'}],[{**proof,'text':'共减1348.95 | 查看明细'}]):
            self.assertIsNone(promotions.read(frame,[row],'f',records)['discount_total_minor'])
        self.assertIsNone(promotions.read(frame,[row],'f',[proof,{**proof,'text':'共减1347.95'}])['discount_total_minor'])
        for native_text in ('共减1349.95','查看明细'):
            with_native={**frame,'targets':[{'text':native_text}]}
            self.assertIsNone(promotions.read(with_native,[row],'f',[])['discount_total_minor'])

if __name__=='__main__':unittest.main()
