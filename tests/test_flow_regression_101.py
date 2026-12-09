import sys
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'), str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_pages as pages
from test_guided_shopping import GuidedFlowTests

class QuantityRegression(unittest.TestCase):
    def test_one_selected_row_with_two_units(self):
        facts = dict(quote_scope='user_selected_cart',selected_count=1,basket_total_minor=1399800,
                     selected_items=[{'quantity':2}])
        self.assertIn('已选 1 款商品，共 2 件',pages.cart_note(facts))
        self.assertIn('13998',pages.cart_note(facts))
    def test_checkout_unit_count_and_missing_rows(self):
        facts=dict(quote_scope='user_selected_cart',selected_count=2,basket_total_minor=10000,
                   selected_items=[{'quantity':2},{'quantity':1}])
        self.assertIn('2 款商品，共 3 件',pages.cart_note(facts))
        facts['selected_items']=[{'quantity':2}]
        self.assertIn('件数待核',pages.cart_note(facts))

class LinkRetryRegression(GuidedFlowTests):
    def test_rejected_link_can_resume_without_search_substitution(self):
        self.bridge.fail_dispatch['open_link']={'ok':False,'sent':False,'error':'product_link_unresolved'}
        self.task('JD','https://3.cn/example')
        self.wait('search','ERROR')
        self.bridge.fail_dispatch.clear()
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('cart_select')
        self.assertEqual(self.bridge.operations.count('open_link'),2)
        self.assertNotIn('TYPE_SEARCH',self.bridge.operations)
        self.assertNotIn('SUBMIT_SEARCH',self.bridge.operations)

    def test_uncertain_link_is_not_replayed_on_resume(self):
        self.bridge.fail_dispatch['open_link']={'ok':False,'sent':True,'error':'delivery_uncertain'}
        self.task('JD','https://3.cn/example')
        self.wait('search','ERROR')
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('search','ERROR')
        self.assertEqual(self.bridge.operations.count('open_link'),1)

class TaobaoScrollRegression(unittest.TestCase):
    def test_visual_fit_still_scrolls_and_saves_post_gesture_frame(self):
        import tempfile
        from test_jd_offer_evidence import TabRuntime
        from guided_offer_scan import OfferScan
        with tempfile.TemporaryDirectory() as folder:
            runtime=TabRuntime(folder)
            runtime._guide_read=lambda *args: {'width':1280,'height':2772,'package':'com.taobao.taobao',
                                               'targets':[],'native_state':{}}
            frame=runtime.frames[runtime.active]
            surface={'ref':frame['observation_id'],'name':'商品优惠明细','bounds':[0,505,1280,2585],
                     'content_bounds':[76,614,1203,2577],'close_bounds':[1179,568,1217,606]}
            def bind(o,f,words):
                return {**o,'offer_surface':{**surface,'ref':f['observation_id']}}
            guide={'platform':'TAOBAO_FAMILY','query':'耳机盒'}
            scan=OfferScan(runtime,'task',{'guided':guide},1)
            with patch('guided_offer_surface.bind',side_effect=bind), \
                 patch('guided_offer_surface.tabs',return_value=None), \
                 patch('guided_offer_surface.expand',return_value=None), \
                 patch('guided_offer_surface.content_ended',return_value=True), \
                 patch('guided_pages.page',return_value='OFFER_PANEL'), \
                 patch('guided_pages.at_bottom',return_value=False):
                scan.run(bind(runtime._guide_read(),frame,[]),frame)
            self.assertGreaterEqual(sum(a.get('native_intent')=='SCROLL_OFFER_CONTENT' for a in runtime.actions),2, str((guide,runtime.actions)))
            self.assertGreaterEqual(runtime._queue_reading.call_count,2)
            ends=[c.kwargs.get('data',{}).get('basis') for c in runtime.store.event.call_args_list
                  if len(c.args)>1 and c.args[1]=='GUIDED_OFFER_END']
            self.assertNotIn('viewer_content_fits',ends)
            self.assertIn('viewer_unchanged_after_bounded_scrolls',ends)

def load_tests(loader, tests, pattern):
    suite=loader.loadTestsFromTestCase(QuantityRegression)
    suite.addTests(loader.loadTestsFromTestCase(TaobaoScrollRegression))
    suite.addTest(LinkRetryRegression('test_rejected_link_can_resume_without_search_substitution'))
    suite.addTest(LinkRetryRegression('test_uncertain_link_is_not_replayed_on_resume'))
    return suite
