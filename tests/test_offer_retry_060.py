"""A rejected JD navigation must refresh its target; an uncertain tap is never replayed."""
import copy
import unittest
from unittest.mock import Mock
import test_guided_shopping as fixtures
from guided_shopping import GuidedShopping
from guided_offer_scan import OfferScan
from event_device import targets_for_state


class RetryRuntime(GuidedShopping):
    def __init__(self,receipts):
        self.bridge=fixtures.ShoppingBridge(fixtures.JD);self.bridge.page='detail'
        self.context={'guided':{'query':fixtures.TITLE,'title':fixtures.TITLE,'platform':'JD',
            'step':'detail','dispatches':[]},'runtime':{'side':'TARGET','serial':'test'}}
        self.receipts=iter(receipts);self.serial=0;self.sent=[];self.captured=[]
        self.store=Mock();self._save=Mock();self._check=Mock();self._pause=Mock()
        self.device=Mock();self.device.execute.side_effect=self.execute
        self.old_capture=None;self.replace_title=False

    def _guide_read(self,*args):
        self.serial+=1;state=self.bridge.state()
        if self.replace_title:
            state['targets'][0]['text']='另一品牌完全不同的平板电脑'
        return {'observation_id':'fresh-'+str(self.serial),'width':500,'height':1000,
            'package':fixtures.JD,'native_state':state,'targets':targets_for_state(state)}

    def _handoff_frame(self,*args,**kwargs):
        obs=args[3];self.captured.append(obs['observation_id'])
        return obs,None if obs['observation_id']==self.old_capture else dict(obs)

    def _frame_words(self,frame):return []

    def execute(self,task_id,serial,request,observation):
        self.sent.append((request,copy.deepcopy(observation)))
        result=next(self.receipts)
        if result.get('ok'):self.bridge.page='panel'
        if result.get('replace_title'):self.replace_title=True
        return result

    def _guide_after(self,*args):return self._guide_read()

    def scan(self):
        result=OfferScan(self,'task',self.context,1);result.package=fixtures.JD
        return result


class OfferRetryTests(unittest.TestCase):
    def test_rejected_click_refreshes_the_control_and_records_distinct_requests(self):
        diagnostic={'content_changes':{'changed_count':1,'critical_changed':False},'sentinel':'retry-060'}
        r=RetryRuntime([{'ok':False,'sent':False,'error':'guided_page_changed','capture_diagnostics':diagnostic},
                        {'ok':True,'sent':True}])
        obs,_=r.scan().find(r._guide_read(),None)
        self.assertEqual(len(r.sent),2)
        self.assertNotEqual(r.sent[0][0]['request_id'],r.sent[1][0]['request_id'])
        self.assertNotEqual(r.sent[0][1]['observation_id'],r.sent[1][1]['observation_id'])
        self.assertTrue(any(t['text']=='优惠明细' for t in obs['targets']))
        self.assertTrue(r.context['guided']['last_offer_action']['accepted'])
        events=[call for call in r.store.event.call_args_list if call.args[1]=='GUIDED_ACTION']
        self.assertEqual(events[0].kwargs['data']['capture_diagnostics'],diagnostic)

    def test_sent_or_unknown_click_is_never_replayed(self):
        for sent in (True,None):
            with self.subTest(sent=sent):
                r=RetryRuntime([{'ok':False,'sent':sent,'error':'guided_page_changed'}])
                r.scan().find(r._guide_read(),None)
                self.assertEqual(len(r.sent),1)

    def test_repeated_rejections_are_bounded_and_product_change_stops_retry(self):
        r=RetryRuntime([{'ok':False,'sent':False,'error':'target_changed'}]*3)
        r.scan().find(r._guide_read(),None)
        self.assertEqual(len(r.sent),3)
        r=RetryRuntime([{'ok':False,'sent':False,'error':'target_changed','replace_title':True}])
        r.scan().find(r._guide_read(),None)
        self.assertEqual(len(r.sent),1)

    def test_capture_retry_uses_fresh_native_state_instead_of_failed_snapshot(self):
        r=RetryRuntime([]);obs=r._guide_read();r.old_capture=obs['observation_id']
        _,frame=r.scan().capture(obs,'initial')
        self.assertIsNotNone(frame)
        self.assertEqual(len(r.captured),2)
        self.assertNotEqual(r.captured[0],r.captured[1])

    @staticmethod
    def panel(r,title=None):
        r.bridge.page='panel'
        # No query-matched coupon text may stand in for an explicit product title.
        r.bridge.views.pop('panel',None)
        nodes=r.bridge.state()['targets']
        if title:
            nodes.append(fixtures.node('product',title,210,resource='shop:id/item_title'))
        r.bridge.views['panel']=nodes

    def test_retry_into_another_products_panel_is_not_browsed_or_closed(self):
        r=RetryRuntime([{'ok':False,'sent':False,'error':'guided_page_changed'}])
        initial=r._guide_read();execute=r.execute
        def changed(*args):
            result=execute(*args)
            self.panel(r,'另一品牌完全不同的平板电脑')
            return result
        r.device.execute.side_effect=changed
        scan=r.scan();scan.browse=Mock()
        scan.run(initial,None)
        scan.browse.assert_not_called()
        self.assertTrue(scan.identity_conflict)
        self.assertEqual(r.context['guided']['offer_coverage'],'partial')
        self.assertFalse(scan.restore('PRODUCT_DETAIL'))
        self.assertEqual(len(r.sent),1)
        self.assertFalse(r.context['guided'].get('offer_evidence'))

    def test_capture_retry_in_panel_stops_on_a_known_product_change(self):
        r=RetryRuntime([]);self.panel(r,fixtures.TITLE)
        r._queue_reading=Mock()
        initial=r._guide_read();original=r._handoff_frame
        def rejected(*args,**kwargs):
            original(*args,**kwargs)
            self.panel(r,'另一品牌完全不同的平板电脑')
            return args[3],None
        r._handoff_frame=Mock(side_effect=rejected)
        scan=r.scan();observation,frame=scan.capture(initial,'panel')
        self.assertIsNone(frame)
        self.assertTrue(scan.identity_conflict)
        self.assertEqual(r._handoff_frame.call_count,1)
        scan.save(observation,None,'优惠明细','changed')
        r._queue_reading.assert_not_called()
        self.assertFalse(r.context['guided'].get('offer_text_only'))
        self.assertEqual(r.sent,[])

    def test_returned_capture_of_another_known_product_is_not_accepted(self):
        r=RetryRuntime([]);initial=r._guide_read()
        r._queue_reading=Mock()
        self.panel(r,'另一品牌完全不同的平板电脑');changed=r._guide_read()
        r._handoff_frame=Mock(return_value=(changed,dict(changed)))
        scan=r.scan();_,frame=scan.capture(initial,'panel')
        self.assertIsNone(frame)
        self.assertTrue(scan.identity_conflict)
        self.assertEqual(r._pause.call_count,0)
        scan.save(changed,dict(changed),'优惠明细','changed')
        r._queue_reading.assert_not_called()
        self.assertFalse(r.context['guided'].get('offer_evidence'))

    def test_same_or_unknown_panel_title_and_multi_product_cart_are_unchanged(self):
        for title,scope in ((fixtures.TITLE,'detail'),(None,'detail'),
                            ('另一品牌完全不同的平板电脑','cart')):
            with self.subTest(title=title,scope=scope):
                r=RetryRuntime([]);self.panel(r,title)
                initial=r._guide_read()
                scan=OfferScan(r,'task',r.context,1,scope=scope);scan.package=fixtures.JD
                _,frame=scan.capture(initial,'panel')
                self.assertIsNotNone(frame)
                self.assertFalse(scan.identity_conflict)
                self.assertEqual(scan.issues,[])

    def test_capture_exhaustion_does_not_pause_or_read_after_last_attempt(self):
        r=RetryRuntime([]);initial=r._guide_read()
        r._handoff_frame=Mock(side_effect=lambda *args,**kwargs:(args[3],None))
        _,frame=r.scan().capture(initial,'panel')
        self.assertIsNone(frame)
        self.assertEqual(r._handoff_frame.call_count,3)
        self.assertEqual(r._pause.call_count,2)
        self.assertEqual(r.serial,3)  # Initial observation plus two retry reads.


if __name__=='__main__':unittest.main()
