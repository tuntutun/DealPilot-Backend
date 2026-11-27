"""Offer observation and action permissions stay separate across the mobile bridge."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from PIL import Image
import adb
from event_device import targets_for_state
from mobile_host import _device_type
from guided_shopping import GuidedShopping,offer_readonly_handoff
from test_mobile_host import FakeAndroid

TOKEN='a'*32


class OfferBridge(FakeAndroid):
    def __init__(self):
        super().__init__()
        self.captures=[]
        self.consistent=True

    def request(self,method,payload):
        data=json.loads(payload)
        if method in {'guided_picture','guided_state'}:
            if method=='guided_picture':
                self.captures.append(data)
                Image.new('RGB',(400,800),'white').save(data['path'])
            return json.dumps({'ok':True,'state':self.state,'consistent':self.consistent,
                               'window_consistent':True,'layout_stable':True})
        return super().request(method,payload)


class ReadonlyOfferBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.bridge=OfferBridge()
        self.device=_device_type(adb,targets_for_state)(self.temp.name,self.bridge)
        self.device.set_owner('android-local','AGENT','task')

    def tearDown(self):self.temp.cleanup()

    def frame(self,surface='offer_readonly',token=TOKEN):
        return self.device.observe('task','android-local',surface=surface,guided='TAOBAO_FAMILY',
            picture=True,expected=copy.deepcopy(self.bridge.state),readonly_offer_handoff=token)

    def action(self,frame,**changes):
        bound={'frame_ref':frame['observation_id'],'handoff_id':TOKEN,'purpose':'EXPAND_DETAILS',
               'bounds':[220,300,290,345],'context_bounds':[20,260,350,380],
               'label':'详情','context_text':'当前商品优惠','expected_change':'优惠内容展开'}
        bound.update(changes)
        return {'type':'tap','guided':True,'platform':'TAOBAO_FAMILY','native_intent':'BROWSE_OFFER_READONLY',
                'target_text':'查看优惠详情','x':255,'y':322,'readonly_offer':bound,'request_id':'readonly-one'}

    def execute(self,action,frame):
        return self.device.execute('task','android-local',action,frame)

    def test_current_stable_capture_transfers_the_same_handoff_and_never_claims_effect(self):
        frame=self.frame()
        self.assertEqual(self.bridge.captures[-1]['readonly_offer_handoff'],TOKEN)
        self.assertEqual(frame['readonly_offer_handoff'],TOKEN)
        self.assertTrue(frame['guided_capture_receipt'])
        result=self.execute(self.action(frame),frame)
        self.assertTrue(result['sent'])
        self.assertFalse(result['effect_verified'])
        self.assertEqual(self.bridge.dispatched[0]['args']['readonly_offer']['handoff_id'],TOKEN)

    def test_ordinary_capture_and_moving_capture_do_not_grant_semantic_actions(self):
        for surface,stable in [('detail',True),('offer_readonly',False)]:
            self.bridge.consistent=stable
            frame=self.frame(surface)
            self.assertNotIn('readonly_offer_handoff',frame)
            result=self.execute(self.action(frame),frame)
            self.assertFalse(result['sent'])
        self.assertEqual(self.bridge.dispatched,[])

    def test_foreign_frame_handoff_or_commerce_purpose_is_rejected_before_dispatch(self):
        for changes in [{'frame_ref':'foreign'},{'handoff_id':'b'*32},{'purpose':'CLAIM_COUPON'},
                        {'purpose':'ADD_TO_CART'},{'purpose':'SELECT_SKU'}]:
            frame=self.frame()
            result=self.execute(self.action(frame,**changes),frame)
            self.assertEqual(result['error'],'readonly_offer_binding_invalid')
        self.assertEqual(self.bridge.dispatched,[])

    def test_outside_context_noninteger_bounds_and_changed_point_are_rejected(self):
        for changes in [{'context_bounds':[0,0,100,100]},{'bounds':[220,300,290,345.0]},
                        {'bounds':[210,300,290,345]}]:
            frame=self.frame()
            result=self.execute(self.action(frame,**changes),frame)
            self.assertEqual(result['error'],'readonly_offer_binding_invalid')
        self.assertEqual(self.bridge.dispatched,[])

    def test_existing_commerce_and_owner_guards_still_apply(self):
        frame=self.frame();action=self.action(frame)
        action['target_text']='查看并领取优惠券'
        self.assertEqual(self.execute(action,frame)['error'],'prohibited_commerce_action')
        self.device.set_owner('android-local','HUMAN','task')
        self.assertEqual(self.execute(self.action(frame),frame)['error'],'manual_owner')
        self.assertEqual(self.bridge.dispatched,[])

    def test_invalid_handoff_is_not_granted_by_capture(self):
        frame=self.frame(token='invalid')
        self.assertNotIn('readonly_offer_handoff',frame)
        self.assertEqual(self.execute(self.action(frame),frame)['error'],'readonly_offer_binding_invalid')


class ReadonlyOfferHandoffTests(unittest.TestCase):
    def test_observation_scope_follows_explicit_reading_not_search_or_user_selection(self):
        for step in ('detail','read_offers','picture_offers'):
            self.assertEqual(offer_readonly_handoff({'step':step,'command_id':TOKEN}),TOKEN)
        for step in ('search','pick','cart_select','add_selected','result','finish','blocked'):
            self.assertIsNone(offer_readonly_handoff({'step':step,'command_id':TOKEN}))
        self.assertIsNone(offer_readonly_handoff({'step':'detail','command_id':'invalid'}))
        self.assertIsNone(offer_readonly_handoff({'step':'read_cart','command_id':TOKEN}))
        self.assertEqual(offer_readonly_handoff({'step':'read_cart','command_id':TOKEN,
            'cart_ref':'cart-frame','cart_capture_binding':{'windowId':4}}),TOKEN)

    def test_semantic_capture_cannot_reuse_cached_pixels_as_current_input_permission(self):
        runtime=GuidedShopping()
        runtime.store=Mock();runtime._save=Mock()
        before={'package':'com.taobao.taobao','width':400,'height':800,'targets':[],
                'observation_id':'before','native_state':{'windowId':3,'observerEpoch':'epoch'}}
        frames=[{**before,'observation_id':ref,'screenshot_path':'/tmp/unused.png'} for ref in ('first','second')]
        runtime._guide_read=Mock(side_effect=frames)
        context={'guided':{'step':'detail','command_id':TOKEN},'runtime':{}}
        for ref in ('first','second'):
            _,frame=runtime._handoff_frame('task',context,1,before,'offers',scope='same',readonly_offer=True)
            self.assertEqual(frame['observation_id'],ref)
        self.assertEqual(runtime._guide_read.call_count,2)
        self.assertTrue(all(call.kwargs['readonly_offer'] for call in runtime._guide_read.call_args_list))

    def test_optional_cart_capture_failure_does_not_reenter_blocking_phone_read(self):
        runtime=GuidedShopping();runtime.store=Mock();runtime._save=Mock()
        runtime._guide_read=Mock(side_effect=[None,AssertionError('must not reenter phone handoff')])
        observation={'package':'com.jingdong.app.mall','width':400,'height':800,'targets':[],
                     'observation_id':'cart','native_state':{'windowId':3,'observerEpoch':'epoch'}}
        context={'guided':{'step':'read_cart','command_id':TOKEN,'cart_ref':'cart',
            'cart_capture_binding':{'windowId':3},'cart':{'basket_total_minor':25999}}}
        current,frame=runtime._handoff_frame('task',context,1,observation,'offers',readonly_offer=True)
        self.assertIs(current,observation);self.assertIsNone(frame)
        runtime._guide_read.assert_called_once()
        self.assertEqual(context['guided']['cart']['basket_total_minor'],25999)

    def detail_runtime(self,token=TOKEN):
        runtime=GuidedShopping()
        runtime._handoff_frame=Mock();runtime._queue_reading=Mock()
        runtime._offer_wait=Mock(return_value='pending');runtime._guide_add=Mock(return_value='next')
        context={'guided':{'step':'detail','command_id':token,'query':'棉质短袖','platform':'TAOBAO_FAMILY'},'runtime':{}}
        observation={'observation_id':'frame','package':'com.taobao.taobao','width':400,'height':800,
                     'native_state':{},'targets':[]}
        runtime._handoff_frame.return_value=(observation,observation)
        return runtime,context,observation

    def test_confirmed_unfamiliar_detail_is_observed_before_template_classification(self):
        runtime,context,observation=self.detail_runtime()
        augmented={**observation,'semantic_offer':{'frame_ref':'frame','valid':True,
                   'page_kind':'PRODUCT_DETAIL','product_title':'棉质短袖 纯棉 多色可选'}}
        with patch('guided_offer_semantic.SemanticOfferBrowse') as semantic,patch('guided_shopping.OfferScan') as scanner:
            semantic.return_value.inspect.return_value=augmented
            scanner.return_value.restore.return_value=True
            scanner.return_value.needs_manual_recovery=False  # Successful scan, after unfamiliar-page recognition.
            self.assertEqual(runtime._guide_detail('task',context,1,observation),'next')
            self.assertTrue(runtime._handoff_frame.call_args.kwargs['readonly_offer'])
            runtime._queue_reading.assert_called_once()
            self.assertEqual(runtime._queue_reading.call_args.args[3],'detail')
            self.assertEqual(context['guided']['title'],'棉质短袖 纯棉 多色可选')
            scanner.return_value.run.assert_called_once_with(augmented,observation)

    def test_unconfirmed_or_different_product_never_advances_to_browsing(self):
        for token,kind,title in [('invalid','PRODUCT_DETAIL','棉质短袖'),
                                 (TOKEN,'UNKNOWN',''),(TOKEN,'CART',''),
                                 (TOKEN,'PRODUCT_DETAIL','智能吸尘器全套')]:
            runtime,context,observation=self.detail_runtime(token)
            context['guided']['title']='棉质短袖'
            augmented={**observation,'semantic_offer':{'frame_ref':'frame','valid':kind!='UNKNOWN',
                       'page_kind':kind,'product_title':title}}
            with patch('guided_offer_semantic.SemanticOfferBrowse') as semantic,patch('guided_shopping.OfferScan') as scanner:
                semantic.return_value.inspect.return_value=augmented
                self.assertEqual(runtime._guide_detail('task',context,1,observation),'pending')
                scanner.assert_not_called()
                runtime._queue_reading.assert_not_called()
                if token=='invalid':runtime._handoff_frame.assert_not_called()


if __name__=='__main__':unittest.main()
