"""Actual initial JD tree/OCR/crop; dispatch receipts and later views are simulated."""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
import adb
from event_device import targets_for_state
import guided_pages as pages
from guided_offer_scan import OfferScan
from guided_shopping import GuidedShopping
from mobile_host import _device_type

FIXTURE=ROOT/'tests/fixtures/jd-offer-entry-067'
DATA=json.loads((FIXTURE/'entry.json').read_text())
TITLE='示例商品 Pro 笔记本电脑'


def observation():
    state=copy.deepcopy(DATA['state'])
    return {'observation_id':DATA['source_observation_id'],'native_state':state,
            'targets':targets_for_state(state),'package':state['packageName'],
            'width':state['width'],'height':state['height'],'input_allowed':True}


def make_scan(current=None, receipt=None):
    """Keep the real pre-dispatch validation; simulate Android's reply and next view."""
    observed=observation()
    runtime=Mock()
    runtime._frame_words.return_value=copy.deepcopy(DATA['records'])
    runtime._guide_read.return_value=current or copy.deepcopy(observed)
    runtime._guide_after.return_value={**observed,'offer_surface':{'name':'simulated offer drawer'}}
    runtime._guide_action=GuidedShopping._guide_action.__get__(runtime)
    device_type=_device_type(adb,targets_for_state)
    validator=device_type.__new__(device_type)
    dispatched=[]
    def simulate_receipt(task, serial, proposal, view):
        kind,args=validator._guided_tap(task,proposal,view,None)
        native=next(n['native_target'] for n in view['targets'] if n['id']==args['target_id'])
        dispatched.append({'action':kind,'args':args,'target':native})
        return receipt or {'ok':True,'sent':True}
    runtime.device.execute.side_effect=simulate_receipt
    context={'guided':{'query':'示例商品','title':TITLE,'platform':'JD','step':'read_offers','dispatches':[]},
             'runtime':{'side':'SOURCE','serial':'simulated-phone'}}
    scan=OfferScan(runtime,'task',context,1)
    scan.package=observed['package']
    return scan,runtime,dispatched


def reasons(runtime):
    return [call.kwargs['data']['reason'] for call in runtime.store.event.call_args_list
            if call.args[1]=='GUIDED_OFFER_ENTRY_DIAGNOSTIC']


class JdOfferEntryTests(unittest.TestCase):
    def test_actual_unlabelled_native_arrow_binds_only_its_ocr_offer_row(self):
        observed=observation()
        self.assertEqual(pages.page(observed),'PRODUCT_DETAIL')
        self.assertEqual(pages.detail_title(observed,'示例商品'),TITLE)
        self.assertFalse(any('可再享' in pages.label(n) for n in observed['targets']))
        self.assertIsNone(pages.offer_action(observed,True))
        action=pages.offer_text_action(observed,DATA['records'])
        self.assertEqual(action,{'type':'tap','target_id':'n42','target_text':'查看优惠明细',
                                 'native_intent':'OPEN_DISCOUNT_PANEL','x':1215,'y':1610})
        self.assertNotIn('visual_entry',action)  # Native ACTION_CLICK, never an unbound coordinate fallback.
        observed['targets'].reverse()
        self.assertEqual(pages.offer_text_action(observed,DATA['records']),action)
        self.assertEqual(hashlib.sha256((FIXTURE/'offer-strip.png').read_bytes()).hexdigest(),DATA['image']['crop_sha256'])
        with Image.open(FIXTURE/'offer-strip.png') as image:
            l,t,r,b=DATA['image']['crop_bounds']
            self.assertEqual(image.size,(r-l,b-t))

    def test_typo_is_local_to_caption_and_never_fixes_other_words_or_numbers(self):
        for caption in ('可再享:8国家贴息 24期息费5折','可再亨：8国家贴息 24期息费5折'):
            rows=copy.deepcopy(DATA['records']);rows[1]['text']=caption
            self.assertEqual(pages.offer_text_action(observation(),rows)['target_id'],'n42')
        for caption in ('开通享:8国家贴息 24期息费5折','可再亨:8国家贴息 24期息费6折',
                        '可再享:国家贴息','优惠活动 可再亨:8国家贴息 24期息费5折'):
            rows=copy.deepcopy(DATA['records']);rows[1]['text']=caption
            self.assertIsNone(pages.offer_text_action(observation(),rows),caption)

    def test_arrow_requires_unique_geometry_enabled_control_and_two_local_native_terms(self):
        for mutation in ('ambiguous','large_arrow','wrong_row','labelled_claim','disabled','nonclickable',
                         'missing_term','changed_digit','unrelated_term','term_outside_row','no_parent','disabled_parent'):
            observed=observation();nodes={n['id']:n for n in observed['targets']}
            if mutation=='ambiguous':observed['targets'].append({**nodes['n42'],'id':'duplicate'})
            elif mutation=='large_arrow':nodes['n42']['bounds'][0]=1000
            elif mutation=='wrong_row':nodes['n42']['bounds']=[1203,1705,1228,1731]
            elif mutation=='labelled_claim':nodes['n42']['text']='立即领取'
            elif mutation=='disabled':nodes['n42']['native_target']['enabled']=False
            elif mutation=='nonclickable':nodes['n42']['clickable']=False
            elif mutation=='missing_term':observed['targets'].remove(nodes['n36'])
            elif mutation=='changed_digit':nodes['n37']['text']='24期息费6折'
            elif mutation=='unrelated_term':nodes['n36']['text']='普通说明'
            elif mutation=='term_outside_row':nodes['n36']['parent_id']='n48'
            elif mutation=='no_parent':nodes['n42']['parent_id']=None
            else:nodes['n31']['native_target']['enabled']=False
            self.assertIsNone(pages.offer_text_action(observed,DATA['records']),mutation)
        for mutation in ('other_app','protected','duplicate_caption','caption_moved'):
            observed=observation();rows=copy.deepcopy(DATA['records'])
            if mutation=='other_app':observed['package']='com.taobao.taobao'
            elif mutation=='protected':observed['targets'][49]['text']='确认订单'
            elif mutation=='duplicate_caption':rows.append(copy.deepcopy(rows[1]))
            else:rows[1]['bounds']=[40,1700,768,1746]
            self.assertIsNone(pages.offer_text_action(observed,rows),mutation)

    def test_find_reaches_real_runtime_precheck_with_exact_native_target_and_mocked_receipt(self):
        scan,runtime,dispatched=make_scan()
        observed=observation()
        result,_=scan.find(observed,copy.deepcopy(observed))
        self.assertEqual(result['offer_surface']['name'],'simulated offer drawer')
        self.assertEqual(len(dispatched),1)
        self.assertEqual(dispatched[0]['target']['ref'],'n42')
        self.assertEqual(dispatched[0]['target']['text'],'')
        self.assertTrue(dispatched[0]['target']['clickable'])
        self.assertEqual(dispatched[0]['args']['native_intent'],'OPEN_DISCOUNT_PANEL')
        self.assertNotIn('visual_entry',dispatched[0]['args'])
        self.assertEqual(scan.guide['last_offer_action']['accepted'],True)
        self.assertEqual(reasons(runtime),[])
        self.assertEqual(scan.guide.get('offer_evidence',[]),[])  # A simulated click is not saved offer evidence.

    def test_old_saved_image_does_not_authorize_the_ocr_arrow(self):
        scan,runtime,dispatched=make_scan();observed=observation()
        scan.find(observed,{**observed,'observation_id':'old-capture'})
        self.assertEqual(reasons(runtime),['stale_entry_frame'])
        self.assertEqual(dispatched,[])
        runtime._guide_read.assert_not_called()

    def test_entry_page_identity_and_control_failures_have_distinct_diagnostics(self):
        for mutation,expected in [('no_frame','entry_not_found'),('wrong_page','not_product_detail'),
                                 ('wrong_product','identity_changed'),('moved_arrow','control_changed'),
                                 ('new_window','page_changed_after_read'),('new_product','identity_changed_after_read')]:
            before=observation();current=copy.deepcopy(before);frame=copy.deepcopy(before)
            if mutation=='no_frame':frame=None
            elif mutation=='wrong_page':before['targets']=[]
            elif mutation=='wrong_product':before['targets'][49]['text']='另一款完全不同的商品'
            elif mutation=='moved_arrow':current['targets'][42]['bounds'][0]+=2
            elif mutation=='new_window':current['native_state']['windowId']+=1
            else:current['targets'][49]['text']='另一款完全不同的商品'
            scan,runtime,dispatched=make_scan(current)
            scan.find(before,frame)
            self.assertEqual(reasons(runtime),[expected],mutation)
            self.assertEqual(dispatched,[],mutation)
            diagnostic=runtime.store.event.call_args.kwargs['data']
            self.assertNotIn(TITLE,json.dumps(diagnostic,ensure_ascii=False))
            self.assertNotIn('另一款',json.dumps(diagnostic,ensure_ascii=False))

    def test_rejected_or_unconfirmed_dispatch_does_not_become_offer_coverage(self):
        for accepted in (False,True):
            receipt={'ok':accepted,'sent':accepted,'error':None if accepted else 'semantic_click_unavailable'}
            scan,runtime,dispatched=make_scan(receipt=receipt);observed=observation()
            runtime._guide_after.return_value=copy.deepcopy(observed)
            with patch.object(scan,'probe',return_value=(observed,None)),\
                    patch.object(scan,'frame_bound',return_value=(observed,None)):
                scan.find(observed,copy.deepcopy(observed))
            expected=[] if accepted else ['action_rejected']
            self.assertEqual(reasons(runtime),expected+['opened_surface_unconfirmed'])
            self.assertEqual(len(dispatched),1)
            self.assertEqual(scan.guide.get('offer_evidence',[]),[])
            self.assertNotEqual(scan.guide.get('offer_coverage'),'complete')


if __name__=='__main__':unittest.main()
