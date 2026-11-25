"""JD cannot finish a drawer/tab merely from a first-screen bottom signal."""
import tempfile
import unittest
from unittest.mock import patch

from test_jd_offer_evidence import TabRuntime
from guided_offer_scan import OfferScan
import guided_offer_surface as viewer


class FirstScrollRuntime(TabRuntime):
    def __init__(self, folder, failure=None):
        super().__init__(folder)
        self.failure=failure
        self.did_scroll=False

    def _guide_action(self,*args,**kwargs):
        action=args[4]
        if action['type']=='swipe':
            self.actions.append(action)
            self.did_scroll=True
            if self.failure=='blocked':return False
            if self.failure=='tab_changed':self.active='开通立享'
            return True
        return super()._guide_action(*args,**kwargs)

    def _handoff_frame(self,*args,**kwargs):
        if self.did_scroll and self.failure=='no_frame':return self._guide_read(),None
        return super()._handoff_frame(*args,**kwargs)


class JdFirstScrollTests(unittest.TestCase):
    def scan_tab(self,runtime):
        context={'guided':{'query':'商品'}}
        scan=OfferScan(runtime,'task',context,1)
        observation=runtime._guide_read();scan.package=observation['package']
        frame=runtime.frames[runtime.active]
        observation=viewer.bind(observation,frame,runtime.records)
        route='商品优惠明细 / 可再享优惠'
        with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True),patch('guided_offer_surface.content_ended',return_value=True):
            result=scan.browse(observation,route,frame,parent='商品优惠明细',tab_pass=True)
        return scan,context['guided'],route,result

    def test_even_initial_bottom_and_fit_signal_requires_upward_probe_and_new_saved_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=FirstScrollRuntime(folder)
            scan,guide,route,_=self.scan_tab(runtime)
            self.assertEqual(len(runtime.actions),1)
            action=runtime.actions[0]
            self.assertGreater(action['y1'],action['y2'])
            self.assertGreater(action['y2'],700)
            frames=[row for row in guide['offer_evidence'] if row['route']==route]
            self.assertEqual(len(frames),2)
            self.assertEqual(len({row['ref'] for row in frames}),2)
            self.assertTrue(all(row['tab']=='可再享优惠' and row['tab_selection_verified'] for row in frames))
            self.assertIn(route,scan.completed_routes)

    def test_blocked_scroll_missing_after_frame_or_changed_tab_stays_incomplete(self):
        for failure in ['blocked','no_frame','tab_changed']:
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as folder:
                scan,guide,route,_=self.scan_tab(FirstScrollRuntime(folder,failure))
                self.assertNotIn(route,scan.completed_routes)
                self.assertTrue(scan.issues)
                if failure=='tab_changed':
                    after=guide['offer_evidence'][-1]
                    self.assertEqual(after['tab'],'开通立享')
                    self.assertTrue(after['route'].endswith(' / 开通立享'))

    def test_moving_product_background_cannot_complete_tab(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('guided_offer_surface.background_moved',return_value=True):
                scan,guide,route,_=self.scan_tab(FirstScrollRuntime(folder))
            self.assertNotIn(route,scan.completed_routes)
            self.assertTrue(any('背景' in issue for issue in scan.issues))

    def test_opaque_or_background_scroll_container_is_not_a_native_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=FirstScrollRuntime(folder);scan=OfferScan(runtime,'task',{'guided':{}},1)
            observation=runtime._guide_read();frame=runtime.frames[runtime.active]
            background={'bounds':[0,0,1280,2700],'native_target':{'scrollForward':True}}
            with patch('guided_pages.panel_heading',return_value={'bounds':[100,500,900,560]}),patch('guided_pages.scroll_area',return_value=background):
                self.assertIsNone(scan.scroll_move(observation,frame))
            with patch('guided_pages.panel_heading',return_value=None):
                self.assertIsNone(scan.scroll_move(observation,frame))


if __name__=='__main__':unittest.main()
