"""Replay the actual JD education detail tree; dispatch replies are simulated."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
import adb
import guided_pages as pages
from event_device import targets_for_state
from guided_shopping import GuidedShopping
from guided_offer_scan import OfferScan
from mobile_host import _device_type

STATE=json.loads((ROOT/'tests/fixtures/jd-auth-detail-070/state.json').read_text())


def observation(state=None):
    state=copy.deepcopy(state or STATE)
    return {'native_state':state,'targets':targets_for_state(state),'package':state['packageName'],
            'width':state['width'],'height':state['height'],'observation_id':'education-detail',
            'input_allowed':True}


class JdAuthDetailTests(unittest.TestCase):
    def test_actual_education_detail_is_readonly_and_arrow_is_not_authentication(self):
        observed=observation()
        self.assertNotIn('加入购物车',pages.texts(observed))
        self.assertIn('立即认证',pages.texts(observed))
        self.assertTrue(pages.jd_readonly_detail(observed))
        self.assertEqual(pages.page(observed),'PRODUCT_DETAIL')
        self.assertIn('教育优惠版',pages.detail_title(observed,'MacBook Pro'))
        action=pages.offer_action(observed,True)
        self.assertEqual(action['target_id'],'n36')
        self.assertEqual(action['native_intent'],'OPEN_DISCOUNT_PANEL')
        self.assertNotIn('visual_entry',action)
        auth=next(n for n in observed['targets'] if pages.label(n)=='立即认证')
        self.assertNotEqual(action['target_id'],auth['id'])

    def test_auth_button_alone_and_incomplete_shell_are_not_product_proof(self):
        for removed in ('shell','gallery','counter','title','price','heading','footer','auth'):
            with self.subTest(removed=removed):
                observed=observation()
                def keep(n):
                    text=pages.label(n);resource=str(n.get('resource_id') or '')
                    return not {
                        'shell':n.get('class') in {'androidx.drawerlayout.widget.DrawerLayout','androidx.viewpager.widget.ViewPager'},
                        'gallery':text.startswith('商品图片'), 'counter':text.startswith('图集'),
                        'title':resource.endswith(':id/c7'),'price':'¥' in text,
                        'heading':text.rstrip(':：') in {'已享受','可再享','开通享'},
                        'footer':text=='客服','auth':text=='立即认证'}[removed]
                observed['targets']=[n for n in observed['targets'] if keep(n)]
                self.assertFalse(pages.jd_readonly_detail(observed))
                self.assertNotEqual(pages.page(observed),'PRODUCT_DETAIL')

    def test_other_app_login_verification_checkout_or_wrong_geometry_stays_rejected(self):
        for mutation in ('app','protected','verify','checkout','login','moved_title','moved_footer','fake_resource'):
            with self.subTest(mutation=mutation):
                observed=observation()
                if mutation=='app':observed['package']='com.example.other'
                elif mutation=='protected':observed['native_state']['protectedShop']=True
                elif mutation in {'verify','checkout','login'}:
                    texts={'verify':['安全验证'],'checkout':['确认订单'],'login':['登录','请输入验证码']}
                    observed['targets'] += [{'id':'extra'+str(i),'text':text,'bounds':[20,300+i*50,600,340+i*50]}
                                            for i,text in enumerate(texts[mutation])]
                else:
                    for node in observed['targets']:
                        if mutation=='moved_title' and str(node.get('resource_id') or '').endswith(':id/c7'):
                            node['bounds']=[52,100,1228,350]
                        if mutation=='moved_footer' and pages.label(node)=='立即认证':node['bounds']=[742,300,956,430]
                        if mutation=='fake_resource':node['resource_id']='fake:id/'+node['id']
                self.assertFalse(pages.jd_readonly_detail(observed))
                self.assertNotEqual(pages.page(observed),'PRODUCT_DETAIL')

    def test_promotion_copy_and_obfuscated_title_id_do_not_define_product_identity(self):
        observed=observation()
        for node in observed['targets']:
            if str(node.get('resource_id') or '').endswith(':id/c7'):
                node['resource_id']='com.jd.lib.productdetail.feature:id/new_title_id'
            if pages.label(node).startswith('单品立减'):node['text']='限时优惠倒计时 01:35:09'
        self.assertTrue(pages.jd_readonly_detail(observed))
        self.assertEqual(pages.page(observed),'PRODUCT_DETAIL')

    def test_actual_scrolled_xml_geometry_keeps_relative_detail_order(self):
        # Actual second device observation, not synthesized scrolling; XML lacks
        # the accessibility window inventory and is not a capture-guard receipt.
        state=json.loads((ROOT/'tests/fixtures/jd-auth-detail-070/secondary-from-uiautomator.json').read_text())
        observed=observation(state)
        self.assertTrue(any(n['bounds']==[0,0,1280,563] and pages.label(n)=='商品图片1'
                            for n in observed['targets']))
        self.assertTrue(any(n['bounds'][1]==597 and pages.label(n).startswith('¥20299')
                            for n in observed['targets']))
        self.assertTrue(any(n['bounds'][1]==1102 and 'MacBook Pro' in pages.label(n)
                            for n in observed['targets']))
        self.assertTrue(pages.jd_readonly_detail(observed))
        self.assertEqual(pages.page(observed),'PRODUCT_DETAIL')
        # UIAutomator includes non-important wrappers which the service omits.
        # Its converted hierarchy proves classification, not native dispatch.

    def test_offer_rows_cannot_be_borrowed_from_below_title_or_above_price(self):
        for top in (100,2200):
            observed=observation()
            for node in observed['targets']:
                if pages.label(node).rstrip(':：') in {'已享受','可再享','开通享'}:
                    l,t,r,b=node['bounds'];node['bounds']=[l,top,r,top+b-t]
            self.assertFalse(pages.jd_readonly_detail(observed))

    def test_authentication_overlay_above_the_real_product_shell_remains_protected(self):
        for text in ('京东验证\n快速验证','快速验证','请先登录','登录\n验证码','请输入验证码'):
            with self.subTest(text=text):
                observed=observation()
                observed['targets'].append({'id':'blocking','text':text,'bounds':[80,500,1200,1800]})
                self.assertFalse(pages.jd_readonly_detail(observed))
                self.assertEqual(pages.page(observed),'PROTECTED')

    def test_detail_and_read_offers_both_capture_then_probe_existing_entry(self):
        for step in ('detail','read_offers'):
            with self.subTest(step=step):
                observed=observation();runtime=Mock()
                context={'guided':{'step':step,'query':'MacBook Pro','platform':'JD'}}
                runtime._handoff_frame.return_value=(observed,copy.deepcopy(observed))
                runtime._offer_wait.side_effect=AssertionError('reliable detail must reach capture')
                with patch('guided_shopping.OfferScan') as scan_type:
                    scan=scan_type.return_value;scan.run.return_value='saved';scan.restore.return_value=True
                    scan.needs_manual_recovery=False  # This fixture represents a saved, opened offer viewer.
                    GuidedShopping._guide_detail(runtime,'task',context,1,observed)
                self.assertEqual(runtime._handoff_frame.call_args.args[-1],'detail')
                scan.run.assert_called_once()
                runtime._queue_reading.assert_called_once()

    def test_real_host_dispatch_binding_uses_only_offer_arrow_with_mocked_receipt(self):
        observed=observation();runtime=Mock();sent=[]
        runtime._frame_words.return_value=[];runtime._guide_read.return_value=copy.deepcopy(observed)
        runtime._guide_after.return_value={**observed,'offer_surface':{'name':'simulated drawer'}}
        runtime._guide_action=GuidedShopping._guide_action.__get__(runtime)
        validator=_device_type(adb,targets_for_state).__new__(_device_type(adb,targets_for_state))
        def execute(task,serial,proposal,current):
            kind,args=validator._guided_tap(task,proposal,current,None)
            sent.append((kind,args))
            return {'ok':True,'sent':True}
        runtime.device.execute.side_effect=execute
        context={'guided':{'step':'read_offers','query':'MacBook Pro','platform':'JD','dispatches':[]},
                 'runtime':{'side':'TARGET','serial':'simulated-phone'}}
        scan=OfferScan(runtime,'task',context,1);scan.package=observed['package']
        scan.find(observed,copy.deepcopy(observed))
        self.assertEqual(len(sent),1)
        self.assertEqual(sent[0][1]['target_id'],'n36')
        self.assertEqual(sent[0][1]['native_intent'],'OPEN_DISCOUNT_PANEL')


if __name__=='__main__':unittest.main()
