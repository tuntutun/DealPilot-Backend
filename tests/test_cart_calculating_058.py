"""A pending platform quote needs new pixels, not another model read of old pixels."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from PIL import Image
import test_guided_shopping
from guided_shopping import GuidedShopping, picture_key
from guided_cart_settle import settle, WAITS
import guided_user_cart as cart
from runtime import _Interrupted

FIXTURE=json.loads((Path(__file__).parent/'fixtures/cart-calculating-058.json').read_text())


class Waiting(Exception):
    pass


class Captures(GuidedShopping):
    """Use the production cart probe and reader with a deterministic capture boundary."""
    def __init__(self,folder,records):
        self.store=Mock();self.store.data_dir=Path(folder)
        self._save=Mock();self.engine=Mock();self.engine.call.return_value={}
        self.text_reader=Mock();self.text_reader.read_crop.return_value=[]
        self.frames=[];self.words={};self.index=1;self.pictures=[];self.delays=[]
        self.cancelled=False;self.cancel_on_wait=False;self.cancel_on_capture=False
        self.queued=[]
        for i,rows in enumerate(records):
            ref='frame-'+str(i);path=Path(folder)/(ref+'.png')
            Image.new('RGB',(1280,2772),'white').save(path)
            state=dict(observerEpoch='boot',packageName='com.taobao.taobao',windowId=7,width=1280,height=2772,
                       cartPageEvidence='cart_footer',screenReady=True)
            self.frames.append(dict(width=1280,height=2772,observation_id=ref,targets=[],native_state=state,
                                    package=state['packageName'],screenshot_path=str(path)))
            self.words[ref]=rows
        self.context={'guided':{'platform':'taobao','step':'read_cart','cart_selection_owner':'user',
                      'user_cart_ack':'confirmed','dispatches':[]},'runtime':{'side':'SOURCE'}}

    def _check(self,*args):
        if self.cancelled:raise _Interrupted()

    def _queue_reading(self,task_id,context,generation,section,frame,native):
        self.queued.append((section,frame['observation_id'],native))

    def _pause(self,task_id,delay):
        self.delays.append(delay)
        if self.cancel_on_wait:self.cancelled=True

    def _guide_read(self,*args,picture=False,expected=None):
        self._check()
        frame=self.frames[min(self.index,len(self.frames)-1)]
        if picture:
            self.pictures.append(frame['observation_id']);self.index+=1
            if self.cancel_on_capture:self.cancelled=True
        return copy.deepcopy(frame)

    def _frame_words(self,frame):return self.words[frame['observation_id']]

    def _guide_wait(self,*args,**kwargs):
        self.waiting={'step':args[3],'title':args[4],'hint':args[5]}
        raise Waiting()

    def _guide_finish(self,*args):return self.context['guided']['cart']

    def run(self):
        return self._read_user_cart('task',self.context,1,self.frames[0],self.frames[0])


def stable():
    return [{'text':'全选','bounds':[68,2598,248,2651]},
            {'text':'合计:¥8999.00','bounds':[450,2579,797,2623]},
            {'text':'结算(1)','bounds':[963,2598,1116,2647]}]


class CartCalculatingTests(unittest.TestCase):
    def test_real_footer_cannot_quote_before_discount_or_membership_price(self):
        facts=cart.footer_facts(FIXTURE['records'],FIXTURE['height'])
        self.assertEqual(facts['selected_count'],1)
        self.assertIsNone(facts['cart_total_minor'])
        with tempfile.TemporaryDirectory() as folder:
            runtime=Captures(folder,[FIXTURE['records']])
            frame=runtime.frames[0]
            # A native total left over from the previous render cannot win.
            frame['targets']=[{**r,'id':str(i),'center':[(r['bounds'][0]+r['bounds'][2])//2,
                (r['bounds'][1]+r['bounds'][3])//2],'native_target':{}} for i,r in enumerate(stable())]
            facts=cart.read(runtime,'task',runtime.context['guided'],frame,lambda:True)
            self.assertTrue(facts['calculation_pending'])
            self.assertIsNone(facts['basket_total_minor'])
            runtime.engine.call.assert_not_called()

    def test_same_native_tree_recaptures_new_frame_then_quotes_only_stable_frame(self):
        with tempfile.TemporaryDirectory() as folder,patch('guided_shopping.OfferScan') as offers:
            runtime=Captures(folder,[FIXTURE['records'],FIXTURE['records'],stable()])
            self.assertEqual(picture_key(runtime.frames[0]),picture_key(runtime.frames[2]))
            result=runtime.run()
            self.assertEqual(runtime.pictures,['frame-1','frame-2'])
            self.assertEqual(result['basket_total_minor'],899900)
            self.assertEqual(result['image_row_ref'],'frame-2')
            self.assertEqual(runtime.context['guided']['cart_frame_ref'],'frame-2')
            self.assertEqual(runtime.context['guided']['cart_calculation_wait']['state'],'stable')
            # The quote is from the stable frame's footer; its item rows are read in the
            # background from that same frame, not while the phone waits on the cart.
            runtime.engine.call.assert_not_called()
            self.assertEqual([(section,ref) for section,ref,_ in runtime.queued],[('cart','frame-2')])
            self.assertTrue(runtime.queued[0][2]['user_cart'])
            self.assertEqual(offers.return_value.cart.call_args.args[1]['observation_id'],'frame-2')

    def test_never_stable_is_bounded_keeps_latest_evidence_and_specific_wait_reason(self):
        with tempfile.TemporaryDirectory() as folder,patch('guided_shopping.OfferScan') as offers:
            runtime=Captures(folder,[FIXTURE['records']]*4)
            with self.assertRaises(Waiting):runtime.run()
            self.assertEqual(len(runtime.pictures),len(WAITS))
            self.assertEqual(runtime.delays,list(WAITS))
            self.assertEqual(runtime.waiting['title'],'平台仍在计算优惠')
            self.assertEqual(runtime.context['guided']['cart_frame_ref'],'frame-3')
            self.assertTrue(runtime.context['guided']['quote_pending'])
            self.assertIsNone(runtime.context['guided']['cart']['basket_total_minor'])
            runtime.engine.call.assert_not_called();offers.assert_not_called()

    def test_cancel_during_wait_or_capture_never_reads_model_or_finishes_quote(self):
        for when in ['cancel_on_wait','cancel_on_capture']:
            with self.subTest(when=when),tempfile.TemporaryDirectory() as folder,patch('guided_shopping.OfferScan') as offers:
                runtime=Captures(folder,[FIXTURE['records'],stable()]);setattr(runtime,when,True)
                with self.assertRaises(_Interrupted):runtime.run()
                runtime.engine.call.assert_not_called();offers.assert_not_called()
                self.assertNotIn('cart_frame_ref',runtime.context['guided'])

    def test_different_app_window_epoch_or_non_cart_page_stops_before_capture(self):
        for change in ['package','windowId','observerEpoch','page']:
            with self.subTest(change=change),tempfile.TemporaryDirectory() as folder:
                runtime=Captures(folder,[FIXTURE['records'],stable()]);new=runtime.frames[1]
                if change=='package':new['package']='org.other.app'
                elif change=='page':
                    new['targets']=[{'id':'login','text':'请输入验证码','bounds':[0,300,500,340]}]
                else:new['native_state'][change]='changed'
                with self.assertRaises(Waiting):runtime.run()
                self.assertEqual(runtime.pictures,[])
                self.assertEqual(runtime.context['guided']['cart_calculation_wait']['state'],'page_changed')
                runtime.engine.call.assert_not_called()

    def test_repeated_frame_or_capture_failure_never_uses_pending_quote(self):
        for failure in ['stale','missing']:
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as folder:
                runtime=Captures(folder,[FIXTURE['records'],stable()])
                runtime._cart_probe=Mock(return_value=(runtime.frames[0],runtime.frames[0] if failure=='stale' else None,None))
                with self.assertRaises(Waiting):runtime.run()
                self.assertEqual(runtime.context['guided']['cart_calculation_wait']['state'],
                                 'stale_frame' if failure=='stale' else 'capture_unconfirmed')
                runtime.engine.call.assert_not_called()

    def test_loading_text_outside_footer_foreign_frame_or_missing_checkout_does_not_trigger(self):
        frame={'height':2772,'observation_id':'f'}
        pending=next(r for r in FIXTURE['records'] if '计算' in r['text'])
        checkout=next(r for r in FIXTURE['records'] if '结算' in r['text'])
        self.assertTrue(cart.calculation_pending(frame,[pending,checkout]))
        for rows in ([pending],[{**pending,'bounds':[500,1000,800,1040]},checkout],
                     [{**pending,'source_frame_ref':'old'},checkout]):
            self.assertEqual(cart.calculation_pending(frame,rows),[])

    def test_no_user_confirmation_or_missing_capture_binding_cannot_start_recapture(self):
        for missing in ['user_cart_ack','observerEpoch']:
            with self.subTest(missing=missing),tempfile.TemporaryDirectory() as folder:
                runtime=Captures(folder,[FIXTURE['records'],stable()])
                if missing=='user_cart_ack':runtime.context['guided'].pop(missing)
                else:runtime.frames[0]['native_state'].pop(missing)
                _,_,reason=settle(runtime,'task',runtime.context,1,runtime.frames[0],runtime.frames[0])
                self.assertEqual(reason,'surface_unconfirmed')
                self.assertEqual(runtime.pictures,[])

    def test_elapsed_deadline_stops_without_another_capture(self):
        with tempfile.TemporaryDirectory() as folder,patch('guided_cart_settle.time.monotonic',side_effect=[0,0,13]):
            runtime=Captures(folder,[FIXTURE['records']]*4)
            _,_,reason=settle(runtime,'task',runtime.context,1,runtime.frames[0],runtime.frames[0])
            self.assertEqual(reason,'timed_out')
            self.assertEqual(runtime.pictures,['frame-1'])


if __name__=='__main__':unittest.main()
