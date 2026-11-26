"""Minimized OCR/model replay from the 2026-11-25 JD offer incident."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_offer_surface as viewer
from guided_offer_scan import OfferScan
from guided_offer_proof import read_offers
from guided_offer_regions import fragment_matches


def fixture():
    return json.loads((ROOT/'tests/fixtures/jd-offer-terms-20261125.json').read_text())


class JdOfferProofTests(unittest.TestCase):
    def test_wrapped_financing_terms_survive_without_becoming_cash_saving(self):
        data=fixture(); original=copy.deepcopy(data)
        facts,_=read_offers({'offers':[{'text':'5折'}]},data['ocr'],data['offers'][:1],data['ref'],data['dimensions'])
        verified=[row for row in facts['offers'] if row['verification']=='image_verified']
        self.assertEqual(len(verified),1)
        row=verified[0]
        self.assertEqual(row['kind'],'PAYMENT')
        self.assertEqual(row['benefit_basis'],'financing_fee')
        self.assertEqual(row['condition'],'白条24期息费5折，最高省息费1423.92元')
        self.assertIsNone(row['amount_minor'])
        self.assertEqual(row['application'],'conditional')
        self.assertFalse(row['checks'])
        self.assertEqual(data,original)

    def test_exact_card_numbers_and_split_claim_label_recover_but_missing_five_does_not(self):
        data=fixture()
        facts,_=read_offers({},data['ocr'],data['offers'][1:4],data['ref'],data['dimensions'])
        verified=[row for row in facts['offers'] if row['verification']=='image_verified']
        self.assertEqual([r['amount_minor'] for r in verified],[2000,1000])
        self.assertEqual([r['threshold_minor'] for r in verified],[400000,200000])
        unresolved=[row for row in facts['candidates'] if row.get('verification')!='image_observed']
        self.assertEqual(len(unresolved),1)
        self.assertEqual(unresolved[0]['amount_minor'],500)

    def test_cosmetic_chevron_does_not_discard_valid_card_but_missing_eligibility_does(self):
        data=fixture(); row=copy.deepcopy(data['offers'][2]); row['source_fragments'].append('>')
        facts,_=read_offers({},data['ocr'],[row],data['ref'],data['dimensions'])
        self.assertEqual(facts['offers'][0]['amount_minor'],1000)
        row['source_fragments'].append('已抵扣')
        facts,_=read_offers({},data['ocr'],[row],data['ref'],data['dimensions'])
        self.assertFalse([row for row in facts['offers'] if row['verification']=='image_verified'])
        self.assertEqual(len([row for row in facts['candidates'] if row.get('verification')!='image_observed']),1)

    def test_lone_badges_are_not_generic_cash_discount_facts(self):
        labels=['5折','下单返9折券','海底捞69折']
        facts,_=read_offers({'offers':[{'text':text} for text in labels]},
                           [{'text':text} for text in labels],[],'frame')
        self.assertEqual(facts['offers'],[])
        self.assertTrue(all(any(issue['text']==label and issue['reason']=='offer_context_incomplete'
                                for issue in facts['issues']) for label in labels))

    def test_vertical_join_cannot_cross_cards_or_change_numbers(self):
        data=fixture()
        self.assertTrue(fragment_matches('白条购买',data['ocr']))
        self.assertFalse(fragment_matches('满4000元可用满2000元可用',data['ocr']))
        self.assertFalse(fragment_matches('最高省息费1423.93元',data['ocr']))
        self.assertFalse(fragment_matches('¥200',data['ocr']))


class TabRuntime:
    def __init__(self,folder,selected='可再享优惠',allow_switch=True):
        self.active=selected; self.allow_switch=allow_switch; self.actions=[]
        self.capture_sequence=0
        self.store=Mock(); self._queue_reading=Mock(); self._pause=Mock()
        self.records=[r for r in fixture()['ocr'] if 600<=r['bounds'][1]<700]
        self.records += [{'text':'X','bounds':[1174,510,1223,559]},
                         {'text':'满300减20优惠券','bounds':[100,900,600,945]},
                         {'text':'开通立享最高再省¥62','bounds':[55,2623,559,2669]},
                         {'text':'一键开通','bounds':[1068,2648,1199,2692]}]
        self.frames={}
        for index,name in enumerate(viewer.OFFER_TABS):
            path=str(Path(folder)/f'{index}.png')
            image=Image.new('RGB',(1280,2772),(90,90,90))
            draw=ImageDraw.Draw(image); draw.rectangle((0,453,1279,2771),fill='white')
            box=next(r['bounds'] for r in self.records if r['text'].replace('亨','享')==name)
            center=(box[0]+box[2])//2
            draw.rectangle((center-20,685,center+20,692),fill=(255,20,55))
            image.save(path)
            self.frames[name]={'width':1280,'height':2772,'observation_id':name,
                               'screenshot_path':path,'screenshot_url':'/artifacts/'+str(index)+'.png'}

    def _guide_read(self,*args):
        return {'width':1280,'height':2772,'package':'com.jingdong.app.mall','targets':[],'native_state':{}}

    def _handoff_frame(self,*args,**kwargs):
        self.capture_sequence+=1
        frame={**self.frames[self.active], 'observation_id':self.active+':capture:'+str(self.capture_sequence)}
        if kwargs.get('readonly_offer'):
            frame.update(self._guide_read(),observation_id=frame['observation_id'],surface='offer_readonly',
                         readonly_offer_handoff=args[1]['guided'].get('command_id'))
            return frame,frame
        return self._guide_read(),frame

    def _frame_words(self,frame): return self.records

    def _guide_action(self,*args,**kwargs):
        action=args[4]; self.actions.append(action)
        if action.get('visual_offer_tab') and self.allow_switch: self.active=action['target_text']
        return True


class JdOfferTabTests(unittest.TestCase):
    def test_tabs_are_header_controls_with_image_selected_state(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=TabRuntime(folder); frame=runtime.frames[runtime.active]
            observation=viewer.bind(runtime._guide_read(),frame,runtime.records)
            group=viewer.tabs(observation,frame,runtime.records)
            self.assertEqual(group['selected'],'可再享优惠')
            self.assertEqual(set(group['controls']),set(viewer.OFFER_TABS))
            action=viewer.tab_action(observation,group,'开通立享')
            self.assertTrue(action['visual_offer_tab'])
            self.assertLess(action['y'],700)
            self.assertNotIn('target_id',action)
            self.assertIsNone(viewer.tab_action(observation,group,'一键开通'))
            self.assertIsNone(viewer.tab_action(observation,{**group,'ref':'stale'},'已享受优惠'))

    def test_bottom_of_one_tab_does_not_finish_others_and_each_saved_tab_has_proof(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=TabRuntime(folder); context={'guided':{'query':'商品','platform':'JD','command_id':'a'*32}}
            runtime._check=Mock();runtime._save=Mock();runtime._guide_current=Mock(return_value=True)
            runtime.engine=Mock()
            from test_offer_semantic_071 import answer
            runtime.engine.call.side_effect=lambda role,task,request,**kwargs:answer(request['frame_ref'])
            scan=OfferScan(runtime,'task',context,1)
            with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                scan.run(runtime._guide_read(),runtime.frames[runtime.active])
            guide=context['guided']; coverage=next(iter(guide['offer_tab_coverage'].values()))
            self.assertEqual(set(coverage['visited']),set(viewer.OFFER_TABS))
            self.assertEqual(set(coverage['completed']),set(viewer.OFFER_TABS))
            self.assertEqual(guide['offer_coverage'],'partial')
            self.assertIn('其他已存页面完整性未逐页核实',guide['offer_coverage_note'])
            self.assertEqual({row['tab'] for row in guide['offer_evidence']},set(viewer.OFFER_TABS))
            self.assertTrue(all(row['tab_selection_verified'] for row in guide['offer_evidence']))
            self.assertEqual(runtime._queue_reading.call_count,6)
            taps=[action for action in runtime.actions if action['type']=='tap']
            self.assertEqual([action['target_text'] for action in taps],['已享受优惠','开通立享'])
            self.assertTrue(all(action.get('visual_offer_tab') for action in taps))
            swipes=[action for action in runtime.actions if action['type']=='swipe']
            self.assertEqual(len(swipes),3)
            for action in swipes:
                self.assertEqual(action['native_intent'],'SCROLL_OFFER_CONTENT')
                left,top,right,bottom=action['offer_bounds']
                self.assertTrue(left<=action['x1']<right and left<=action['x2']<right)
                self.assertTrue(top<action['y2']<action['y1']<bottom)
                self.assertGreater(action['y2'],700)
            self.assertTrue(all(len(refs)==2 for refs in coverage['evidence_refs'].values()))
            self.assertEqual(runtime.engine.call.call_count,1)
            audit=runtime.engine.call.call_args.args[2]
            self.assertEqual(set(next(iter(audit['prior_coverage']['tabs'].values()))['completed']),set(viewer.OFFER_TABS))

    def test_sent_tap_without_changed_selection_remains_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=TabRuntime(folder,allow_switch=False); context={'guided':{'query':'商品'}}
            scan=OfferScan(runtime,'task',context,1)
            with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                scan.run(runtime._guide_read(),runtime.frames[runtime.active])
            guide=context['guided']; coverage=next(iter(guide['offer_tab_coverage'].values()))
            self.assertEqual(coverage['visited'],['可再享优惠'])
            self.assertEqual(guide['offer_coverage'],'partial')
            self.assertIn('已享受优惠',guide['offer_coverage_note'])
            self.assertNotIn('已浏览至页底',guide['offer_coverage_note'])

    def test_missing_applied_tab_label_cannot_be_reported_as_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=TabRuntime(folder); context={'guided':{'query':'商品'}}
            runtime.records=[r for r in runtime.records if r['text'].replace('亨','享')!='已享受优惠']
            scan=OfferScan(runtime,'task',context,1)
            with patch('guided_pages.page',return_value='OFFER_PANEL'),patch('guided_pages.at_bottom',return_value=True):
                scan.run(runtime._guide_read(),runtime.frames[runtime.active])
            guide=context['guided']; coverage=next(iter(guide['offer_tab_coverage'].values()))
            self.assertEqual(guide['offer_coverage'],'partial')
            self.assertNotIn('已享受优惠',coverage['visited'])
