"""Replay the actual claim-only Taobao detail; no screenshot is fabricated."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from event_device import targets_for_state
import guided_pages as pages


def observation(key='state'):
    state=json.loads((ROOT/'tests/fixtures/taobao-claim-detail-067.json').read_text())[key]
    return {'native_state':state,'targets':targets_for_state(state),'package':state['packageName'],
            'width':state['width'],'height':state['height'],'observation_id':'native-067','input_allowed':True}


class TaobaoDetailTests(unittest.TestCase):
    def test_actual_claim_only_detail_is_readable_and_uses_its_applied_offer_arrow(self):
        observed=observation()
        self.assertNotIn('加入购物车',pages.texts(observed))
        self.assertTrue(pages.taobao_readonly_detail(observed))
        self.assertEqual(pages.page(observed),'PRODUCT_DETAIL')
        self.assertIsNone(pages.offer_action(observed,False))
        action=pages.offer_action(observed,True)
        self.assertEqual((action['target_id'],action['x'],action['y']),('n17',1197,1623))
        self.assertEqual(action['native_intent'],'OPEN_DISCOUNT_PANEL')
        self.assertTrue(action['visual_entry'])
        self.assertNotIn(action['target_id'],{'n24','n39'})  # Claim and purchase remain untouched.
        reversed_nodes={**observed,'targets':list(reversed(observed['targets']))}
        self.assertEqual(pages.offer_action(reversed_nodes,True),action)

    def test_purchase_button_without_independent_detail_evidence_stays_unknown(self):
        for missing in ('shell','gallery','price','navigation','offer'):
            observed=observation()
            if missing=='shell':
                observed['targets']=[n for n in observed['targets'] if n['id']!='n0']
            elif missing=='gallery':
                observed['targets']=[n for n in observed['targets'] if n['id']!='n2']
            elif missing=='price':
                observed['targets']=[n for n in observed['targets'] if n['id']!='n11']
            elif missing=='navigation':
                observed['targets']=[n for n in observed['targets'] if n['id'] not in {'n36','n37','n38'}]
            else:
                observed['targets']=[n for n in observed['targets'] if n['id'] not in {'n17','n22'}]
            self.assertFalse(pages.taobao_readonly_detail(observed),missing)
            self.assertNotEqual(pages.page(observed),'PRODUCT_DETAIL',missing)
        observed=observation();observed['targets']=[n for n in observed['targets'] if n['id']=='n39']
        self.assertFalse(pages.taobao_readonly_detail(observed))
        self.assertIsNone(pages.offer_action(observed,True))

    def test_protected_or_other_app_cannot_use_detail_fallback(self):
        observed=observation();observed['package']='com.jingdong.app.mall'
        self.assertFalse(pages.taobao_readonly_detail(observed))
        observed=observation();observed['targets'][25]['text']='确认订单'
        self.assertEqual(pages.page(observed),'PROTECTED')
        self.assertFalse(pages.taobao_readonly_detail(observed))

    def test_multiple_named_viewers_fall_back_to_one_without_strict_row_semantics(self):
        for mutation in ('same_heading','wrong_row','missing_amount','large_target'):
            observed=observation();nodes={n['id']:n for n in observed['targets']}
            if mutation=='same_heading':nodes['n18']['text']='已享受:'
            elif mutation=='wrong_row':nodes['n17']['bounds']=[1170,1800,1225,1855]
            elif mutation=='missing_amount':nodes['n16']['text']='补贴待核'
            else:nodes['n17']['bounds'][0]=0
            action=pages.offer_action(observed,True)
            self.assertEqual(action['target_id'],'n22' if mutation in {'wrong_row','large_target'} else 'n17',mutation)
            self.assertTrue(action['visual_entry'],mutation)
            self.assertIsNone(pages.offer_action(observed,False),mutation)
        observed=observation();observed['targets'][17]['text']='查看优惠并领取'
        self.assertEqual(pages.offer_action(observed,True)['target_id'],'n22')

    def test_changed_live_target_cannot_reuse_saved_arrow_coordinates(self):
        before=observation();action=pages.offer_action(before,True)
        after=copy.deepcopy(before)
        node=next(n for n in after['targets'] if n['id']=='n17')
        node['bounds'][0]+=2
        rebound=pages.offer_action(after,True)
        self.assertFalse(pages.same_control(before,action,after,rebound))

    def test_actual_unlabelled_discount_strip_does_not_require_fixed_offer_wording(self):
        observed=observation('double_offer_state')
        action=pages.offer_action(observed,True)
        self.assertEqual((action['target_id'],action['x'],action['y']),('n20',1198,1601))
        for missing in ('price','terms','following_heading'):
            changed=copy.deepcopy(observed);nodes={n['id']:n for n in changed['targets']}
            if missing=='price':nodes['n14']['text']='商品价格待核'
            elif missing=='terms':nodes['n18']['text']='会员权益待核'
            else:nodes['n24']['text']='其他活动'
            self.assertEqual(pages.offer_action(changed,True)['target_id'],'n20',missing)


if __name__=='__main__':unittest.main()
