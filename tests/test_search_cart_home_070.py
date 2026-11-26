"""JD hot launcher restores cart; use its bound home tab before global search."""
import json
import unittest
from pathlib import Path

import test_guided_shopping as flow
from event_device import targets_for_state
import guided_pages as pages
import guided_search as search


def state():
    return json.loads((Path(__file__).parent/'fixtures/jd-cart-search-home-070.json').read_text())['state']


def observed(s=None):
    s=s or state()
    return {'package':s['packageName'],'width':s['width'],'height':s['height'],
            'observation_id':'recorded-cart','input_allowed':True,'native_state':s,'targets':targets_for_state(s)}


class HomeEntryTests(unittest.TestCase):
    def test_recorded_cart_uses_bottom_home_not_its_search_icon(self):
        o=observed()
        self.assertEqual(pages.page(o),'CART')
        self.assertEqual(search.cart_home_entry(o)['id'],'n83')
        self.assertEqual(search.cart_home_entry(o)['bounds'],[0,2557,256,2720])
        self.assertNotEqual(search.cart_home_entry(o)['id'],'n17')

    def test_other_apps_disabled_home_and_ambiguous_or_incomplete_tabs_reject(self):
        for mutate in (
            lambda s:s.update(packageName=flow.TB),
            lambda s:next(n for n in s['targets'] if n['ref']=='n83').update(enabled=False),
            lambda s:next(n for n in s['targets'] if n['ref']=='n83').update(text='领取首页奖励'),
            lambda s:s['targets'].append({**next(n for n in s['targets'] if n['ref']=='n83'),'ref':'duplicate'}),
            lambda s:s.update(targets=[n for n in s['targets'] if n['ref']!='n87']),
            lambda s:next(n for n in s['targets'] if n['ref']=='n83')['bounds'].update(top=500,bottom=663),
        ):
            s=state();mutate(s)
            self.assertIsNone(search.cart_home_entry(observed(s)))
        o=observed();o['input_allowed']=False
        self.assertIsNone(search.cart_home_entry(o))


class HotLaunchFlowTests(unittest.TestCase):
    setUp=flow.GuidedFlowTests.setUp
    tearDown=flow.GuidedFlowTests.tearDown
    task=flow.GuidedFlowTests.task
    wait=flow.GuidedFlowTests.wait
    choose=flow.GuidedFlowTests.choose
    confirm_review=flow.GuidedFlowTests.confirm_review

    def hot_cart(self,stuck=False):
        s=state();rows=s['targets']
        for n in rows:
            b=n['bounds'];n['bounds']={k:round(v*(500/1280 if k in {'left','right'} else 1000/2772)) for k,v in b.items()}
        self.bridge.views['cart']=rows
        self.bridge.routes[('app','open_app')]='cart'
        self.bridge.routes[('cart','RETURN_SEARCH_HOME')]='cart' if stuck else 'home'

    def test_cart_hot_launch_reaches_global_results_without_local_search(self):
        self.hot_cart();self.task('JD');self.wait('pick')
        self.assertEqual(self.bridge.operations,['open_app','RETURN_SEARCH_HOME','OPEN_SEARCH','TYPE_SEARCH','SUBMIT_SEARCH'])
        self.assertEqual(self.bridge.actions[1],('cart','RETURN_SEARCH_HOME','首页'))
        self.assertFalse(self.bridge.pictures)

    def test_unresponsive_home_is_bounded_and_explicit_resume_gets_fresh_ids(self):
        self.hot_cart(True);self.task('JD');self.wait('search','ERROR')
        self.assertEqual(self.bridge.operations,['open_app','RETURN_SEARCH_HOME','RETURN_SEARCH_HOME'])
        self.bridge.routes[('cart','RETURN_SEARCH_HOME')]='home'
        self.runtime.control(self.id,{'action':'resume'});self.wait('pick')
        ids=[e['data']['request_id'] for e in self.store.events(self.id)
             if e['kind']=='GUIDED_ACTION' and e['data']['intent']=='RETURN_SEARCH_HOME']
        self.assertEqual(len(ids),3);self.assertEqual(len(set(ids)),3)
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'),1)

    def test_home_missing_does_not_use_cart_local_search(self):
        self.hot_cart();self.bridge.views['cart']=[n for n in self.bridge.views['cart'] if n['ref']!='n83']
        self.task('JD');self.wait('search','ERROR')
        self.assertEqual(self.bridge.operations,['open_app'])
