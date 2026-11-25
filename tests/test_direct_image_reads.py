"""Direct cart/offer reads keep saved-image proof; detail identity stays two-stage."""
import copy
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import Mock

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

    def test_detail_identity_click_locating_and_unguided_reads_still_collect_first(self):
        for subtask in ('DETAIL_OFFER_ENTRY','LOCATE_SELECTED_ADD_ACTION'):
            self.requests.clear()
            sent = self.read(subtask)
            self.assertEqual(sent[0]['response_mode'], 'collect')
            self.assertNotIn('direct_image_result', sent[0])
            self.assertEqual(sent[1]['response_mode'],'structure')
            self.assertEqual(sent[1]['images'], [])
        self.requests.clear()
        self.store.update_task(self.task['id'], {'context': {}})
        sent = self.read('CART_FACTS', guided=False)
        self.assertEqual(sent[0]['response_mode'], 'collect')
        self.assertNotIn('direct_image_result', sent[0])

    def test_brand_prefix_is_not_removed_without_separate_badge_evidence(self):
        self.assertFalse(pages.matches_title('天猫精灵智能音箱旗舰版','精灵智能音箱旗舰版'))
        self.assertFalse(pages.matches_title('小米18Pro手机','京东自营小米18Pro手机'))
        self.assertFalse(pages.matches_title('小米18Pro手机','华为Mate80 Pro手机'))
        self.assertTrue(pages.matches_title('天猫精灵智能音箱旗舰版','天猫精灵 智能音箱旗舰版'))
        self.assertTrue(pages.matches_title('小米18Pro手机','小米18 Pro手机新品'))


if __name__ == '__main__':
    unittest.main()
