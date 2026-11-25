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

    def test_runtime_contract_leaves_selection_to_user(self):
        contract={'cart':{},'selection':{}};isolation.model_contract(contract)
        self.assertIn('wait_for_user_cart_selection',contract['selection']['sequence'])
        self.assertFalse(contract['cart']['user_selection']['agent_changes_selection'])


if __name__=='__main__':unittest.main()
