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

    def test_missing_total_repeats_capture_without_readding_or_selecting(self):
        invite=self.selected_panel(after='missing_total')
        self.choose(invite,'add_selected')
        wait=self.wait('cart_select')
        for _ in range(2):
            captured=len(self.bridge.pictures)
            self.choose(wait,'confirm_cart')
            wait=self.wait('cart_select')
            self.assertIn('待结算合计',wait['manual_request']['instructions'])
            self.assertGreater(len(self.bridge.pictures),captured)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertFalse(any(a.endswith('CART_ROW') for a in self.bridge.operations))




if __name__=='__main__':unittest.main()

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
