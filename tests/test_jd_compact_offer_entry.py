"""Recorded JD native/OCR geometry; ids, receipts and later panel are simulated."""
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
from guided_offer_scan import OfferScan
from guided_shopping import GuidedShopping
from mobile_host import _device_type

DATA=json.loads((ROOT/'tests/fixtures/jd-compact-offer-20261209.json').read_text())


def observation():
    # The saved model input omitted native references and parents. Stable test
    # references preserve every recorded control; no ancestry is invented.
    state={'packageName':'com.jingdong.app.mall',**DATA['image_dimensions'],
           'screenReady':True,'windowId':1,'observerEpoch':'recorded-test','targets':[]}
    for i,node in enumerate(DATA['native_controls']):
        state['targets'].append({'ref':'n'+str(i),'text':node['text'],'className':node['class'],
            'clickable':node['clickable'],'enabled':True,
            'bounds':dict(zip(('left','top','right','bottom'),node['bounds']))})
    return {'native_state':state,'targets':targets_for_state(state),'package':state['packageName'],
            **DATA['image_dimensions'],'observation_id':'recorded-compact-detail','input_allowed':True}


TITLE=DATA['native_controls'][32]['text']


def make_scan(current=None,receipt=None):
    observed=observation();runtime=Mock()
    runtime._frame_words.return_value=copy.deepcopy(DATA['ocr_records'])
    runtime._guide_read.return_value=current or copy.deepcopy(observed)
    runtime._guide_after.return_value={**observed,'offer_surface':{'name':'simulated offer drawer'}}
    runtime._guide_action=GuidedShopping._guide_action.__get__(runtime)
    cls=_device_type(adb,targets_for_state);validator=cls.__new__(cls)
    dispatched=[]
    def simulate(task,serial,proposal,view):
        kind,args=validator._guided_tap(task,proposal,view,None)
        dispatched.append({'action':kind,'args':args})
        return receipt if receipt is not None else {'ok':True,'sent':True}
    runtime.device.execute.side_effect=simulate
    context={'guided':{'query':'小米18 Pro','title':TITLE,'platform':'JD','step':'read_offers','dispatches':[]},
             'runtime':{'side':'SOURCE','serial':'simulated-phone'}}
    scan=OfferScan(runtime,'task',context,1);scan.package=observed['package']
    return scan,runtime,dispatched


class JdCompactOfferTests(unittest.TestCase):
    def test_recorded_strip_selects_one_native_row_with_no_pixel_fallback(self):
        view=observation()
        self.assertEqual(len(view['targets']),70)
        self.assertEqual(pages.page(view),'PRODUCT_DETAIL')
        self.assertIsNone(pages.offer_action(view,True))
        action=pages.offer_text_action(view,DATA['ocr_records'])
        self.assertEqual(action,{'type':'tap','native_intent':'OPEN_DISCOUNT_PANEL','target_id':'n24',
                                 'target_text':'查看优惠明细','x':640,'y':1647})
        self.assertNotIn('visual_entry',action)
        self.assertNotIn('readonly_offer',action)
        self.assertEqual(view['targets'][3]['bounds'],[0,0,1280,1800])
        view['targets'].reverse()
        self.assertEqual(pages.offer_text_action(view,DATA['ocr_records']),action)

    def test_actual_find_rebinds_and_sends_once_then_checks_panel(self):
        scan,runtime,dispatched=make_scan();view=observation()
        result,_=scan.find(view,copy.deepcopy(view))
        self.assertEqual(result['offer_surface']['name'],'simulated offer drawer')
        runtime._guide_read.assert_called_once()
        self.assertEqual(len(dispatched),1)
        self.assertEqual(dispatched[0]['args']['target_id'],'n24')
        self.assertEqual(dispatched[0]['args']['native_intent'],'OPEN_DISCOUNT_PANEL')
        self.assertNotIn('visual_entry',dispatched[0]['args'])
        self.assertTrue(scan.guide['last_offer_action']['sent'])
        self.assertTrue(scan.guide['last_offer_action']['accepted'])
        self.assertEqual(scan.guide.get('offer_evidence',[]),[])

    def test_no_arrow_stale_capture_or_changed_target_does_not_send(self):
        for mutation in ('no_arrow','stale','moved','new_window'):
            scan,runtime,dispatched=make_scan();view=observation();frame=copy.deepcopy(view)
            if mutation=='no_arrow':runtime._frame_words.return_value=[]
            elif mutation=='stale':frame['observation_id']='old'
            elif mutation=='moved':runtime._guide_read.return_value['targets'][24]['bounds'][0]+=2
            else:runtime._guide_read.return_value['native_state']['windowId']=2
            scan.find(view,frame)
            self.assertEqual(dispatched,[],mutation)

    def test_only_passive_single_strip_with_two_independent_terms_qualifies(self):
        for mutation in ('active_claim','active_term','unsafe_static','duplicate','giant','disabled','hidden',
                         'checkable_row','checkable_child','wrong_class','other_app','protected',
                         'no_price','no_title','one_term','changed_number'):
            view=observation();rows=copy.deepcopy(DATA['ocr_records']);nodes=view['targets']
            if mutation=='active_claim':nodes[29].update(text='立即领取',clickable=True)
            elif mutation=='active_term':nodes[29]['clickable']=True
            elif mutation=='unsafe_static':nodes[29]['text']='立即购买'
            elif mutation=='duplicate':nodes.append({**copy.deepcopy(nodes[24]),'id':'duplicate'})
            elif mutation=='giant':nodes[24]['bounds'][1]=800
            elif mutation=='disabled':nodes[24]['native_target']['enabled']=False
            elif mutation=='hidden':nodes[24]['visible']=False
            elif mutation=='checkable_row':nodes[24]['native_target']['checkable']=True
            elif mutation=='checkable_child':nodes[26]['native_target']['checkable']=True
            elif mutation=='wrong_class':nodes[24]['class']='android.widget.Button'
            elif mutation=='other_app':view['package']='com.taobao.taobao'
            elif mutation=='protected':nodes[32]['text']='确认订单'
            elif mutation=='no_price':
                for n in nodes:
                    if n['bounds'][3]<1592:n['text']=n['text'].replace('¥','')
            elif mutation=='no_title':nodes[32]['text']='普通说明'
            elif mutation=='one_term':nodes[30]['text']='下单返8折券'
            else:
                for r in rows:r['text']=r['text'].replace('白条减20元','白条减21元')
            self.assertIsNone(pages.offer_text_action(view,rows),mutation)

    def test_arrow_and_ocr_must_be_unique_inside_the_same_native_row(self):
        for mutation in ('missing','outside','duplicate','too_large','wrong_symbol','caption_elsewhere'):
            rows=copy.deepcopy(DATA['ocr_records']);arrow=next(r for r in rows if r['text']=='》')
            if mutation=='missing':rows.remove(arrow)
            elif mutation=='outside':arrow['bounds']=[1183,1800,1195,1825]
            elif mutation=='duplicate':rows.append(copy.deepcopy(arrow))
            elif mutation=='too_large':arrow['bounds']=[1100,1600,1250,1690]
            elif mutation=='wrong_symbol':arrow['text']='立即领取'
            else:
                next(r for r in rows if '白条减20元' in r['text'])['bounds']=[55,2000,1039,2047]
            self.assertIsNone(pages.offer_text_action(observation(),rows),mutation)

    def test_accepted_without_panel_and_unknown_receipt_do_not_claim_success(self):
        for receipt in ({'ok':True,'sent':True},{'ok':False,'sent':None}):
            scan,runtime,dispatched=make_scan(receipt=receipt);view=observation()
            runtime._guide_after.return_value=copy.deepcopy(view)
            with patch.object(scan,'probe',return_value=(view,None)),\
                    patch.object(scan,'frame_bound',return_value=(view,None)):
                scan.find(view,copy.deepcopy(view))
                scan.find(view,copy.deepcopy(view))
            self.assertEqual(len(dispatched),1)
            self.assertEqual(scan.guide.get('offer_evidence',[]),[])
            self.assertFalse(scan.opened_surface)


if __name__=='__main__':unittest.main()
