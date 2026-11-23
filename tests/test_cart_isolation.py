"""Exclusive cart selection from the detail handoff, including preselected/offscreen items."""
import copy
import json
import unittest
from PIL import Image, ImageDraw

import test_guided_shopping as flow
from test_guided_shopping import node,TITLE
import guided_pages as pages
import guided_cart_isolation as isolation
from event_device import targets_for_state


def cart_nodes(target=True,target_checked=False,other=True,other_checked=True,count=1):
    nodes=[node('all','全选',900),node('total','合计：¥280.00' if count==1 and target_checked else '合计：¥560.00' if count else '合计：¥0',875),
           node('pay','结算(%d)'%count,940)]
    if target:nodes += [node('row',TITLE,300),node('check','商品复选框',325,'row',checked=target_checked),
                       node('spec','规格：512 GB',360,'row'),node('qty','商品数量1件',410,'row')]
    if other:nodes += [node('other','其他商品手机壳',550),node('other-check','商品复选框',575,'other',checked=other_checked),
                      node('other-spec','规格：透明',620,'other'),node('other-qty','商品数量1件',670,'other')]
    return nodes


class CartIsolationFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    selected_panel=flow.GuidedFlowTests.selected_panel
    choose=flow.GuidedFlowTests.choose
    wait=flow.GuidedFlowTests.wait
    confirm_review=flow.GuidedFlowTests.confirm_review
    reading=flow.GuidedFlowTests.reading

    def prepare(self,checked=False):
        invite=self.selected_panel(after='mixed')
        self.bridge.views['mixed']=cart_nodes(target_checked=checked,count=2 if checked else 1)
        self.bridge.views['zero']=cart_nodes(other_checked=False,count=0)
        self.bridge.views['exclusive']=cart_nodes(target_checked=True,other_checked=False,count=1)
        self.bridge.routes['mixed','DESELECT_CART_ROW']='exclusive' if checked else 'zero'
        self.bridge.routes['zero','SELECT_CART_ROW']='exclusive'
        return invite

    def test_deselects_preexisting_item_before_selecting_and_pricing_current_handoff(self):
        invite=self.prepare();self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        actions=[a for a in self.bridge.operations if a.endswith('CART_ROW')]
        self.assertEqual(actions,['DESELECT_CART_ROW','SELECT_CART_ROW'])
        self.assertEqual(done['result']['quote_status'],'verified')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],28000)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertIsNone(done['manual_request'])

    def test_already_checked_target_keeps_its_state_and_clears_only_others(self):
        invite=self.prepare(checked=True);self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual([a for a in self.bridge.operations if a.endswith('CART_ROW')],['DESELECT_CART_ROW'])
        self.assertEqual(done['context']['guided']['cart']['selected_count'],1)
        self.assertNotIn('全选',str(self.bridge.actions))

    def test_review_mismatch_never_clears_other_items_or_claims_a_verified_quote(self):
        invite=self.prepare(checked=True)
        self.cart_reviewer.return_value={'data':{'target_identity_supported':False,'configuration_supported':True,'quantity_supported':True}}
        self.choose(invite,'add_selected');self.wait('open_cart','ERROR')
        self.assertFalse(any(a.endswith('CART_ROW') for a in self.bridge.operations))
        self.assertIsNone(self.store.get_task(self.id).get('result'))

    def test_new_cart_frame_cannot_reuse_identity_from_same_title_and_spec(self):
        invite=self.prepare(checked=True)
        calls=[]
        def review(*args,**kwargs):
            calls.append(args)
            return {'data':{'target_identity_supported':len(calls)==1,'configuration_supported':True,'quantity_supported':True}}
        self.cart_reviewer.side_effect=review
        self.choose(invite,'add_selected');self.wait('open_cart','ERROR')
        self.assertGreaterEqual(len(calls),2)
        self.assertEqual(self.bridge.operations.count('DESELECT_CART_ROW'),1)
        self.assertIsNone(self.store.get_task(self.id).get('result'))

    def test_offscreen_other_selection_is_cleared_then_target_is_found_again(self):
        invite=self.selected_panel(after='top')
        self.bridge.views['top']=cart_nodes(target_checked=True,other=False,count=2)
        self.bridge.views['below']=cart_nodes(target=False,other=True,count=2)
        self.bridge.views['below_clear']=cart_nodes(target=False,other=True,other_checked=False,count=1)
        self.bridge.views['exclusive']=cart_nodes(target_checked=True,other=False,count=1)
        self.bridge.routes['below','DESELECT_CART_ROW']='below_clear'
        original=self.bridge.request
        def request(method,payload):
            d=json.loads(payload);args=d.get('args',{})
            if method=='execute' and args.get('native_intent')=='SCROLL_CART_CONTENT':
                self.bridge.routes[self.bridge.page,'SCROLL_CART_CONTENT']=(
                    'below' if self.bridge.page=='top' else 'exclusive' if args['y1']<args['y2'] else self.bridge.page)
            return original(method,payload)
        self.bridge.request=request
        self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],28000)
        self.assertIn('DESELECT_CART_ROW',self.bridge.operations)
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_opaque_cart_clears_a_visually_bound_other_item(self):
        invite=self.selected_panel(after='opaque')
        for page in ('opaque','exclusive'):
            self.bridge.views[page]=[]
            self.bridge.metadata[page]={'cartActivityClass':'com.jd.lib.cart.ShoppingCartNewActivity','cartPageEvidence':'cart_activity'}
        self.bridge.routes['opaque','DESELECT_CART_ROW']='exclusive'
        target={'product_title':TITLE,'configuration':[{'value':'512 GB'}],'quantity':1,
                'row_bounds':[10,300,490,470],'checkbox_bounds':[18,338,46,366],'quantity_bounds':[415,405,445,445]}
        other={'product_title':'其他商品手机壳','configuration':[{'value':'透明'}],'quantity':1,
               'row_bounds':[10,500,490,740],'checkbox_bounds':[18,598,46,626],'quantity_bounds':[415,675,445,715]}
        self.page_reader.return_value={'data':{'page':{'platform':'JD','page_type':'CART','page_loaded':True},
            'cart':{**target,'target_found':True,'coordinate_space':'pixels','visible_items':[other]}}}
        def picture(page,path):
            im=Image.new('RGB',(500,1000),'white');draw=ImageDraw.Draw(im)
            draw.ellipse((20,340,44,364),fill=(255,95,0),outline=(150,150,150),width=2)
            draw.ellipse((20,600,44,624),fill=(255,95,0) if page=='opaque' else 'white',outline=(150,150,150),width=2);im.save(path)
            self.bridge.frame_text[path]=[
                {'text':TITLE,'bounds':[100,310,460,340]},{'text':'512 GB','bounds':[100,360,300,390]},
                {'text':'1','bounds':[420,410,440,440]},{'text':'其他商品手机壳','bounds':[100,510,460,540]},
                {'text':'透明','bounds':[100,560,300,590]},{'text':'1','bounds':[420,680,440,710]},
                {'text':'结算(2)' if page=='opaque' else '结算(1)','bounds':[400,920,490,950]},
                {'text':'合计：¥560' if page=='opaque' else '合计：¥280','bounds':[100,920,280,950]}]
        self.bridge.image=picture
        self.runtime.text_reader.read.side_effect=lambda f:{'records':self.bridge.frame_text.get(f['screenshot_path'],[])}
        self.choose(invite,'add_selected');done=self.wait('result','COMPLETED')
        self.assertEqual(done['context']['guided']['cart']['target_total_minor'],28000)
        self.assertEqual(self.bridge.operations.count('DESELECT_CART_ROW'),1)
        self.assertNotIn('SELECT_CART_ROW',self.bridge.operations)

    def test_exhausted_unsent_add_can_resume_with_fresh_request_ids(self):
        invite=self.selected_panel(after='cart')
        self.bridge.fail_dispatch['ADD_SELECTED_SKU']={'ok':False,'sent':False,'error':'selection_image_changed'}
        self.choose(invite,'add_selected');self.wait('add_selected','ERROR')
        old=[e['data']['request_id'] for e in self.store.events(self.id) if e['kind']=='GUIDED_ACTION' and e['data']['intent']=='ADD_SELECTED_SKU']
        self.assertEqual(len(old),3)
        self.bridge.fail_dispatch.clear()
        self.runtime.control(self.id,{'action':'resume'});self.wait('result','COMPLETED')
        new=[e['data']['request_id'] for e in self.store.events(self.id) if e['kind']=='GUIDED_ACTION' and e['data']['intent']=='ADD_SELECTED_SKU']
        self.assertEqual(len(new),4);self.assertEqual(len(set(new)),4)


class IsolationFactsTests(unittest.TestCase):
    def test_multiple_checked_items_are_missing_isolation_even_when_all_numbers_exist(self):
        raw=flow.ShoppingBridge().state();raw['targets']=cart_nodes(target_checked=True,count=2)
        obs={'targets':targets_for_state(raw),'width':500,'height':1000}
        facts=pages.cart_facts(obs,TITLE,1,'512GB');facts['isolation_required']=True
        self.assertIn('仅勾选本轮商品',pages.missing_cart(facts))
        self.assertIsNone(facts['target_total_minor'])
        rows=pages.cart_rows(obs)
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row['checkbox_target']['text']=='商品复选框' for row in rows))

    def test_runtime_contract_names_exclusive_selection_as_agent_work(self):
        contract={'cart':{},'selection':{}};isolation.model_contract(contract)
        self.assertIn('deselect_other_items',contract['selection']['sequence'])
        self.assertFalse(contract['cart']['isolation']['allow_all_select'])


if __name__=='__main__':unittest.main()
