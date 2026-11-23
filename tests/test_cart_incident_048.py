"""Replay actual 0.5.48 cart geometry; never treat fixture prices as verified quotes."""
import copy
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock

import test_guided_shopping as flow
import guided_cart_image as cart_image
import guided_pages as pages
from guided_shopping import GuidedShopping
from mobile_host import AndroidTextReader, _visual_evidence_contract
from dealpilot_algorithm.guided_contract import schema_for_guided
from PIL import Image, ImageDraw

FIXTURES=Path(__file__).parent/'fixtures'
INCIDENT=json.loads((FIXTURES/'taobao-cart-048.json').read_text())


class CartIncidentTests(unittest.TestCase):
    def setUp(self):
        self.frame={**INCIDENT['image_dimensions'],'observation_id':'incident',
                    'screenshot_path':str(FIXTURES/'taobao-cart-048.png')}
        self.facts=pages.cart_facts({'targets':[],'height':2772},INCIDENT['title'],1)
        self.crop=Mock(return_value=[{'text':'×1','bounds':[1170,590,1215,632]}])

    def read(self, model, words=None):
        return cart_image.supplement(self.facts,model,INCIDENT['words'] if words is None else words,
            self.frame,INCIDENT['title'],1,read_crop=self.crop)

    def test_all_three_failed_outputs_rebind_to_the_item_not_shop_checkbox(self):
        for model in INCIDENT['models']:
            with self.subTest(model=model):
                self.setUp()
                self.assertEqual(self.read(model)['reason'],'supported')
                self.assertEqual(self.facts['quantity'],1)
                self.assertEqual(self.facts['checkbox_bounds'],[53,688,125,760])
                self.assertIsNone(self.facts['selected_count'])  # Bare 结算 is not fabricated as zero.
                self.assertIsNone(self.facts['target_total_minor'])
                self.facts.update(selection_review_required=True,selection_image_supported=False)
                pages.bind_selected_price(self.facts)
                self.assertIsNone(cart_image.selection_action(self.facts,self.frame))
                self.facts['selection_image_supported']=True
                pages.bind_selected_price(self.facts)
                action=cart_image.selection_action(self.facts,self.frame)
                self.assertEqual((action['x'],action['y']),(89,724))
                self.assertIsNone(self.facts['target_total_minor'])

    def test_explicit_coordinate_unit_is_enforced_not_guessed(self):
        model={**INCIDENT['models'][0],'coordinate_space':'pixels'}
        self.assertEqual(self.read(model)['reason'],'row_geometry_unsupported')
        model['coordinate_space']='normalized_1000'
        self.assertEqual(self.read(model)['reason'],'supported')

    def test_missing_or_different_quantity_and_other_row_evidence_cannot_authorize_a_click(self):
        for records in ([],[{'text':'×2','bounds':[1170,590,1215,632]}],
                        [{'text':'×1','bounds':[1170,1440,1215,1475]}]):
            self.setUp(); self.crop.return_value=records
            self.assertEqual(self.read(INCIDENT['models'][0])['reason'],'quantity_ocr_unsupported')
            self.assertIsNone(cart_image.selection_action(self.facts,self.frame))

    def test_duplicate_matching_rows_and_wrong_spec_are_rejected(self):
        title=next(r for r in INCIDENT['words'] if pages.cart_name_matches(INCIDENT['title'],r['text']))
        words=INCIDENT['words']+[dict(title,bounds=[492,960,1077,1002])]
        self.assertEqual(self.read(INCIDENT['models'][0],words)['reason'],'row_geometry_unsupported')
        model=copy.deepcopy(INCIDENT['models'][0]);model['configuration']=[{'value':'12GB+512GB'}]
        self.assertEqual(self.read(model)['reason'],'row_geometry_unsupported')

    def test_two_checkboxes_in_one_candidate_row_cannot_authorize_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            with Image.open(self.frame['screenshot_path']) as im:
                ImageDraw.Draw(im).ellipse((55,795,123,863),outline=(180,180,180),width=5)
                path=Path(tmp)/'ambiguous.png';im.save(path)
            self.frame['screenshot_path']=str(path)
            self.assertEqual(self.read(INCIDENT['models'][0])['reason'],'item_checkbox_ambiguous')

    def test_coordinate_units_travel_in_schema_and_structured_request(self):
        data,schema,_=_visual_evidence_contract({'subtask':'CART_FACTS','runtime_contract':{'version':'test'},
            'image_dimensions':INCIDENT['image_dimensions']},schema_for_guided('page_info','CART_FACTS'))
        cart=schema['properties']['data']['properties']['cart']
        self.assertIn('coordinate_space',cart['required'])
        self.assertEqual(cart['properties']['coordinate_space']['enum'],['normalized_1000'])
        self.assertEqual(cart['properties']['row_bounds']['items']['maximum'],1000)
        self.assertEqual(data['cart_geometry']['image_dimensions'],INCIDENT['image_dimensions'])

    def test_crop_ocr_maps_back_to_original_frame_and_keeps_artifact(self):
        bridge=Mock();bridge.request.return_value=json.dumps({'ok':True,'records':[{'text':'×1','bounds':[20,30,80,90]}]})
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'screen.png';Image.new('RGB',(500,1000),'white').save(path)
            frame={'screenshot_path':str(path),'observation_id':'a'*32,'width':500,'height':1000}
            reader=AndroidTextReader(bridge)
            records=reader.read_crop(frame,[300,300,500,500])
            self.assertEqual(records[0]['bounds'],[310,315,340,345])
            self.assertEqual(records[0]['source_frame_ref'],'a'*32)
            self.assertTrue(list(Path(tmp).glob('ocr-*.json')))
            self.assertEqual(reader.read_crop(frame,[300,300,500,500]),records)
            self.assertEqual(bridge.request.call_count,1)


class ResumeTests(unittest.TestCase):
    def test_repeated_restore_renews_navigation_and_picture_scope_but_preserves_add(self):
        runtime=GuidedShopping();runtime.store=Mock()
        task={'id':'t','context':{'guided':{'step':'open_cart','platform':'JD','selected_add_handoff':'original',
            'command_id':'original','dispatches':['ADD_SELECTED_SKU:original:step1:1','RESUME_SHOP:original'],
            'add_evidence':{'dispatch':'sent'},'pictures':{'old':'old-frame'}}},'manual_request':None}
        guide=task['context']['guided']
        runtime._guide_restore(task);first=guide['resume_attempt_id']
        runtime._guide_restore(task)
        self.assertNotEqual(first,guide['resume_attempt_id'])
        self.assertEqual(guide['selected_add_handoff'],'original')
        self.assertEqual(guide['step'],'open_cart')
        self.assertIn('ADD_SELECTED_SKU:original:step1:1',guide['dispatches'])


class CartFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    selected_panel=flow.GuidedFlowTests.selected_panel
    choose=flow.GuidedFlowTests.choose
    wait=flow.GuidedFlowTests.wait
    confirm_review=flow.GuidedFlowTests.confirm_review
    reading=flow.GuidedFlowTests.reading

    def test_two_app_resumes_take_fresh_cart_frames_without_repeating_add(self):
        invite=self.selected_panel(after='missing_total')
        self.choose(invite,'add_selected');self.wait('open_cart','ERROR')
        captured=self.bridge.pictures.count('missing_total')
        self.bridge.routes['app','RESUME_SHOP']='missing_total'
        for _ in range(2):
            self.bridge.page='app'
            self.runtime.control(self.id,{'action':'resume'})
            self.wait('open_cart','ERROR')
            current=self.bridge.pictures.count('missing_total')
            self.assertGreater(current,captured);captured=current
        self.assertEqual(self.bridge.operations.count('RESUME_SHOP'),2)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_incident_row_with_bare_checkout_selects_then_reads_fresh_selected_total(self):
        invite=self.selected_panel(after='opaque',spec='星河蓝;12GB+256GB')
        task=self.store.get_task(self.id);task['context']['guided']['title']=INCIDENT['title']
        self.store.update_task(self.id,{'context':task['context']})
        for page in ('opaque','opaque_selected'):
            self.bridge.views[page]=[]
            self.bridge.metadata[page]={'cartActivityClass':'com.jd.lib.cart.ShoppingCartNewActivity',
                'cartPageEvidence':'cart_activity',**INCIDENT['image_dimensions']}
        self.bridge.routes['opaque','SELECT_CART_ROW']='opaque_selected'
        def picture(page,path):
            with Image.open(FIXTURES/'taobao-cart-048.png') as im:
                if page=='opaque_selected':ImageDraw.Draw(im).ellipse((55,690,123,758),fill=(255,95,0))
                im.save(path)
            words=copy.deepcopy(INCIDENT['words'])
            if page=='opaque_selected':
                words=[r for r in words if r['bounds'][1]<2500]+[
                    {'text':'合计：¥6999','bounds':[630,2590,800,2660]},
                    {'text':'结算(1)','bounds':[960,2590,1170,2660]}]
            self.bridge.frame_text[path]=words
        self.bridge.image=picture
        self.runtime.text_reader.read.side_effect=lambda f:{'records':self.bridge.frame_text.get(f['screenshot_path'],[])}
        self.runtime.text_reader.read_crop.return_value=[{'text':'×1','bounds':[1170,590,1215,632]}]
        self.page_reader.return_value={'data':{'page':{'platform':'JD','page_type':'CART','page_loaded':True},
            'cart':{**INCIDENT['models'][2],'coordinate_space':'normalized_1000'}}}
        self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],699900)
        self.assertEqual(self.bridge.operations.count('SELECT_CART_ROW'),1)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertIn('opaque_selected',self.bridge.pictures)
        self.assertIsNone(done['manual_request'])

    def test_failed_selection_dispatch_retries_from_fresh_cart_without_readding(self):
        invite=self.selected_panel(after='unselected')
        self.bridge.page='cart';rows=copy.deepcopy(self.bridge.state()['targets'])
        for row in rows:
            if row['ref']=='check':row.update(checked=False,text='未选中,复选框')
            if row['ref']=='pay':row['text']='结算(0)'
            if row['ref']=='total':row['text']='合计：¥0.00'
        self.bridge.views['unselected']=rows
        self.bridge.routes['unselected','SELECT_CART_ROW']='cart'
        original=self.bridge.request;attempts=[]
        def request(method,payload):
            data=json.loads(payload)
            if method=='execute' and data.get('args',{}).get('native_intent')=='SELECT_CART_ROW':
                attempts.append(data['args']['request_id'])
                if len(attempts)==1:return json.dumps({'ok':False,'sent':False,'error':'cart_image_changed'})
            return original(method,payload)
        self.bridge.request=request;self.bridge.page='chosen'
        self.choose(invite,'add_selected')
        done=self.wait('result','COMPLETED')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],28000)
        self.assertEqual(len(attempts),2);self.assertNotEqual(*attempts)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)


if __name__=='__main__':unittest.main()
