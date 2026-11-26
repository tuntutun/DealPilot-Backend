"""Original OCR incident excerpts plus deterministic lifecycle regressions."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw
import test_guided_shopping as flow
import test_mobile_host as model_tests
import guided_pages as pages
import guided_cart_image as cart_image
from guided_offer_proof import read_offers, merge_repair
from guided_shopping import GuidedShopping

FIXTURE=json.loads((Path(__file__).parent/'fixtures/cart-offer-050.json').read_text())


class OriginalEvidenceTests(unittest.TestCase):
    def test_original_total_label_recovers_only_beside_checkout_without_changing_amount(self):
        frame={**FIXTURE,'observation_id':FIXTURE['cart_ref']}
        words=copy.deepcopy(FIXTURE['cart_ocr'])
        self.assertEqual(pages.cart_photo_kind(frame,words),'cart_screenshot')
        facts=pages.cart_facts({'targets':[],'height':2772},'手机',1)
        pages.read_cart_total(facts,words,2772,1)
        self.assertEqual(facts['cart_total_minor'],599900)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(facts['total_evidence'][0]['original_text'],'台计:¥5999')
        self.assertEqual(words,FIXTURE['cart_ocr'])
        without_checkout=[r for r in words if not r['text'].startswith('结算')]
        facts=pages.cart_facts({'targets':[],'height':2772},'手机',1)
        pages.read_cart_total(facts,without_checkout,2772,1)
        self.assertIsNone(facts['cart_total_minor'])
        bad=[{**r,'text':r['text'].replace('5999','S999')} for r in words]
        pages.read_cart_total(facts,bad,2772,1)
        self.assertIsNone(facts['cart_total_minor'])

    def test_reward_glyphs_and_coordinate_units_preserve_599_points_without_cash_discount(self):
        row={'kind':'OTHER','source_text':'天猫积分 购买预计可得599积分','evidence_ref':FIXTURE['offer_ref'],
             'evidence_bounds':[31,443,938,471],'source_fragments':['天猫积分','购买预计可得599积分'],
             'coordinate_space':'normalized_1000'}
        facts,_=read_offers({},FIXTURE['offer_ocr'],[row],FIXTURE['offer_ref'],FIXTURE)
        self.assertEqual(len(facts['offers']),1)
        self.assertIsNone(facts['offers'][0]['amount_minor'])
        self.assertFalse(facts['candidates'])
        changed={**row,'source_text':row['source_text'].replace('599','5999'),
                 'source_fragments':['天猫积分','购买预计可得5999积分']}
        self.assertFalse(read_offers({},FIXTURE['offer_ocr'],[changed],FIXTURE['offer_ref'],FIXTURE)[0]['offers'])
        changed={**row,'source_fragments':['天猫积分','购买已得599积分']}
        self.assertFalse(read_offers({},FIXTURE['offer_ocr'],[changed],FIXTURE['offer_ref'],FIXTURE)[0]['offers'])

    def test_repairing_one_coupon_keeps_unrelated_gaps_and_valid_facts(self):
        facts={'offers':[{'text':'已享优惠20元','checks':[]}],
               'candidates':[{'source_text':'会员减5元'},{'source_text':'支付减10元'}],
               'issues':[{'text':'会员减5元','reason':'not_visible'},{'text':'支付减10元','reason':'not_visible'}]}
        merge_repair(facts,{'offers':[{'text':'会员减5元','checks':[]}],'issues':[]})
        self.assertEqual(len(facts['offers']),2)
        self.assertEqual(facts['candidates'],[{'source_text':'支付减10元'}])
        self.assertEqual(facts['issues'],[{'text':'支付减10元','reason':'not_visible'}])

    def test_quantity_merged_into_title_is_not_a_capacity_or_a_sibling_quantity(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'cart.png')
            image=Image.new('RGB',(500,1000),'white')
            ImageDraw.Draw(image).ellipse((20,340,44,364),outline=(150,150,150),width=2)
            image.save(path)
            frame={'width':500,'height':1000,'observation_id':'cart','screenshot_path':path}
            title='示例商品 Pro 手机'
            model={'target_found':True,'product_title':title,'configuration':[{'value':'白色512GB'}],
                   'quantity':1,'row_bounds':[10,300,490,470],'quantity_bounds':[]}
            for suffix,accepted in [(' x1',True),(' ×1',True),(' x2',False),(' 512GB',False),(' 1280x720',False)]:
                words=[{'text':title+suffix,'bounds':[100,310,460,340]},
                       {'text':'白色512GB','bounds':[100,360,300,390]},
                       {'text':'x1','bounds':[430,610,460,640]}]
                facts=pages.cart_facts({'targets':[],'height':1000},title,1)
                cart_image.supplement(facts,model,words,frame,title,1)
                self.assertEqual(facts.get('quantity')==1,accepted,suffix)

    def test_resume_after_cart_capture_preserves_add_and_reads_current_cart(self):
        runtime=GuidedShopping();runtime.store=Mock()
        guide={'step':'open_cart','platform':'JD','selected_add_handoff':'handoff','cart_ref':'saved-cart',
               'dispatches':['ADD_SELECTED_SKU:handoff','OPEN_CART'], 'add_evidence':{'dispatch':'sent'}}
        task={'id':'task','context':{'guided':guide},'manual_request':None}
        runtime._guide_restore(task)
        self.assertEqual(guide['step'],'reread_cart')
        self.assertEqual(guide['dispatches'],['ADD_SELECTED_SKU:handoff','OPEN_CART'])


class CancellationTests(unittest.TestCase):
    setUp=model_tests.ModelAdapterTests.setUp
    tearDown=model_tests.ModelAdapterTests.tearDown

    def test_cancelled_socket_is_not_retried_even_after_resume_clears_callback(self):
        from agents import EngineError
        with patch('mobile_host._rpc',side_effect=RuntimeError('SocketException: Canceled')) as rpc:
            with self.assertRaises((RuntimeError,EngineError)):
                self.engine.call('evidence_reviewer',self.task['id'],{'subtask':'verify_cart_quote','input_refs':[]},cancelled=lambda:False)
        self.assertEqual(rpc.call_count,1)
        self.assertFalse(any(e['kind']=='ROLE_TRANSPORT_RETRY' for e in self.store.events(self.task['id'])))
        self.assertIsNone(self.engine._last_error)


class GenerationFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    selected_panel=flow.GuidedFlowTests.selected_panel
    choose=flow.GuidedFlowTests.choose
    wait=flow.GuidedFlowTests.wait
    confirm_review=flow.GuidedFlowTests.confirm_review
    reading=flow.GuidedFlowTests.reading

    def test_saved_offer_read_does_not_revive_when_pause_is_immediately_resumed(self):
        started=threading.Event();release=threading.Event();callbacks=[]
        answer=copy.deepcopy(self.page_reader.return_value)
        def read(role, task_id, request, **kwargs):
            if request.get('subtask')=='READ_OFFERS':
                callbacks.append(kwargs['cancelled'])
                if len(callbacks)==1:
                    started.set();release.wait(3)
            return answer
        self.page_reader.side_effect=read
        try:
            self.selected_panel(after='cart')
            self.assertTrue(started.wait(2))
            self.runtime.control(self.id,{'action':'pause'})
            self.runtime.control(self.id,{'action':'resume'})
            self.assertTrue(callbacks[0]())
        finally:
            release.set()
        self.reading('offers')
        self.assertGreaterEqual(len(callbacks),2)
        self.assertTrue(callbacks[0]())

    def test_cart_quote_is_handed_back_while_item_rows_are_still_being_read(self):
        # The user-owned cart quote comes from its footer; the item-row model read
        # runs in the background instead of holding the phone on the cart.
        invite=self.selected_panel(after='cart')
        self.choose(invite,'add_selected');waiting=self.wait('cart_select');self.reading('offers')
        self.bridge.views['cart']=[flow.node('all','全选',900),flow.node('total','合计：¥280.00',875),flow.node('pay','结算(1)',940)]
        started=threading.Event();release=threading.Event();callbacks=[]
        def read(*args,**kwargs):
            callbacks.append(kwargs['cancelled'])
            if len(callbacks)==1:started.set();release.wait(3)
            return {'data':{'page':{'page_type':'CART','platform':'JD'},'cart':{'visible_items':[]}}}
        self.page_reader.side_effect=read
        self.choose(waiting,'confirm_cart')
        try:
            done=self.wait('result','COMPLETED')
            self.assertEqual(done['result']['quote_status'],'verified')
            self.assertTrue(started.wait(2))
            self.assertFalse(release.is_set())  # The read was still running when the quote was shown.
        finally: release.set()
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertEqual(len(callbacks),1)

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
