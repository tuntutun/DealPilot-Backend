"""Actual JD native/image heading refinement; remaining tab switches are simulated."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_jd_offer_evidence import TabRuntime
from event_device import targets_for_state
from guided_offer_scan import OfferScan, surface_name
import guided_offer_surface as viewer
from dealpilot_algorithm.offer_capture import offer_capture

FIXTURE=Path(__file__).parent/'fixtures/jd-native-viewer-064'
DATA=json.loads((FIXTURE/'panel.json').read_text())


class NativePanelRuntime(TabRuntime):
    def __init__(self, folder, allow_switch=True):
        super().__init__(folder, allow_switch=allow_switch)
        self.synthetic_records=copy.deepcopy(self.records)
        self.native=copy.deepcopy(DATA['state'])
        for name,frame in self.frames.items():frame['phase']=name
        # Only the initial 可再享 frame is the actual device image. The other
        # two images exercise selection evidence after explicit simulated taps.
        self.frames['可再享优惠']={**self.frames['可再享优惠'],
            'screenshot_path':str(FIXTURE/'available.png'), 'screenshot_url':'/artifacts/available.png'}

    def _guide_read(self,*args):
        state=copy.deepcopy(self.native)
        return {'observation_id':'native-read', 'width':1280,'height':2772,
                'package':state['packageName'],'native_state':state,'targets':targets_for_state(state)}

    def _handoff_frame(self,*args,**kwargs):
        observation,frame=super()._handoff_frame(*args,**kwargs)
        observation['observation_id']=frame['observation_id']
        return observation,frame

    def _frame_words(self,frame):
        return DATA['records'] if frame['phase']=='可再享优惠' else self.synthetic_records


class NativeViewerTests(unittest.TestCase):
    def scan(self,runtime):
        context={'guided':{'query':'示例商品','platform':'JD'}}
        return OfferScan(runtime,'task',context,1),context['guided']

    def test_actual_native_heading_refines_to_image_tab_viewer_without_exiting(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=NativePanelRuntime(folder);scan,guide=self.scan(runtime)
            native=runtime._guide_read()
            self.assertEqual(surface_name(native),'优惠')
            frame=runtime.frames['可再享优惠']
            bound=viewer.bind({**native,'observation_id':frame['observation_id']},frame,DATA['records'])
            self.assertEqual(surface_name(bound),'京东优惠明细')
            self.assertEqual(viewer.tabs(bound,frame,DATA['records'])['selected'],'可再享优惠')
            scan.run(native,None)
            capture=offer_capture(guide)
            self.assertEqual(capture['status'],'complete')
            self.assertTrue(all(row['completed'] and row['status']=='saved' for row in capture['tabs']))
            per_tab=[set(row['evidence_refs']) for row in capture['tabs']]
            self.assertTrue(all(per_tab[i].isdisjoint(per_tab[j]) for i in range(3) for j in range(i+1,3)))
            queued={call.args[4]['observation_id'] for call in runtime._queue_reading.call_args_list}
            self.assertTrue(all(ref in queued for refs in per_tab for ref in refs))
            self.assertNotIn('优惠页面已切换',guide['offer_coverage_note'])
            self.assertEqual([a['target_text'] for a in runtime.actions if a.get('visual_offer_tab')],['已享受优惠','开通立享'])

    def test_real_bottom_financial_card_and_disclaimer_remain_inside_drawer(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=NativePanelRuntime(folder)
            frame=runtime.frames['可再享优惠']
            observed=viewer.bind(runtime._guide_read(),frame,DATA['records'])
            surface=observed['offer_surface']
            for text in ('支付立减¥140','以上仅为初步预估,不代表最约价格,点击查看规则O'):
                row=next(row for row in DATA['records'] if row['text']==text)
                self.assertTrue(viewer.inside(row['bounds'],surface['content_bounds']),text)
            self.assertLessEqual(surface['bounds'][3],2720)  # Actual system bar begins here.
            self.assertFalse(viewer.content_ended(observed,DATA['records']))
            self.assertIsNone(viewer.expand(observed,DATA['records'],[]))

    def test_sent_taps_without_new_selected_images_cannot_make_three_tab_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=NativePanelRuntime(folder,allow_switch=False);scan,guide=self.scan(runtime)
            with patch('guided_pages.at_bottom',return_value=True):scan.run(runtime._guide_read(),None)
            capture=offer_capture(guide)
            self.assertEqual(capture['status'],'partial')
            self.assertEqual([row['name'] for row in capture['tabs'] if row['status']=='saved'],['可再享优惠'])
            self.assertEqual(guide['offer_coverage'],'partial')
            self.assertTrue(all(row.get('tab')=='可再享优惠' for row in guide['offer_evidence']))

    def test_refinement_requires_same_native_window_exact_heading_and_current_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=NativePanelRuntime(folder);scan,_=self.scan(runtime)
            before=runtime._guide_read();after,frame=runtime._handoff_frame()
            after=viewer.bind(after,frame,DATA['records'])
            self.assertTrue(scan.initial_viewer_binding(before,after,frame))
            for change in ('window','epoch','heading','bounds','frame','package'):
                changed=copy.deepcopy(after)
                if change=='window':changed['native_state']['windowId']+=1
                elif change=='epoch':changed['native_state']['observerEpoch']='other'
                elif change=='heading':changed['targets'][0]['text']='金额明细'
                elif change=='bounds':changed['targets'][0]['bounds'][1]+=20
                elif change=='frame':changed['observation_id']='another-frame'
                else:changed['package']='com.taobao.taobao'
                self.assertFalse(scan.initial_viewer_binding(before,changed,frame),change)

    def test_a_later_real_viewer_change_remains_partial_and_does_not_visit_other_tabs(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=NativePanelRuntime(folder);scan,guide=self.scan(runtime)
            original=scan.probe;calls=0
            def changed_after_scroll(observation,scope):
                nonlocal calls
                calls+=1
                observed,frame=original(observation,scope)
                if calls>1:
                    # Simulate a different actual viewer after the first scroll,
                    # rather than another name for the initial captured viewer.
                    observed['offer_surface']['name']='金额明细'
                return observed,frame
            with patch.object(scan,'probe',side_effect=changed_after_scroll),patch('guided_pages.at_bottom',return_value=True):
                scan.run(runtime._guide_read(),None)
            self.assertTrue(any('页面未能截图核实' in issue for issue in scan.issues))
            self.assertFalse(scan.completed_routes)
            self.assertFalse([a for a in runtime.actions if a.get('visual_offer_tab')])
            self.assertEqual(guide['offer_coverage'],'partial')


if __name__=='__main__':unittest.main()
