import copy
import json
import unittest

import test_guided_shopping as flow
import test_mobile_host as host
from guided_selected_action import native_candidate, collection_supports
from unittest.mock import patch


def model_answer(ref='frame', label='放入购物袋'):
    return {'status':'SUCCESS', 'data':{'frame_ref':ref, 'screen_kind':'SKU_SELECTION',
        'action':{'purpose':'ADD_TO_CART', 'label':label, 'bounds':[200,900,800,960],
                  'coordinate_space':'normalized_1000', 'operation':'add'},
        'selected_summary':'已选择的定制组合', 'quantity':None, 'safe_to_tap':True, 'reason':'当前规格底部加购操作'}}


class ModelSelectedActionTests(unittest.TestCase):
    def test_converts_only_this_frame_and_rejects_purchase_ambiguous_and_nonbottom_actions(self):
        frame={'observation_id':'frame','width':1280,'height':2772}
        candidate=native_candidate(model_answer(),frame)
        self.assertEqual(candidate['action']['bounds'],[256,2494,1024,2662])
        for label in ['立即购买','去结算','领券加入购物车','确认支付']:
            self.assertIsNone(native_candidate(model_answer(label=label),frame))
        self.assertIsNone(native_candidate(model_answer('old-frame'),frame))
        for key,value in [('safe_to_tap',False),('screen_kind','OTHER'),('action',None)]:
            answer=model_answer();answer['data'][key]=value
            self.assertIsNone(native_candidate(answer,frame))
        for key,value in [('purpose','CONFIRM_SELECTED_SKU'),('bounds',[200,200,800,260]),
                          ('bounds',[200.0,900,800,960]),('coordinate_space','native_pixels')]:
            answer=model_answer();answer['data']['action'][key]=value
            self.assertIsNone(native_candidate(answer,frame))

    def fixture(self, answer_factory):
        fixture=flow.GuidedFlowTests('runTest');fixture.setUp()
        self.addCleanup(fixture.tearDown)
        invite=fixture.selected_panel(after='cart')
        fixture.bridge.views['chosen']=[]
        fixture.bridge.metadata['chosen']={}
        calls=[];bindings=[]
        previous=fixture.engine.call.side_effect
        def call(role, task, request, **kwargs):
            if request.get('subtask')=='LOCATE_SELECTED_ADD_ACTION':
                calls.append((request,kwargs))
                return answer_factory(request['frame_ref'])
            return previous(role,task,request,**kwargs)
        fixture.engine.call.side_effect=call
        prior_request=fixture.bridge.request
        def request(method,payload):
            if method=='bind_selected_sku':
                data=json.loads(payload);bindings.append(data)
                action=data['candidate']['action']
                return json.dumps({'ok':True,'selectedSkuAdd':{'targetRef':'visual:selected-add','visual':True,
                    'modelLocated':True,'text':action['label'],'bounds':action['bounds'],'operation':action['operation']}})
            return prior_request(method,payload)
        fixture.bridge.request=request
        return fixture,invite,calls,bindings

    def test_real_workflow_calls_model_for_opaque_nonstandard_sku_and_then_adds_once(self):
        fixture,invite,calls,bindings=self.fixture(model_answer)
        fixture.choose(invite,'add_selected')
        task=fixture.wait('result','COMPLETED')
        self.assertEqual(len(calls),1)
        self.assertEqual(len(bindings),1)
        request,options=calls[0]
        self.assertEqual(len(options['images']),1)
        self.assertIn('screen-'+request['frame_ref'],options['images'][0])
        self.assertEqual(bindings[0]['candidate']['action']['bounds'],[100,900,400,960])
        self.assertEqual(bindings[0]['handoff'],task['context']['guided']['selected_add_handoff'])
        self.assertEqual(fixture.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertEqual(task['context']['guided']['selected_transitions'][0]['operation'],'add')

    def test_unknown_or_purchase_model_answer_never_binds_or_clicks(self):
        fixture,invite,calls,bindings=self.fixture(lambda ref:model_answer(ref,'立即购买'))
        fixture.choose(invite,'add_selected')
        fixture.wait('add_selected','ERROR')
        self.assertEqual(len(calls),1)
        self.assertEqual(bindings,[])
        self.assertNotIn('ADD_SELECTED_SKU',fixture.bridge.operations)

    def test_partial_cart_amount_still_collects_offers_before_waiting(self):
        fixture=flow.GuidedFlowTests('runTest');fixture.setUp();self.addCleanup(fixture.tearDown)
        invitation=fixture.selected_panel(after='missing_total')
        fixture.choose(invitation,'add_selected')
        cart=fixture.wait('cart_select')
        with patch('guided_shopping.OfferScan') as scan:
            fixture.choose(cart,'confirm_cart')
            waiting=fixture.wait('cart_select')
            self.assertEqual(waiting['manual_request']['title'],'待结算合计尚未读全')
            scan.return_value.cart.assert_called_once()
            guide=waiting['context']['guided']
            self.assertEqual(scan.call_args.kwargs['scope'],'cart:'+guide['cart_frame_ref'])
            self.assertTrue(guide['quote_pending'])

    def model_engine(self, collected, reply):
        fixture=host.ModelAdapterTests('runTest');fixture.setUp();self.addCleanup(fixture.tearDown)
        fixture.store.update_task(fixture.task['id'],{'context':{'guided':{'platform':'TAOBAO_FAMILY'}}})
        image=flow.Path(fixture.temp.name)/'selection.png'
        host.Image.new('RGB',(1280,2772),'white').save(image)
        reply.update(summary='已定位底部操作',evidence_refs=['[ref_1]'],missing_fields=[],conflicts=[])
        fixture.responses=[copy.deepcopy(reply) for _ in range(3)]
        original=fixture.engine.bridge.request
        def request(method,payload):
            value=json.loads(payload)
            if method=='model' and value.get('response_mode')=='collect':
                fixture.requests.append(value)
                return json.dumps({'ok':True,'content':collected})
            return original(method,payload)
        fixture.engine.bridge.request=request
        return fixture,image

    def test_mobile_model_engine_keeps_collection_label_box_units_and_frame_bound(self):
        fixture,image=self.model_engine('动作原文：放入购物袋；矩形[200,900,800,960]（normalized_1000）',model_answer('[ref_1]'))
        answer=fixture.engine.call('page_info',fixture.task['id'],{
            'subtask':'LOCATE_SELECTED_ADD_ACTION','platform':'TAOBAO_FAMILY','input_refs':['frame'],
            'image_dimensions':{'width':1280,'height':2772}},images=[str(image)])
        self.assertEqual(answer['data']['frame_ref'],'frame')
        self.assertEqual(answer['evidence_refs'],['frame'])
        self.assertEqual(len(fixture.requests),2)
        self.assertEqual(fixture.requests[0]['response_mode'],'collect')
        self.assertEqual(fixture.requests[1]['response_mode'],'structure')
        positions=fixture.requests[0]['input']['collection_checklist']['position_format']
        self.assertIn('normalized_1000',json.dumps(positions,ensure_ascii=False))
        self.assertEqual(native_candidate(answer,{'observation_id':'frame','width':1280,'height':2772})['action']['bounds'],[256,2494,1024,2662])

    def test_mobile_model_engine_rejects_relabelled_purchase_even_with_same_box(self):
        fixture,image=self.model_engine('动作原文：立即购买；矩形[200,900,800,960]（normalized_1000）',model_answer('[ref_1]'))
        from agents import EngineError
        with self.assertRaisesRegex(EngineError,'同一条采集记录'):
            fixture.engine.call('page_info',fixture.task['id'],{
                'subtask':'LOCATE_SELECTED_ADD_ACTION','platform':'TAOBAO_FAMILY','input_refs':['frame']},images=[str(image)])
        self.assertEqual(len([r for r in fixture.requests if r['response_mode']=='collect']),1)
        self.assertFalse(collection_supports(model_answer()['data']['action'],
            '动作原文：放入购物袋；矩形[10,900,100,960]\n动作原文：立即购买；矩形[200,900,800,960]'))
        self.assertFalse(collection_supports(model_answer()['data']['action'],
            '动作原文：立即购买；矩形[200,900,800,960]\n动作原文：放入购物袋；矩形[200,900,800,960]'))
        self.assertFalse(collection_supports(model_answer()['data']['action'],
            '动作原文：放入购物袋；矩形[200,900,800,960]\n动作原文：立即购买；矩形[200,900,800,960]'))
        for actual in ['取消加购','不是加购','加购后立即购买']:
            self.assertFalse(collection_supports(model_answer(label='加购')['data']['action'],
                '动作原文：'+actual+'；矩形[200,900,800,960]'))


def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False


if __name__=='__main__':
    unittest.main()
