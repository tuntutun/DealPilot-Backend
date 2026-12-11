"""Replay the saved nested offer carousel, retaining row and live-target guards."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from event_device import targets_for_state
import guided_pages as pages
from guided_offer_scan import OfferScan


def observation():
    state=json.loads((ROOT/'tests/fixtures/taobao-offer-entry-091/entry.json').read_text())['state']
    return {'native_state':state,'targets':targets_for_state(state),'package':state['packageName'],
            'width':state['width'],'height':state['height'],'observation_id':'nested-offer-091','input_allowed':True}


class NestedOfferEntryTests(unittest.TestCase):
    def test_real_nested_carousel_uses_only_its_named_arrow(self):
        current=observation()
        self.assertEqual(pages.page(current),'PRODUCT_DETAIL')
        self.assertIsNone(pages.offer_action(current,False))
        action=pages.offer_action(current,True)
        self.assertEqual(action,{'type':'tap','target_id':'n29','target_text':'查看优惠明细',
                                'native_intent':'OPEN_DISCOUNT_PANEL','x':1197,'y':1669,'visual_entry':True})
        self.assertNotIn(action['target_id'],{'n23','n25','n27','n34','n57','n58'})
        self.assertEqual(pages.offer_action({**current,'targets':list(reversed(current['targets']))},True),action)

    def test_more_container_levels_do_not_change_the_control_or_authorize_an_unrelated_row(self):
        current=observation();nodes={n['id']:n for n in current['targets']}
        # Native layouts may add wrappers without changing the visible row.
        wrapper={**copy.deepcopy(nodes['n22']),'id':'extra-wrapper','parent_id':'n22'}
        current['targets'].append(wrapper)
        for key in ('n23','n25','n27'):nodes[key]['parent_id']='extra-wrapper'
        self.assertEqual(pages.offer_action(current,True)['target_id'],'n29')
        for mutation in ('unrelated_parent','different_row','no_amount','parent_cycle'):
            with self.subTest(mutation=mutation):
                changed=copy.deepcopy(current);rows={n['id']:n for n in changed['targets']}
                if mutation=='unrelated_parent':rows['n22']['parent_id']='unrelated'
                elif mutation=='parent_cycle':
                    rows['n22']['parent_id']='extra-wrapper'
                else:
                    for key in ('n24','n26','n28'):
                        if mutation=='different_row':rows[key]['bounds']=[100,1800,600,1850]
                        else:rows[key]['text']='优惠待核'
                self.assertIsNone(pages.offer_action(changed,True))

    def test_hidden_or_changed_arrow_cannot_reuse_saved_coordinates(self):
        before=observation();action=pages.offer_action(before,True)
        for mutation in ('disabled','hidden','claim','broad','moved'):
            with self.subTest(mutation=mutation):
                after=copy.deepcopy(before);target=next(n for n in after['targets'] if n['id']=='n29')
                if mutation=='disabled':target['enabled']=False
                elif mutation=='hidden':target['visible']=False
                elif mutation=='claim':target['text']='查看优惠并领取'
                elif mutation=='broad':target['bounds'][0]=0
                else:target['bounds'][0]+=2
                rebound=pages.offer_action(after,True)
                self.assertFalse(pages.same_control(before,action,after,rebound))
                if mutation!='moved':self.assertIsNone(rebound)

    def test_an_accepted_click_still_requires_the_offer_panel_to_open(self):
        current=observation();runtime=Mock();frame={'observation_id':current['observation_id']}
        context={'guided':{'query':'小米17','step':'picture_offers'}}
        scan=OfferScan(runtime,'task',context,1);scan.package=current['package']
        scan.product_changed=Mock(return_value=False);scan.read=Mock(return_value=current)
        scan.action=Mock(return_value=True);scan.after=Mock(return_value=current)
        scan.probe=Mock(return_value=(current,frame))
        scan.frame_bound=Mock(return_value=(current,frame))
        scan.find(current,frame)
        scan.action.assert_called_once()
        self.assertEqual(scan.action.call_args.args[1]['target_id'],'n29')
        # One later picture for a drawer still sliding in; never a second tap.
        scan.probe.assert_called_once_with(current,'offer-open-check')
        self.assertEqual(scan.frame_bound.call_args.args[1],'offer-open-recheck')
        self.assertEqual(scan.entry_result,'opened_surface_unconfirmed')
        self.assertFalse(scan.opened_surface)

    def test_actual_change_to_ultra_remains_a_different_product(self):
        title=pages.detail_title(observation(),'小米17')
        self.assertFalse(pages.matches_title(title,'加赠专业影像套装】Xiaomi 17 Ultra 徕卡版手机小米徕卡联合研发小米官方旗舰店'))


if __name__=='__main__':unittest.main()
