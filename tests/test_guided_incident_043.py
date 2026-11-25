"""Regression cases derived from the 2026-11-20 incident; no live execution claims."""
import json
import unittest
from pathlib import Path
from unittest.mock import patch
import test_guided_shopping as flow
import test_mobile_host as model
from guided_offer_proof import read_offers, display_price
from mobile_host import _rpc, AndroidTextReader


class OfferIncidentTests(unittest.TestCase):
    def rows(self):
        # Manual transcription of the saved offer card, not a saved ML Kit output.
        return [{'text': text, 'bounds': bounds} for text, bounds in [
            ('¥71', [160,1690,260,1760]), ('无使用门槛', [110,1760,310,1810]),
            ('超级立减71元', [380,1690,680,1750]), ('单件可用，限时优惠', [380,1760,800,1810]),
            ('已享优惠', [1080,1650,1240,1700]),
            ('¥6999', [470,660,800,760]), ('店铺优惠后', [530,800,750,850])]]

    def offer(self):
        return {'label':'超级立减71元', 'source_text':'¥71 无使用门槛 超级立减71元 单件可用，限时优惠',
                'amount_minor':7100, 'threshold_minor':0, 'kind':'DIRECT_DISCOUNT', 'scope':'ITEM',
                'state':'AUTO_APPLIED', 'evidence_ref':'frame', 'evidence_bounds':[40,1640,1250,1840],
                'source_fragments':['¥71','无使用门槛','超级立减71元','单件可用，限时优惠','已享优惠']}

    def test_split_card_keeps_amount_condition_and_applied_state(self):
        facts,_=read_offers({},self.rows(),[self.offer()],'frame')
        offer=facts['offers'][0]
        self.assertEqual((offer['amount_minor'],offer['threshold_minor'],offer['application']),(7100,0,'applied'))
        self.assertEqual(offer['scope'],'ITEM')
        self.assertFalse(facts['issues'])

    def test_other_region_numbers_or_claims_cannot_support_a_coupon(self):
        row=self.offer();row['source_fragments'].append('¥6999')
        self.assertFalse(read_offers({},self.rows(),[row],'frame')[0]['offers'])
        row=self.offer();row['amount_minor']=699900
        accepted=read_offers({},self.rows(),[row],'frame')[0]['offers'][0]
        self.assertIsNone(accepted['amount_minor'])

    def test_detail_price_is_not_a_cart_quote_and_multiple_prices_are_rejected(self):
        row={'amount_minor':699900,'label':'店铺优惠后','evidence_bounds':[460,650,810,860],
             'source_fragments':['¥6999','店铺优惠后']}
        price=display_price(row,self.rows(),'frame')
        self.assertFalse(price['cart_verified'])
        self.assertEqual(price['amount_minor'],699900)
        row['source_fragments'].append('¥71');row['evidence_bounds']=[0,0,1280,2000]
        self.assertIsNone(display_price(row,self.rows(),'frame'))

    def test_empty_ocr_is_not_reported_as_a_visible_fact_conflict(self):
        facts,_=read_offers({},[],[self.offer()],'frame')
        self.assertEqual(facts['issues'][0]['reason'],'image_text_unavailable')


class ReceiptTests(unittest.TestCase):
    def test_selected_add_preserves_native_rejection(self):
        class Bridge:
            def request(self, *args):
                return json.dumps({'ok':False,'sent':False,'error':'selection_image_changed'})
        self.assertEqual(_rpc(Bridge(),'add_selected_sku')['sent'],False)
        self.assertEqual(_rpc(Bridge(),'add_selected_sku')['error'],'selection_image_changed')

    def test_ocr_failure_is_saved_with_its_reason(self):
        import tempfile
        class Bridge:
            def request(self,*args): raise RuntimeError('recognizer unavailable')
        with tempfile.TemporaryDirectory() as d:
            ref='a'*32;image=Path(d)/('screen-'+ref+'.png');image.write_bytes(b'fixture')
            result=AndroidTextReader(Bridge()).read({'screenshot_path':str(image),'observation_id':ref})
            saved=json.loads((Path(d)/('ocr-'+ref+'.json')).read_text())
            self.assertFalse(result['ok']);self.assertIn('recognizer unavailable',saved['detail'])


class RecoveryTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    confirm_review = flow.GuidedFlowTests.confirm_review
    selected_panel = flow.GuidedFlowTests.selected_panel
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    reading = flow.GuidedFlowTests.reading
    def test_native_add_refusal_is_retried_with_fresh_selection_and_never_reported_sent(self):
        invite=self.selected_panel(after='cart')
        original=self.bridge.request;count=0
        def request(method,payload):
            nonlocal count
            if method=='add_selected_sku':
                count+=1
                if count==1:return json.dumps({'ok':False,'sent':False,'error':'selection_image_changed'})
            return original(method,payload)
        self.bridge.request=request
        self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual(count,2)
        actions=[e['data'] for e in self.store.events(self.id) if e['kind']=='GUIDED_ACTION' and e['data']['intent']=='ADD_SELECTED_SKU']
        self.assertIs(actions[0]['sent'],False)
        self.assertEqual(done['result']['quote_status'],'verified')

    def test_cart_refusal_recovers_automatically_without_readding(self):
        invite=self.selected_panel(after='detail');original=self.bridge.request;count=0
        def request(method,payload):
            nonlocal count
            if method=='execute' and json.loads(payload).get('args',{}).get('native_intent')=='OPEN_CART':
                count+=1
                if count==1:return json.dumps({'ok':False,'sent':False,'error':'target_changed'})
            return original(method,payload)
        self.bridge.request=request
        self.choose(invite,'add_selected');self.wait('result','COMPLETED')
        self.assertEqual(count,2);self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_finish_without_quote_has_separate_business_outcome(self):
        self.task('JD','https://item.jd.com/123456.html');invite=self.wait('add')
        self.choose(invite,'finish');done=self.wait('result','COMPLETED')
        self.assertEqual(done['result']['quote_status'],'incomplete')


class JsonTransportTests(unittest.TestCase):
    setUp = model.ModelAdapterTests.setUp
    tearDown = model.ModelAdapterTests.tearDown
    def test_guided_contract_is_json_and_not_in_system_prompt(self):
        self.store.update_task(self.task['id'],{'context':{'guided':{'step':'open_cart'}}})
        self.responses=[self.answer]
        self.engine.call('evidence_reviewer',self.task['id'],
                         {'subtask':'verify_user_selection_in_cart','input_refs':['original-frame']})
        request=self.requests[-1]
        self.assertEqual(request['instructions'],'你是 DealPilot 的业务处理角色。完成本次结构化任务。')
        self.assertEqual(request['input']['runtime_contract']['selection']['semantic_verification_stage'],'cart')
        self.assertFalse(request['input']['runtime_contract']['permissions']['model_executes_actions'])

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
