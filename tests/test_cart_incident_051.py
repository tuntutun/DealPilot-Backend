"""Replay the real short-title rejection through selection and fresh-total completion."""
import copy
import json
import time
import shutil
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping as flow
import guided_pages as pages
import guided_cart_image as image
import guided_cart_isolation as isolation

FIXTURES=Path(__file__).parent/'fixtures/cart-051'
EVIDENCE=json.loads((FIXTURES/'evidence.json').read_text())
TITLE=EVIDENCE['title']
# The full-frame OCR missed this explicit quantity. Native ML Kit reads the
# original enlarged crop in CartQuantityDeviceTest; no digits are inferred.
CROP=[{'text':'×1','bounds':[1174,590,1215,632]}]


class IncidentFactsTests(unittest.TestCase):
    def read(self, name='unselected', index=0, model=None, crop=CROP):
        data=EVIDENCE['frames'][name]
        frame={**data,'observation_id':name,'screenshot_path':str(FIXTURES/(name+'.png'))}
        facts=pages.cart_facts({'targets':[],'height':2772},TITLE,1)
        result=image.supplement(facts,model or data['models'][index],data['words'],frame,TITLE,1,
                                read_crop=Mock(return_value=crop),allow_other_rows=True)
        return facts,result,frame

    def test_real_models_bind_the_product_checkbox_not_the_retailer(self):
        for name in EVIDENCE['frames']:
            for index in range(2):
                facts,result,_=self.read(name,index)
                self.assertEqual(result['reason'],'supported')
                self.assertEqual(facts['checkbox_bounds'],[53,688,125,760])
                self.assertEqual(facts['selected'],name=='selected')
                self.assertEqual(facts['cart_total_minor'],949900 if name=='selected' else 0)

    def test_store_alias_and_neighboring_model_cannot_become_product_identity(self):
        self.assertTrue(pages.cart_name_matches(TITLE,'小米17ultra侠卡版手机官方旗舰'))
        for text in ['天猫小米官方旗舰店','小米官方旗舰店','小米18 Ultra徕卡版手机','小米17 Pro手机']:
            self.assertFalse(pages.cart_name_matches(TITLE,text),text)

    def test_missing_quantity_keeps_visible_candidate_for_reread_without_scroll(self):
        facts,diagnostic,frame=self.read(crop=[])
        self.assertEqual(diagnostic['reason'],'quantity_ocr_unsupported')
        self.assertEqual(facts['cart_target_presence'],'visible_candidate')
        guide={'selected_add_handoff':'handoff'}
        obs={'targets':[],'width':1280,'height':2772,'observation_id':'cart'}
        for _ in range(4):
            self.assertIsNone(isolation.next_action(guide,facts,[],obs,frame))
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(guide['cart_isolation']['scrolls'],0)

    def test_wrong_configuration_or_quantity_never_authorizes_selection(self):
        for change in [{'configuration':[{'value':'黑色'},{'value':'16GB+512GB'}]}, {'quantity':2}]:
            model={**EVIDENCE['frames']['unselected']['models'][1],**change}
            facts,result,frame=self.read(model=model)
            self.assertNotEqual(result['reason'],'supported')
            self.assertIsNone(image.selection_action(facts,frame))

    def test_duplicate_sku_cannot_be_resolved_just_by_one_visible_checkbox(self):
        data=EVIDENCE['frames']['unselected']
        words=copy.deepcopy(data['words'])+[
            {'text':'小米17ultra徕卡版手机','bounds':[494,1200,1110,1241]},
            {'text':'黑银色;16GB+1TB','bounds':[494,1270,842,1310]}]
        frame={**data,'observation_id':'duplicate','screenshot_path':str(FIXTURES/'unselected.png')}
        facts=pages.cart_facts({'targets':[],'height':2772},TITLE,1)
        result=image.supplement(facts,data['models'][1],words,frame,TITLE,1,
                                read_crop=Mock(return_value=CROP),allow_other_rows=True)
        self.assertNotEqual(result['reason'],'supported')
        self.assertIsNone(image.selection_action(facts,frame))

    def test_footer_separator_preserves_amount_and_still_requires_checkout(self):
        words=EVIDENCE['final_footer']
        facts=pages.cart_facts({'targets':[],'height':2772},TITLE,1)
        pages.read_cart_total(facts,words,2772,1)
        self.assertEqual(facts['cart_total_minor'],949900)
        self.assertEqual(facts['total_evidence'][0]['original_text'],'|台计:¥9499')
        for bad in [[r for r in words if '结算' not in r['text']],
                    [{**r,'text':r['text'].replace('9499','94S9')} for r in words]]:
            facts=pages.cart_facts({'targets':[],'height':2772},TITLE,1)
            pages.read_cart_total(facts,bad,2772,1)
            self.assertIsNone(facts['cart_total_minor'])


class IncidentFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    selected_panel=flow.GuidedFlowTests.selected_panel
    choose=flow.GuidedFlowTests.choose
    wait=flow.GuidedFlowTests.wait
    confirm_review=flow.GuidedFlowTests.confirm_review
    reading=flow.GuidedFlowTests.reading

    def prepare(self):
        invite=self.selected_panel(after='unselected',spec='黑银色;16GB+1TB')
        task=self.store.get_task(self.id);task['context']['guided']['title']=TITLE
        self.store.update_task(self.id,{'context':task['context']})
        for name in ('unselected','selected'):
            self.bridge.views[name]=[]
            self.bridge.metadata[name]={'cartActivityClass':'com.jd.lib.cart.ShoppingCartNewActivity',
                'cartPageEvidence':'cart_activity','width':1280,'height':2772}
        self.bridge.routes['unselected','SELECT_CART_ROW']='selected'
        def picture(name,path):
            if name=='chosen':
                shutil.copyfile(FIXTURES/'selection.png',path)
                self.bridge.frame_text[path]=[]
                return
            shutil.copyfile(FIXTURES/(name+'.png'),path)
            self.bridge.frame_text[path]=copy.deepcopy(EVIDENCE['frames'][name]['words'])
        self.bridge.image=picture
        self.runtime.text_reader.read.side_effect=lambda f:{'records':self.bridge.frame_text.get(f['screenshot_path'],[])}
        self.runtime.text_reader.read_crop.return_value=CROP
        self.page_reader.side_effect=lambda *a,**k:{'data':{
            'page':{'platform':'JD','page_type':'CART','page_loaded':True},
            'cart':copy.deepcopy(EVIDENCE['frames'][self.bridge.page]['models'][1])}}
        return invite

    def test_user_selects_then_new_image_proves_the_basket_total(self):
        invite=self.prepare();self.choose(invite,'add_selected');waiting=self.wait('cart_select')
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)
        self.bridge.page='selected'  # The user selects this item in the shopping app.
        self.choose(waiting,'confirm_cart');done=self.wait('result','COMPLETED')
        self.assertEqual(done['result']['quote_status'],'verified')
        self.assertEqual(done['context']['guided']['cart']['basket_total_minor'],949900)
        self.assertIsNone(done['context']['guided']['cart']['target_total_minor'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)
        self.assertNotIn('SCROLL_CART_CONTENT',self.bridge.operations)

    def test_missing_item_quantity_keeps_total_separate_from_incomplete_details(self):
        invite=self.prepare();self.runtime.text_reader.read_crop.return_value=[]
        self.choose(invite,'add_selected');waiting=self.wait('cart_select');self.bridge.page='selected'
        self.choose(waiting,'confirm_cart');done=self.wait('result','COMPLETED')
        # The quote is handed back from the footer; the item rows follow in the background.
        self.assertEqual(done['context']['guided']['cart']['basket_total_minor'],949900)
        self.assertTrue(done['context']['guided']['cart'].get('item_details_pending'))
        until=time.monotonic()+3
        while time.monotonic()<until:
            task=self.store.get_task(self.id)
            if task['context']['guided_readings']['source']['cart']['state']!='pending':break
            time.sleep(.02)
        facts=task['context']['guided']['cart']
        self.assertEqual(facts['basket_total_minor'],949900)
        self.assertNotIn('item_details_pending',facts)
        self.assertFalse(facts['item_details_complete'])
        self.assertEqual(len(facts['selected_items']),1)
        self.assertIsNone(facts['selected_items'][0]['quantity'])
        self.assertIn('商品数量',facts['selected_items'][0]['details_missing'])
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)

    def test_opaque_cart_remains_readable_after_arrival_marker_expires(self):
        invite=self.prepare()
        self.bridge.routes['chosen','ADD_SELECTED_SKU']='receipt'
        self.bridge.routes['receipt','OPEN_CART']='unselected'
        for name in ('unselected','selected'):
            self.bridge.metadata[name]={'width':1280,'height':2772,'cartDestinationCandidate':True}
        original_request=self.bridge.request
        capture_surfaces=[]
        def native_guard(method,payload):
            data=json.loads(payload)
            if method=='guided_picture' and self.bridge.page=='receipt':
                # Receipt navigation uses the ordinary synthetic bridge frame;
                # the two cart captures below use the real incident images.
                render=self.bridge.image
                try:
                    self.bridge.image=None
                    return original_request(method,payload)
                finally:self.bridge.image=render
            if method=='guided_picture' and self.bridge.page in {'unselected','selected'}:
                capture_surfaces.append(data['surface'])
                if not self.bridge.metadata[self.bridge.page].get('cartDestinationCandidate') and data['surface']!='picture_cart':
                    return json.dumps({'ok':False,'error':'guided_page_unavailable',
                        'capture_diagnostics':{'reason':'capture_surface_unconfirmed','target_count':0}})
            return original_request(method,payload)
        self.bridge.request=native_guard
        self.choose(invite,'add_selected');waiting=self.wait('cart_select')
        self.bridge.page='selected'
        self.bridge.metadata['selected'].pop('cartDestinationCandidate')
        self.choose(waiting,'confirm_cart');done=self.wait('result','COMPLETED')
        first=done['context']['guided']['cart_frame_ref']
        for _ in range(4):
            with self.assertRaises(ValueError):
                self.choose(done,'read_cart',actor='cart_observer')
            # A saved quote only refreshes after a new explicit user action.
            self.choose(done,'refresh');done=self.wait('result','COMPLETED')
            self.assertEqual(done['context']['guided']['cart']['basket_total_minor'],949900)
            self.assertNotEqual(done['context']['guided']['cart_frame_ref'],first)
        self.assertTrue(all(surface=='picture_cart' for surface in capture_surfaces[1:]))
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)


if __name__=='__main__':unittest.main()

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
