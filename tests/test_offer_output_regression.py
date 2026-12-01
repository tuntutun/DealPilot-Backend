"""Replay saved offer output, independently of navigation or live models."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'), str(ROOT/'kernel/DealPilot-Algorithm')]
import offer_interpretation as output


def fixture():
    return json.loads((ROOT/'tests/fixtures/output-regression-088.json').read_text())


class OutputRegressionTests(unittest.TestCase):
    def test_real_taobao_two_distinct_discounts_not_three(self):
        report = fixture()['taobao']; before = copy.deepcopy(report)
        result = output.build(report)
        money = [s for s in result['sources'] if '500' in s['text']]
        self.assertEqual(len(money), 2)
        self.assertTrue(any('满5000' in s['text'] for s in money))
        self.assertTrue(any('无使用门槛' in s['text'] for s in money))
        coupon = next(s for s in money if '满5000' in s['text'])
        self.assertIn('¥500；平台优惠', coupon['originals'])
        self.assertEqual(len(coupon['evidence_refs']), 3)
        self.assertFalse(coupon['summary_observations'][0]['is_additional_discount'])
        self.assertEqual(result['baseline']['amount_minor'], 799900)
        self.assertIsNone(result['baseline']['savings_minor'])
        self.assertEqual(report, before)

    def test_ocr_rule_variants_share_one_row_and_keep_all_evidence(self):
        result = output.build(fixture()['taobao'])
        rules = [s for s in result['sources'] if s['id'].startswith('rule-')]
        self.assertEqual(len(rules), 2)
        estimate = next(s for s in rules if '预估' in s['text'])
        self.assertEqual(len(estimate['evidence_refs']), 4)
        self.assertEqual(len(estimate['originals']), 2)

    def test_real_model_omissions_restore_only_missing_rows(self):
        data = fixture(); result = output.build(data['taobao'])
        allowed = {s['id'] for s in result['sources']}
        # New requests contain the single coupon source, not its redundant heading.
        answer = data['model_answer']
        answer['rows'] = [r for r in answer['rows'] if set(r['source_ids']) <= allowed]
        final = output.validate(answer, result)
        self.assertEqual(final['state'], 'ready')
        self.assertEqual(final['editorial_status'], 'partial')
        self.assertEqual(len(final['rows']), len(result['sources']))
        self.assertEqual(final['rows'][0]['description'], answer['rows'][0]['description'])
        self.assertEqual(len(final['fallback_source_ids']), 2)
        self.assertTrue(all(i.startswith('rule-') for i in final['fallback_source_ids']))
        self.assertEqual(final['baseline'], result['baseline'])

    def test_jd_repeated_reward_is_one_benefit_not_repeated_cash(self):
        data = output.build(fixture()['jd'])
        beans = [s for s in data['sources'] if s.get('reward', {}).get('unit') == '京豆']
        self.assertEqual(len(beans), 1)
        self.assertEqual(beans[0]['reward']['quantity'], 322)
        self.assertEqual(len(beans[0]['evidence_refs']), 3)
        self.assertEqual(len(beans[0]['originals']), 3)
        self.assertIsNone(data['additional_savings_minor'])

    def test_ambiguous_summary_does_not_hide_a_distinct_coupon(self):
        ledger = fixture()['taobao']['purchase']['offer_ledger']
        coupon = copy.deepcopy(ledger[0]); summary = copy.deepcopy(ledger[-1])
        another = {**coupon, 'coupon_id':'different', 'threshold_minor':600000,
                   'source_text':'¥500；满6000元减500元家电数码消费券'}
        self.assertEqual(len(output.group_observations([coupon, summary, another])), 3)
        other_product = {**summary, 'product':'another product'}
        self.assertEqual(len(output.group_observations([coupon, other_product])), 2)
        no_identity = {**summary, 'product':None}
        self.assertEqual(len(output.group_observations([coupon, no_identity])), 2)

    def test_unresolved_shop_summary_is_evidence_not_a_saving_opportunity(self):
        report = fixture()['taobao']
        detail = next(r for r in report['purchase']['offer_ledger'] if '无使用门槛' in r['source_text'])
        summary = {**detail, 'source_text':'¥500；店铺优惠', 'label':'店铺优惠',
                   'scope':'SHOP', 'amount_minor':None, 'threshold_minor':None,
                   'evidence_ref':'summary-proof', 'evidence_refs':['summary-proof']}
        report['purchase']['offer_ledger'].append(summary)
        before = copy.deepcopy(report)
        data = output.build(report)
        self.assertEqual(len([r for r in data['sources'] if '500' in r['text']]), 2)
        self.assertEqual(len(data['price_components']), 1)
        component = data['price_components'][0]
        self.assertEqual(component['text'], '¥500；店铺优惠')
        self.assertIn('summary-proof', component['evidence_refs'])
        self.assertEqual(component['originals'], ['¥500；店铺优惠'])
        self.assertFalse(component['is_additional_discount'])
        self.assertNotIn('application', component)
        self.assertNotIn('section', component)
        self.assertFalse(any(r['section'] == 'applied' for r in data['sources']))
        fallback = output.fallback(data)
        self.assertEqual(fallback['price_components'], data['price_components'])
        self.assertFalse(any(r['description'] == component['text'] for r in fallback['rows']))
        answer = {'identity':data['identity'], 'rows':[
            {key:row[key] for key in ('source_ids','title','description','condition')}
            for row in fallback['rows']]}
        ready = output.validate(answer, data)
        self.assertEqual(ready['price_components'], data['price_components'])
        self.assertEqual(ready['baseline'], data['baseline'])
        self.assertEqual(report, before)

    def test_ambiguous_platform_summary_never_becomes_a_third_coupon(self):
        report = fixture()['taobao']; ledger = report['purchase']['offer_ledger']
        coupon = copy.deepcopy(ledger[0])
        ledger.append({**coupon, 'coupon_id':'other-coupon', 'threshold_minor':600000,
                       'source_text':'¥500；满6000元减500元家电数码消费券'})
        data = output.build(report)
        self.assertEqual(len(data['price_components']), 1)
        self.assertEqual(data['price_components'][0]['text'], '¥500；平台优惠')
        self.assertEqual(len([s for s in data['sources'] if '数码消费券' in s['text']]), 2)
        self.assertFalse(any(s['text'] == '¥500；平台优惠' for s in data['sources']))
        self.assertIsNone(data['additional_savings_minor'])

    def test_same_numbers_with_different_roles_are_not_duplicates(self):
        a = {'source_text':'手机品类专属优惠券，满500减50，领取后可用于指定商品'}
        b = {'source_text':'手机品类专属优惠券，满50减500，领取后可用于指定商品'}
        self.assertFalse(output.same_offer(a, b))
        b = {**a, 'threshold_minor':50000}
        self.assertFalse(output.same_offer({**a, 'threshold_minor':5000}, b))

    def test_negated_and_positive_stacking_rules_stay_separate(self):
        a = {'source_text':'以上优惠可叠加使用，实际优惠以结算页面显示为准'}
        b = {'source_text':'以上优惠不可叠加使用，实际优惠以结算页面显示为准'}
        self.assertEqual(len(output.group_observations([a, b])), 2)

    def test_applied_badge_refines_same_detail_offer_without_cart_promotion(self):
        report = fixture()['taobao']; ledger = report['purchase']['offer_ledger']
        original = next(r for r in ledger if '无使用门槛' in r['source_text'])
        refined = {**original, 'source_text':original['source_text']+'；已享优惠',
                   'application':'applied', 'applied':'APPLIED', 'evidence_ref':'badge-proof',
                   'evidence_refs':['badge-proof']}
        ledger.append(refined)
        data = output.build(report)
        matches = [r for r in data['sources'] if '无使用门槛' in r['text']]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]['section'], 'applied')
        self.assertEqual(matches[0]['applied_in'], 'detail_display')
        self.assertIn('badge-proof', matches[0]['evidence_refs'])
        self.assertIsNone(data['baseline']['savings_minor'])


if __name__ == '__main__':
    unittest.main()
