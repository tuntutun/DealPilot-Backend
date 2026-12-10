"""Multiple read-only offer links should open one viewer, then verify it opened."""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'),
               str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_pages as pages
from guided_offer_scan import OfferScan, surface_name


def control(ref, top, text='查看优惠', clickable=False, left=1170, parent=None, **fields):
    return {'id':ref, 'text':text, 'bounds':[left,top,left+55,top+55],
            'center':[left+27,top+27], 'parent_id':parent, 'enabled':True,
            'clickable':clickable, **fields}


def observation(nodes, package='com.taobao.taobao'):
    return {'package':package, 'width':1280, 'height':2772, 'targets':nodes,
            'observation_id':'current', 'native_state':{}}


class OfferEntryTests(unittest.TestCase):
    def test_three_nonclickable_viewers_use_screen_order_without_row_headings_or_amounts(self):
        nodes=[control('bottom',1900,parent='row-c'), control('top',1642,parent='row-a'),
               control('middle',1739,parent='row-b')]
        for package in ('com.taobao.taobao','com.tmall.wireless','com.jingdong.app.mall'):
            for ordered in (nodes,list(reversed(nodes))):
                observed=observation(ordered,package)
                action=pages.offer_action(observed,True)
                self.assertEqual(action['target_id'],'top')
                self.assertEqual(action['native_intent'],'OPEN_DISCOUNT_PANEL')
                self.assertTrue(action['visual_entry'])
                self.assertIsNone(pages.offer_action(observed,False))

    def test_multiple_clickable_viewers_do_not_need_a_screenshot_or_model(self):
        observed=observation([control('later',1739,clickable=True),
                              control('first',1642,text='优惠详情',clickable=True)])
        action=pages.offer_action(observed,False)
        self.assertEqual(action['target_id'],'first')
        self.assertNotIn('visual_entry',action)

    def test_same_row_order_uses_geometry_and_duplicate_wrapper_prefers_child(self):
        parent=control('parent',1642,clickable=True,left=1100)
        child=control('child',1642,clickable=True,left=1100,parent='parent')
        right=control('right',1642,clickable=True)
        for nodes in ([right,parent,child],[child,right,parent]):
            self.assertEqual(pages.offer_action(observation(nodes),False)['target_id'],'child')

    def test_shared_blank_container_does_not_replace_its_separate_named_arrows(self):
        container=control('container',1600,text='',clickable=True,left=0)
        container.update(bounds=[0,1600,1280,1840],center=[640,1720])
        observed=observation([container,control('first',1642,parent='container'),
                              control('second',1739,parent='container')])
        action=pages.offer_action(observed,True)
        self.assertEqual(action['target_id'],'first')
        self.assertTrue(action['visual_entry'])

    def test_unresolved_preferred_row_continues_to_named_viewer_fallback(self):
        observed=observation([control('first',1642),control('second',1739)])
        row=control('row',1500,text='可再享',clickable=True,preferred_point=[1197,1669])
        with patch('guided_pages.nav.offer_entry_target',return_value=row):
            self.assertEqual(pages.offer_action(observed,True)['target_id'],'first')

    def test_fallback_skips_hidden_disabled_and_offscreen_controls(self):
        invalid=[control('hidden',900,visible=False), control('disabled',1100,enabled=False),
                 control('native-disabled',1200,native_target={'enabled':False}),
                 control('offscreen',2800)]
        nodes=invalid+[control('first',1642),control('second',1739),control('third',1900)]
        self.assertEqual(pages.offer_action(observation(nodes),True)['target_id'],'first')

    def test_mixed_claim_purchase_labels_are_never_fallback_entries(self):
        unsafe=[control('claim',1500,text='查看优惠并领取'),
                control('buy',1550,text='领取补贴购买',clickable=True),
                control('checkout',1600,text='立即购买',clickable=True)]
        self.assertIsNone(pages.offer_action(observation(unsafe),True))
        observed=observation(unsafe+[control('first',1642),control('second',1739)])
        self.assertEqual(pages.offer_action(observed,True)['target_id'],'first')

    def test_changed_candidate_is_not_reused_after_fresh_read(self):
        before=observation([control('first',1642),control('second',1739)])
        after=copy.deepcopy(before)
        after['targets'][0]=control('first',1900)
        self.assertFalse(pages.same_control(before,pages.offer_action(before,True),
                                           after,pages.offer_action(after,True)))

    def test_accepted_tap_that_does_not_open_a_panel_is_verified_and_not_replayed(self):
        observed=observation([control('first',1642),control('second',1739),control('third',1900)])
        frame={'observation_id':'current'}
        runtime=Mock()
        context={'guided':{'query':'','step':'picture_offers'}}
        scan=OfferScan(runtime,'task',context,1)
        scan.package=observed['package']
        scan.product_changed=Mock(return_value=False)
        scan.read=Mock(return_value=observed)
        scan.action=Mock(return_value=True)
        scan.after=Mock(return_value=observed)
        scan.probe=Mock(return_value=(observed,frame))
        scan.frame_bound=Mock(return_value=(observed,frame))
        with patch('guided_offer_scan.pages.page',return_value='PRODUCT_DETAIL'):
            result,_=scan.find(observed,frame)
            self.assertIsNone(surface_name(result))
        scan.action.assert_called_once()
        self.assertEqual(scan.action.call_args.args[1]['target_id'],'first')
        # One later picture for a drawer still sliding in; never a second tap.
        scan.probe.assert_called_once_with(observed,'offer-open-check')
        self.assertEqual(scan.frame_bound.call_args.args[1],'offer-open-recheck')
        self.assertEqual(scan.entry_result,'opened_surface_unconfirmed')
        self.assertFalse(scan.opened_surface)


if __name__=='__main__':unittest.main()
