import unittest

import test_guided_shopping as flow
import guided_pages as pages
import guided_user_cart as basket


class UserCartFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    selected_panel=flow.GuidedFlowTests.selected_panel
    choose=flow.GuidedFlowTests.choose
    wait=flow.GuidedFlowTests.wait
    confirm_review=flow.GuidedFlowTests.confirm_review
    reading=flow.GuidedFlowTests.reading
    def test_agent_adds_then_waits_for_user_selection_before_reading_total(self):
        invitation = self.selected_panel()
        self.choose(invitation, 'add_selected')
        waiting = self.wait('cart_select')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'), 1)
        self.assertNotIn('SELECT_CART_ROW', self.bridge.operations)
        self.assertNotIn('DESELECT_CART_ROW', self.bridge.operations)
        self.assertIsNone(waiting.get('result'))
        self.assertEqual([b['id'] for b in waiting['manual_request']['buttons']], ['confirm_cart','finish'])
        with self.assertRaises(ValueError):
            self.choose(waiting, 'read_cart', actor='cart_observer')
        self.choose(waiting, 'confirm_cart')
        result = self.wait('result', 'COMPLETED')
        self.assertEqual(result['result']['quote_status'], 'verified')
        facts = result['context']['guided']['cart']
        self.assertEqual(facts['quote_scope'], 'user_selected_cart')
        self.assertEqual(facts['basket_total_minor'], 28000)
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'), 1)
        self.assertNotIn('SELECT_CART_ROW', self.bridge.operations)

    def test_result_automatically_stops_observing_without_readding(self):
        invitation = self.selected_panel()
        self.choose(invitation, 'add_selected')
        self.choose(self.wait('cart_select'), 'confirm_cart')
        result = self.wait('result','COMPLETED')
        stopped = result
        self.assertFalse(stopped['context']['guided']['cart_observing'])
        self.assertNotIn('stop_observing', [b['id'] for b in stopped['context']['guided']['result_actions']['buttons']])
        with self.assertRaises(ValueError):
            self.choose(stopped,'read_cart',actor='cart_observer')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_two_selected_items_are_kept_and_changes_refresh_the_basket(self):
        from test_cart_isolation import cart_nodes
        invitation=self.selected_panel(after='two')
        self.bridge.views['two']=cart_nodes(target_checked=True,other_checked=True,count=2)
        self.choose(invitation,'add_selected')
        waiting=self.wait('cart_select')
        self.choose(waiting,'confirm_cart')
        result=self.wait('result','COMPLETED')
        facts=result['context']['guided']['cart']
        self.assertEqual(len(facts['selected_items']),2)
        self.assertEqual(facts['basket_total_minor'],56000)
        self.assertIsNone(facts['target_total_minor'])
        old_ref=result['context']['guided']['cart_frame_ref']
        self.bridge.views['two']=cart_nodes(target_checked=True,other_checked=False,count=1)
        with self.assertRaises(ValueError):
            self.choose(result,'read_cart',actor='cart_observer')
        queued=self.choose(result,'refresh')
        self.assertTrue(queued['context']['guided']['quote_pending'])
        self.assertIsNone(queued['context']['platform_reports']['source']['purchase']['baseline']['amount_minor'])
        changed=self.wait('result','COMPLETED')
        self.assertEqual(changed['context']['guided']['cart']['basket_total_minor'],28000)
        self.assertNotEqual(changed['context']['guided']['cart_frame_ref'],old_ref)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertFalse(any(a.endswith('CART_ROW') for a in self.bridge.operations))

    def test_user_can_quote_only_other_items_without_mislabeling_original_product(self):
        from test_cart_isolation import cart_nodes
        invitation=self.selected_panel(after='other')
        self.bridge.views['other']=cart_nodes(target_checked=False,other_checked=True,count=1)
        self.choose(invitation,'add_selected');waiting=self.wait('cart_select')
        self.choose(waiting,'confirm_cart');result=self.wait('result','COMPLETED')
        base=result['context']['guided']['purchase']['baseline']
        self.assertEqual(base['status'],'verified')
        self.assertEqual(base['items'][0]['title'],'其他商品手机壳')
        self.assertIsNone(base['product'])
        self.assertFalse(any(a.endswith('CART_ROW') for a in self.bridge.operations))


class UserCartEvidenceTests(unittest.TestCase):
    def test_item_subtotal_cannot_replace_the_checkout_footer(self):
        words=[{'text':'合计:¥999','bounds':[100,700,250,738]},
               {'text':'合计:¥280','bounds':[100,875,250,913]},
               {'text':'结算(2)','bounds':[350,940,480,978]}]
        facts=basket.footer_facts(words,1000)
        self.assertEqual(facts['cart_total_minor'],28000)
        self.assertEqual(facts['selected_count'],2)
        self.assertIsNone(basket.footer_facts([words[0],words[2]],1000)['cart_total_minor'])
        self.assertIsNone(basket.footer_facts(words[:2],1000)['cart_total_minor'])

    def test_truncated_repeated_brand_never_overwrites_complete_model(self):
        title='【国补立减】Xiaomi 18 Pro小米18 Pro手机新品上市'
        for text in ['【国补立减】Xiaomi 18 Pro小米1','【国补立减】Xiaomi 18 Pro小米1 x1']:
            self.assertTrue(pages.cart_name_matches(title,text))
        for text in ['小米1','【国补立减】Xiaomi 17 Pro小米1','【国补立减】Xiaomi 18 Pro小米17']:
            self.assertFalse(pages.cart_name_matches(title,text))

    def test_binding_only_reuses_the_same_confirmed_surface(self):
        state=dict(observerEpoch='boot',packageName='com.taobao.taobao',windowId=7,width=1280,height=2772)
        binding=basket.capture_binding({'observation_id':'cart','native_state':state})
        self.assertTrue(basket.same_capture(binding,state))
        for key in basket.POLICY['capture_binding']:
            changed={**state,key:None}
            self.assertFalse(basket.same_capture(binding,changed))

    def test_empty_selection_cannot_be_reported_as_a_zero_price(self):
        facts={'quote_scope':'user_selected_cart','user_handoff':'h','image_row_ref':'fresh',
               'selected_count':0,'basket_total_minor':0}
        self.assertIn('已勾选商品的件数',pages.missing_cart(facts))
        facts['selected_count']=2
        self.assertEqual(pages.missing_cart(facts),[])


if __name__=='__main__':unittest.main()

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
