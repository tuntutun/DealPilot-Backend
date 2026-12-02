import copy
import json
import unittest
from pathlib import Path
from test_guided_shopping import ShoppingBridge, node, JD
import guided_search as search
import guided_pages as pages
from event_device import targets_for_state


def jd_home():
    # Shape/class/obfuscated resource from the 2026-11-23 device hierarchy.
    return [node('cart', '购物车11', 910), node('mine', '我的', 950),
            node('bar', '', 110, resource='com.jingdong.app.mall:id/a8h',
                 className='com.jingdong.app.mall.home.floor.view.view.title.SearchBoxDynamic'),
            node('hint', 'mac book air m5', 110, parent='bar', clickable=False),
            node('submit', '搜索', 110, parent='bar',
                 bounds={'left':420, 'top':110, 'right':490, 'bottom':148})]


def observation(rows):
    bridge = ShoppingBridge(JD); bridge.page = 'home'; bridge.views['home'] = rows
    state = bridge.state()
    return {'package':JD, 'width':500, 'height':1000, 'input_allowed':True,
            'native_state':state, 'targets':targets_for_state(state)}


class SearchChromeTests(unittest.TestCase):
    def test_actual_jd_home_with_recommendation_add_icon_is_not_a_sku_sheet(self):
        state=json.loads((Path(__file__).parent/'fixtures/jd-home-045.json').read_text())
        o={'package':JD,'width':state['width'],'height':state['height'],'native_state':state,
           'input_allowed':True,'targets':targets_for_state(state)}
        self.assertIsNone(pages.selected_sku(o))
        self.assertEqual(pages.page(o),'HOME')
        action=search.operation(o,search.assess(o),'2026新款华为手机',{'runtime':{}})
        self.assertEqual(action['native_intent'],'OPEN_SEARCH')
        self.assertEqual(action['target_id'],'n98')
        # Blank part of the bar between 扫啊扫 (ends 164) and 拍照购 (starts 956), not a hot word.
        self.assertEqual((action['x'],action['y']),(560,368))

    def test_custom_home_entry_and_generic_accessibility_class(self):
        for generic in (False, True):
            rows=jd_home()
            if generic: rows[2]['className']='android.widget.RelativeLayout'
            o=observation(rows)
            self.assertEqual(pages.page(o),'HOME')
            self.assertEqual(search.jd_home_entry(o)['id'],'bar')
            action=search.operation(o,search.assess(o),'华为手机',{'runtime':{}})
            self.assertEqual((action['native_intent'],action['target_id']),('OPEN_SEARCH','bar'))

    def test_no_global_scope_from_search_text_alone(self):
        self.assertIsNone(search.jd_home_entry(observation(jd_home()[2:])))
        for label in ('店内搜索','秒送搜索','小时达搜索'):
            self.assertIsNone(search.jd_home_entry(observation(jd_home()+[node('scope',label,30)])))

    def test_camera_and_ambiguous_bars_cannot_be_selected(self):
        rows=jd_home(); rows[2]['text']='拍照搜索'; rows[2]['className']='android.view.View'
        rows[2]['bounds']['right']=100
        self.assertIsNone(search.jd_home_entry(observation(rows)))
        rows=jd_home(); other=copy.deepcopy(rows[2]);other['ref']='other';other['bounds']['top']=180;other['bounds']['bottom']=220
        self.assertIsNone(search.jd_home_entry(observation(rows+[other])))


class HomePopupTests(unittest.TestCase):
    """Recorded 2026-11-25: a Taobao 限时福利 poplayer swallowed the search-bar tap."""
    def frames(self):
        return json.loads((Path(__file__).parent / 'fixtures/taobao-home-popup-20261125.json').read_text())

    def test_recorded_taobao_poplayer_is_found_with_its_close_control(self):
        frames = self.frames()
        close = search.blocking_popup(frames['popup'])
        self.assertEqual((close['text'], close['bounds']), ('关闭按钮', [488, 1713, 592, 1817]))
        self.assertIn('限时福利砸中你', search.popup_texts(frames['popup'], close))
        self.assertIsNone(search.blocking_popup(frames['before']))

    def test_only_a_small_close_on_a_dialog_body_counts(self):
        popup = self.frames()['popup']
        close = next(t for t in popup['targets'] if t['text'] == '关闭按钮')
        body = next(t for t in popup['targets'] if t['text'] == '限时福利砸中你')
        without_body = {**popup, 'targets': [t for t in popup['targets']
                                             if t is not body and 'poplayer' not in str(t.get('resource_id'))]}
        self.assertIsNone(search.blocking_popup(without_body))
        toolbar = {**popup, 'targets': [t for t in popup['targets'] if t is not close]
                   + [{**close, 'bounds': [980, 60, 1060, 140]}]}
        self.assertIsNone(search.blocking_popup(toolbar))
        claim = {**popup, 'targets': [t for t in popup['targets'] if t is not close] + [{**close, 'text': '立即领取'}]}
        self.assertIsNone(search.blocking_popup(claim))
        inert = {**popup, 'targets': [t for t in popup['targets'] if t is not close] + [{**close, 'clickable': False}]}
        self.assertIsNone(search.blocking_popup(inert))
