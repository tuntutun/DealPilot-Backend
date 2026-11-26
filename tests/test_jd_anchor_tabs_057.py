"""Actual 3a2 first scroll: merged OCR headers and automatic anchor-tab change."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw
import test_jd_offer_evidence
import guided_offer_surface as viewer
from guided_offer_scan import OfferScan

FIXTURE=json.loads((Path(__file__).parent/'fixtures/jd-anchor-tabs-057.json').read_text())


class AnchorRuntime:
    def __init__(self, folder):
        self.phase='before';self.sequence=0;self.actions=[]
        self.store=Mock();self._queue_reading=Mock();self._pause=Mock()
        self.data=copy.deepcopy(FIXTURE['frames'])
        # The historical run never reached the applied section. This separate
        # simulated response verifies that the repaired tour really requests
        # and queues that missing section after replaying both actual frames.
        self.data['applied']={'ref':'simulated-applied','records':[
            {'text':'X','bounds':[1174,510,1223,559]},
            {'text':'已亨受优惠 可再亨优惠','bounds':[57,624,547,663]},
            {'text':'开通立享','bounds':[630,624,794,663]},
            {'text':'已享受优惠','bounds':[55,774,290,822]},
            {'text':'已抵扣200元','bounds':[100,900,500,940]}],
            'red_runs':[[138,685,176,692]]}
        self.frames={}
        for name, data in self.data.items():
            path=str(Path(folder)/(name+'.png'))
            image=Image.new('RGB',(1280,2772),(90,90,90));draw=ImageDraw.Draw(image)
            draw.rectangle((0,453,1279,2771),fill='white')
            for run in data['red_runs']:draw.rectangle(run,fill=(255,20,55))
            image.save(path)
            self.frames[name]={'phase':name,'observation_id':data['ref'],'width':1280,'height':2772,
                               'screenshot_path':path,'screenshot_url':'/artifacts/'+name+'.png'}

    def _guide_read(self,*args):
        return {'width':1280,'height':2772,'package':'com.jingdong.app.mall','targets':[],'native_state':{}}

    def _frame_words(self,frame):return self.data[frame['phase']]['records']

    def _handoff_frame(self,*args,**kwargs):
        self.sequence+=1
        frame={**self.frames[self.phase],'observation_id':self.data[self.phase]['ref']+':'+str(self.sequence)}
        if kwargs.get('readonly_offer'):
            frame.update(self._guide_read(),observation_id=frame['observation_id'],surface='offer_readonly',
                         readonly_offer_handoff=args[1]['guided'].get('command_id'))
            return frame,frame
        return self._guide_read(),frame

    def _guide_action(self,*args,**kwargs):
        action=args[4];self.actions.append(action)
        if action['type']=='swipe' and self.phase=='before':self.phase='after'
        elif action.get('visual_offer_tab'):
            self.phase={'已享受优惠':'applied','可再享优惠':'before','开通立享':'after'}[action['target_text']]
        return True


class JdAnchorReplayTests(unittest.TestCase):
    def test_actual_merged_header_keeps_same_drawer_and_all_three_click_regions(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=AnchorRuntime(folder);surfaces=[]
            for phase,expected in [('before','可再享优惠'),('after','开通立享')]:
                frame=runtime.frames[phase];obs=viewer.bind(runtime._guide_read(),frame,runtime._frame_words(frame))
                self.assertTrue(obs.get('offer_surface'))
                surfaces.append(obs['offer_surface']['name'])
                group=viewer.tabs(obs,frame,runtime._frame_words(frame))
                self.assertEqual(group['selected'],expected)
                self.assertEqual(set(group['controls']),set(viewer.OFFER_TABS))
                action=viewer.tab_action(obs,group,'已享受优惠')
                self.assertTrue(57<=action['x']<=258 and 624<=action['y']<=663)
                self.assertLess(action['y'],700)
            self.assertEqual(surfaces[0],surfaces[1])

    def test_real_first_scroll_continues_to_applied_tab_and_queues_its_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=AnchorRuntime(folder);context={'guided':{'query':'商品','platform':'JD','command_id':'a'*32}}
            runtime._check=Mock();runtime._save=Mock();runtime._guide_current=Mock(return_value=True)
            runtime.engine=Mock()
            from test_offer_semantic_071 import answer
            # Only the final synthetic image is audited here. The two historical
            # images are not silently upgraded to fully read offer pages.
            runtime.engine.call.side_effect=lambda role,task,request,**kwargs:answer(request['frame_ref'])
            scan=OfferScan(runtime,'task',context,1)
            with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                scan.run(runtime._guide_read(),runtime.frames['before'])
            guide=context['guided'];coverage=next(iter(guide['offer_tab_coverage'].values()))
            applied=[row for row in guide['offer_evidence'] if row.get('tab')=='已享受优惠']
            self.assertTrue(applied)
            self.assertTrue(all(row['route'].endswith(' / 已享受优惠') and row['ref'].startswith('simulated-applied') for row in applied))
            queued=[call.args[4]['observation_id'] for call in runtime._queue_reading.call_args_list]
            self.assertTrue(all(row['ref'] in queued for row in applied))
            self.assertIn('已享受优惠',coverage['visited'])
            self.assertEqual(set(coverage['completed']),set(viewer.OFFER_TABS))
            transition=guide['offer_tab_transitions'][0]
            self.assertEqual((transition['from_tab'],transition['to_tab']),('可再享优惠','开通立享'))
            self.assertEqual(transition['before_ref'],FIXTURE['frames']['before']['ref'])
            self.assertTrue(transition['after_ref'].startswith(FIXTURE['frames']['after']['ref']))
            self.assertEqual(guide['offer_coverage'],'partial')
            self.assertIn('其他已存页面完整性未逐页核实',guide['offer_coverage_note'])
            # Every tab ended at a visible bottom: no end-audit picture or model call.
            self.assertEqual(runtime.engine.call.call_count,0)

    def test_merged_membership_promotions_are_not_header_controls(self):
        rows=[{'text':'开通立享最高再省44元','bounds':[50,620,700,665]},
              {'text':'一键开通','bounds':[1060,2640,1200,2690]}]
        self.assertEqual(viewer.tab_records(rows),[])


if __name__=='__main__':unittest.main()
