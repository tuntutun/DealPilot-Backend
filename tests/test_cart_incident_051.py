"""Replay the real short-title rejection through selection and fresh-total completion."""
import copy
import json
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

    def test_handoff_selects_once_then_finishes_from_new_selected_frame(self):
        invite=self.prepare();self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual(done['result']['quote_status'],'verified')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],949900)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertEqual(self.bridge.operations.count('SELECT_CART_ROW'),1)
        self.assertNotIn('SCROLL_CART_CONTENT',self.bridge.operations)
        self.assertIsNone(done['manual_request'])

    def test_unreadable_quantity_exhausts_local_rereads_without_losing_visible_row(self):
        invite=self.prepare();self.runtime.text_reader.read_crop.return_value=[]
        self.choose(invite,'add_selected');done=self.wait('open_cart','ERROR')
        self.assertNotIn('SCROLL_CART_CONTENT',self.bridge.operations)
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)
        self.assertIsNone(done.get('result'))
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)


if __name__=='__main__':unittest.main()
