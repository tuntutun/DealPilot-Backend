"""Direct cart/detail/offer reads keep saved-image proof; click-locating stays two-stage."""
import copy
import json
import shutil
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
import test_mobile_host as fixture
import guided_pages as pages
from mobile_host import DIRECT_IMAGE_READS


class DirectImageReadTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def screen(self):
        path = self.store.data_dir / 'tasks' / self.task['id'] / 'screen.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (108, 234), 'white').save(path)
        return str(path)

    def saved_frame(self, source, ref):
        directory=self.store.data_dir/'tasks'/self.task['id']
        directory.mkdir(parents=True,exist_ok=True)
        target=directory/('screen-'+ref+'.png')
        shutil.copyfile(source,target)
        with Image.open(target) as image:
            width,height=image.size
        self.store.update_task(self.task['id'],{'context':{'guided':{'step':'cart','platform':'JD'}}})
        return {'screenshot_path':str(target),'observation_id':ref,'width':width,'height':height,
                'package':'com.jingdong.app.mall','targets':[]}

    def assert_direct_receipt(self, frame, result):
        from replay_role import prepare_replay
        self.assertEqual(len(self.requests),1)
        sent=self.requests[0]
        self.assertEqual(sent['response_mode'],'structure')
        self.assertTrue(sent['direct_image_result'])
        start=next(event for event in self.store.events(self.task['id']) if event['kind']=='ROLE_START')
        request_id=start['data']['request_id']
        directory=self.store.data_dir/'tasks'/self.task['id']
        saved=json.loads((directory/('input-'+request_id+'.json')).read_text())
        prompt=(directory/('prompt-'+request_id+'.txt')).read_text()
        self.assertEqual(saved['input'],sent['input'])
        self.assertEqual(saved['input']['runtime_contract']['phase'],'structure_result')
        for record in (saved,start['data']):
            self.assertTrue(record['direct_image_result'])
            self.assertEqual(record['response_mode'],'structure')
        self.assertEqual(json.loads(prompt.split('\n',1)[1]),saved)
        self.assertEqual(json.loads((directory/('answer-'+request_id+'.json')).read_text()),result)
        self.assertFalse((directory/('collected-'+request_id+'.json')).exists())
        self.assertEqual(prepare_replay(self.store,self.task['id'],request_id)[1],[frame['screenshot_path']])

    def test_actual_cart_rows_survive_one_call_then_independent_pixel_and_ocr_checks(self):
        from test_cart_jd_063 import EVIDENCE,FIXTURES,crop
        import guided_user_cart as basket
        recorded=copy.deepcopy(EVIDENCE['one'])
        frame=self.saved_frame(FIXTURES/'one-rows.png',recorded['ref'])
        answer=recorded['answer']
        answer.update(status='PARTIAL',summary='购物车原图已读取，部分规格未显示',missing_fields=[],conflicts=[])
        answer['data']['page'].update(page_loaded=True,search_query=None,search_scope='UNKNOWN',
            overlays=[],selected_product_visible=True,description='当前购物车',landmarks=[])
        answer['evidence_refs']=['[ref_1]']
        self.responses=[answer]
        runtime=Mock();runtime.engine=self.engine
        runtime._frame_words.return_value=recorded['records'];runtime.text_reader.read_crop.side_effect=crop
        original=Path(frame['screenshot_path']).read_bytes()
        facts=basket.read(runtime,self.task['id'],{'platform':'JD','user_cart_ack':'confirmed'},frame,lambda:True)
        result=next(event['data']['output'] for event in self.store.events(self.task['id']) if event['kind']=='ROLE_END')
        self.assert_direct_receipt(frame,result)
        self.assertEqual(facts['basket_total_minor'],1099500)
        self.assertEqual(facts['selected_count'],1)
        self.assertEqual(len(facts['selected_items']),1)
        self.assertNotIn('Pro S',facts['selected_items'][0]['title'])
        self.assertIsNone(facts['selected_items'][0]['spec'])  # Model's unshown SKU is not proof.
        self.assertFalse(facts['item_details_complete'])
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(result['evidence_refs'],[recorded['ref']])
        self.assertEqual(Path(frame['screenshot_path']).read_bytes(),original)

    def test_actual_offer_image_single_call_preserves_terms_and_rejects_invented_eligibility(self):
        from guided_offer_proof import read_offers
        fixture_dir=Path(__file__).parent/'fixtures/jd-native-viewer-064'
        records=json.loads((fixture_dir/'panel.json').read_text())['records']
        frame=self.saved_frame(fixture_dir/'available.png','c'*32)
        terms='享国家消费贴息优惠,白条24期息费5折,最高省息费31.44元'
        offer={'label':'白条24期息费5折','type':'PAYMENT','kind':'PAYMENT',
            'amount_minor':None,'threshold_minor':None,'percent_off':50,'scope':'PLATFORM',
            'state':'UNKNOWN','stacking':'UNKNOWN','condition':terms,'applied':'CONDITIONAL',
            'source_text':terms,'evidence_ref':'[ref_1]','evidence_bounds':[40,314,960,398],
            'source_fragments':['国家贴息','5折','享国家消费贴息优惠,白条24期',
                                '息费5折,最高省息费31.44元','白条购买'],
            'coordinate_space':'normalized_1000'}
        answer={'status':'SUCCESS','summary':'已读取白条息费优惠条件','missing_fields':[],
            'conflicts':[],'evidence_refs':['[ref_1]'],'data':{
            'page':{'platform':'JD','page_type':'OFFER_PANEL','page_loaded':True,'overlays':[]},
            'discount':{'offers':[offer],'cart_threshold_notes':[],'summary':'白条息费优惠，非本单现金立减',
                'unknowns':[],'display_price':{'amount_minor':None,'label':None,'evidence_bounds':[],
                    'source_fragments':[],'coordinate_space':'normalized_1000'}}}}
        self.responses=[answer]
        result=self.engine.call('page_info',self.task['id'],{'subtask':'READ_OFFERS','platform':'JD',
            'input_refs':[frame['observation_id']],'image_dimensions':{'width':1280,'height':2772}},
            images=[frame['screenshot_path']])
        self.assert_direct_receipt(frame,result)
        offers=result['data']['discount']['offers']
        facts,_=read_offers({},records,offers,frame['observation_id'],frame)
        verified=[row for row in facts['offers'] if row['kind']=='PAYMENT' and row['verification']=='image_verified']
        self.assertEqual(len(verified),1)
        self.assertEqual(verified[0]['condition'],terms)
        self.assertEqual(verified[0]['benefit_basis'],'financing_fee')
        self.assertIsNone(verified[0]['amount_minor'])
        invented=copy.deepcopy(offers)
        invented[0]['source_fragments'].append('仅88VIP会员可享')
        rejected,_=read_offers({},records,invented,frame['observation_id'],frame)
        self.assertFalse([row for row in rejected['offers'] if row['kind']=='PAYMENT' and row['verification']=='image_verified'])

    def read(self, subtask, guided=True):
        if guided:
            self.store.update_task(self.task['id'], {'context': {'guided': {'step': 'detail', 'platform': 'TAOBAO_FAMILY'}}})
        # An unusable answer each time: the request shape is what is under test,
        # including the repair attempts that follow a rejected answer.
        self.responses = [{}, {}, {}]
        with self.assertRaises(RuntimeError):
            self.engine.call('page_info', self.task['id'], {
                'subtask': subtask, 'platform': 'TAOBAO_FAMILY', 'input_refs': ['frame'],
                'product': {'title': '小米18 Pro'}}, images=[self.screen()])
        return self.requests

    def test_page_reads_are_one_strict_call_with_the_image_including_repairs(self):
        for subtask in sorted(s for _, s in DIRECT_IMAGE_READS):
            with self.subTest(subtask=subtask):
                self.requests.clear()
                sent = self.read(subtask)
                self.assertTrue(sent)
                for payload in sent:
                    self.assertEqual(payload['response_mode'], 'structure')
                    self.assertTrue(payload['direct_image_result'])
                    self.assertEqual(len(payload['images']), 1)
                    self.assertNotIn('collection_checklist', payload['input'])
                    self.assertNotIn('collected_observation', payload['input'])
                    self.assertEqual(payload['input']['runtime_contract']['phase'], 'structure_result')

    def test_readonly_transition_uses_current_and_previous_images_with_its_own_schema(self):
        from test_offer_semantic_071 import answer
        self.store.update_task(self.task['id'],{'context':{'guided':{'step':'read_offers','platform':'JD'}}})
        current=self.screen();previous=str(Path(current).with_name('previous.png'))
        Image.new('RGB',(108,234),'black').save(previous)
        response=answer('[ref_1]',verification={'before_ref':'[ref_2]','purpose':'EXPAND_DETAILS',
            'result':'ACHIEVED','reason':'当前图的明细展开，前图处于折叠状态'})
        response.update(summary='展开效果待执行层核对',missing_fields=[])
        self.responses=[response]
        result=self.engine.call('page_info',self.task['id'],{'subtask':'READONLY_OFFER_BROWSE',
            'platform':'JD','mode':'VERIFY_TRANSITION','frame_ref':'current',
            'input_refs':['current','previous'],'image_roles':[
                {'ref':'current','role':'current_offer_page','coordinates_apply':True},
                {'ref':'previous','role':'previous_offer_page','coordinates_apply':False}]},
            images=[current,previous])
        self.assertEqual(len(self.requests),1)
        request=self.requests[0]
        self.assertTrue(request['direct_image_result'])
        self.assertEqual(request['response_mode'],'structure')
        self.assertEqual(len(request['images']),2)
        self.assertEqual(request['input']['image_roles'][1]['coordinates_apply'],False)
        self.assertIn('readonly_offer_browse',request['input']['runtime_contract'])
        data_schema=request['schema']['properties']['data']['properties']
        self.assertIn('verification',data_schema)
        self.assertNotIn('discount',data_schema)
        self.assertNotIn('enum',data_schema['offer_regions']['items']['properties']['label'])
        self.assertNotIn('enum',request['schema']['properties']['summary'])
        self.assertIn(None,data_schema['verification']['properties']['before_ref']['enum'])
        self.assertEqual(result['data']['frame_ref'],'current')
        self.assertEqual(result['data']['verification']['before_ref'],'previous')

    def test_detail_identity_and_click_locating_and_unguided_reads(self):
        page={'platform':'TAOBAO_FAMILY','page_type':'PRODUCT_DETAIL','page_loaded':True,
            'search_query':None,'search_scope':'UNKNOWN','overlays':[],
            'selected_product_visible':True,'description':'商品详情','landmarks':[]}
        identity={'page':page,'details':{'product_title':'小米18 Pro','shop':None,
            'configuration':[],'identity_supported':True},'identity_bounds':[]}
        discount={'page':page,'discount':{'offers':[],'cart_threshold_notes':[],
            'need_open_panel':False,'panel_x':None,'panel_y':None,'return_required':False,
            'summary':'当前未显示完整优惠条款','unknowns':['优惠条款']},'footer_bounds':[]}
        selected={'frame_ref':'frame','screen_kind':'OTHER','action':None,'selected_summary':None,
            'quantity':None,'safe_to_tap':False,'reason':'未观察到可执行的加购按钮'}
        cart={'page':{**page,'page_type':'CART','selected_product_visible':False},
            'cart':{'target_found':False,'product_title':None,'shop':None,'configuration':[],
                'quantity':None,'total_minor':None,'total_text':None,'price_label':None,
                'selected_target_only':False,'selected_count':None,'condition_flags':[],
                'target_x':None,'target_y':None}}
        original_request=self.engine.bridge.request
        for subtask,guided in (('DETAIL_OFFER_ENTRY',True),('LOCATE_SELECTED_ADD_ACTION',True),
                               ('CART_FACTS',False)):
            with self.subTest(subtask=subtask):
                self.requests.clear()
                context={'guided':{'step':'detail','platform':'TAOBAO_FAMILY'}} if guided else {}
                self.store.update_task(self.task['id'],{'context':context})
                # Force the normal CI ordering: both parallel detail readers
                # collect before either structures. Array adjacency is not a chain.
                barrier=None
                collection='本张原图：小米18 Pro；未显示店铺、规格、优惠条款或加购按钮；位置未知。'
                def respond(method,payload):
                    if method!='model':return original_request(method,payload)
                    request=json.loads(payload)
                    self.requests.append(request)
                    if request['response_mode']=='collect':
                        if barrier:barrier.wait(timeout=5)
                        return json.dumps({'ok':True,'content':collection})
                    data=({'identity':identity,'discount':discount}[request['section']]
                          if subtask=='DETAIL_OFFER_ENTRY' else selected if subtask=='LOCATE_SELECTED_ADD_ACTION' else cart)
                    return json.dumps({'ok':True,'content':json.dumps({'status':'PARTIAL',
                        'summary':'已记录当前图可见内容','data':data,'evidence_refs':['frame'],
                        'missing_fields':['部分信息未显示'],'conflicts':[]})})
                with patch.object(self.engine.bridge,'request',side_effect=respond):
                    result=self.engine.call('page_info',self.task['id'],{'subtask':subtask,
                        'platform':'TAOBAO_FAMILY','input_refs':['frame'],
                        'product':{'title':'小米18 Pro'}},images=[self.screen()])
                self.assertEqual(result['status'],'PARTIAL')
                chains={}
                for request in self.requests:
                    chains.setdefault(request['request_id'],[]).append(request)
                if subtask=='DETAIL_OFFER_ENTRY':
                    # Both parallel detail readers answer from the image in one strict call.
                    self.assertEqual(len(chains),2)
                    self.assertEqual({chain[0]['section'] for chain in chains.values()},{'identity','discount'})
                    for chain in chains.values():
                        self.assertEqual(len(chain),1)
                        self.assertEqual(chain[0]['response_mode'],'structure')
                        self.assertTrue(chain[0]['direct_image_result'])
                        self.assertEqual(len(chain[0]['images']),1)
                        self.assertNotIn('collected_observation',chain[0]['input'])
                    continue
                for request in self.requests:
                    self.assertNotIn('direct_image_result',request)
                self.assertEqual(len(chains),1)
                for chain in chains.values():
                    self.assertEqual([r['response_mode'] for r in chain],['collect','structure'])
                    self.assertEqual(len(chain[0]['images']),1)
                    self.assertEqual(chain[1]['images'],[])
                    self.assertEqual(chain[1]['input']['collected_observation'],collection)

    def test_brand_prefix_is_not_removed_without_separate_badge_evidence(self):
        self.assertFalse(pages.matches_title('天猫精灵智能音箱旗舰版','精灵智能音箱旗舰版'))
        self.assertFalse(pages.matches_title('小米18Pro手机','京东自营小米18Pro手机'))
        self.assertFalse(pages.matches_title('小米18Pro手机','华为Mate80 Pro手机'))
        self.assertTrue(pages.matches_title('天猫精灵智能音箱旗舰版','天猫精灵 智能音箱旗舰版'))
        self.assertTrue(pages.matches_title('小米18Pro手机','小米18 Pro手机新品'))
        # A badge read as a separate word before the title is not part of the name.
        self.assertTrue(pages.matches_title('小米18Pro手机新品徕卡','天猫 小米18Pro手机新品徕卡'))
        self.assertTrue(pages.matches_title('京东自营 小米18Pro手机','小米18Pro手机'))
        self.assertFalse(pages.matches_title('天猫 华为Mate80 Pro手机','小米18Pro手机'))


if __name__ == '__main__':
    unittest.main()
