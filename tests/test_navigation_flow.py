"""Failures observed in the Nov 17 search -> detail -> offer chain."""
import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
from runtime import Runtime
from native_navigation import assess, operation, home_search_obscured


def node(ref, text, box, parent=None, clickable=False, kind='android.view.ViewGroup'):
    return {'id': ref, 'text': text, 'bounds': box, 'parent_id': parent,
            'clickable': clickable, 'enabled': True, 'class': kind,
            'center': [(box[0] + box[2]) // 2, (box[1] + box[3]) // 2]}


def frame(targets, package='com.jingdong.app.mall'):
    return {'observation_id': 'before', 'package': package, 'width': 1280, 'height': 2772,
            'input_allowed': True, 'targets': targets, 'native_state': {
                'protocol': 1, 'screenReady': True, 'stateVersion': 1, 'observerEpoch': 'epoch', 'windowId': 1}}


def offer_frame():
    return frame([
        node('row', '', [0, 1735, 1280, 1842], clickable=True),
        node('tags', '', [52, 1748, 1203, 1829], 'row', True),
        node('caption', '可再享：', [52, 1761, 220, 1817], 'tags'),
        node('tag', '国家贴息', [301, 1761, 469, 1817], 'tags'),
        node('arrow', '', [1203, 1776, 1228, 1802], 'row', True, 'android.widget.ImageView'),
        node('membership', '开通享：PLUS会员', [0, 1842, 1280, 1949], clickable=True)])


class NavigationFlowTests(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime.__new__(Runtime)
        self.runtime.store = Mock()
        self.runtime._check = Mock()
        self.runtime._reserve_action_attempt = Mock(return_value={'attempt': 1})
        self.runtime._settle_page_popups = Mock(side_effect=lambda t, c, g, o, **kw: o)
        self.runtime._fast_page = Mock(return_value=None)
        self.runtime._record_page = Mock()
        self.runtime._same_detail_regions = Mock(return_value=True)
        self.context = {'runtime': {'side': 'SOURCE', 'serial': 'phone', 'stage': 'open_candidate'}}

    def rebind(self, before, action, page=None):
        fresh = copy.deepcopy(before)
        fresh['observation_id'] = 'after'
        for t in fresh['targets']:
            t['id'] = 'fresh-' + t['id']
            if t['parent_id']:
                t['parent_id'] = 'fresh-' + t['parent_id']
        self.runtime._capture = Mock(return_value=fresh)
        with patch('runtime.region_unchanged', return_value=True):
            result = self.runtime._rebind_fused_action('t', self.context, 1, action, before, page or {}, 'navigate')
        return result, fresh

    def test_jd_home_with_cart_badge_uses_local_global_search(self):
        obs = frame([node('home', '首页 首页, 已选中', [0, 2557, 256, 2720], clickable=True),
                     node('cart', '购物车5', [768, 2557, 1024, 2720], clickable=True),
                     node('mine', '我的', [1024, 2557, 1280, 2720], clickable=True),
                     node('search', '搜索栏', [27, 304, 1253, 432], clickable=True)])
        page = assess(obs)
        self.assertEqual((page['page_type'], page['search_scope']), ('HOME', 'GLOBAL'))
        action = operation(obs, page, {'navigation_intent': 'SEARCH', 'search_query': '手机'}, self.context)['action']
        self.assertEqual((action['native_intent'], action['target_id']), ('OPEN_SEARCH', 'search'))

    def test_unnamed_taobao_card_rebinds_through_title_and_shop(self):
        obs = frame([node('card', '', [0, 447, 1280, 755], clickable=True),
                     node('title', '测试手机512GB 17994元', [0, 447, 1280, 755], 'card', True),
                     node('shop', '测试旗舰店进店', [513, 671, 1185, 736], 'card', True)], 'com.taobao.taobao')
        action = operation(obs, {'page_type': 'SEARCH_RESULTS'}, {'navigation_intent': 'OPEN_SELECTED',
            'chosen_candidate': {'title': '测试手机512GB', 'shop': '测试旗舰店'}}, self.context)['action']
        result, fresh = self.rebind(obs, action)
        self.assertIs(result, fresh)
        self.assertEqual(action['target_id'], 'fresh-card')

    def test_transient_window_is_waited_out_before_search_model_fallback(self):
        obs = frame([node('search', '搜索栏', [27, 304, 1253, 432], clickable=True)])
        obs['native_state']['windows'] = [
            {'id': 1, 'layer': 0, 'bounds': {'left': 0, 'top': 0, 'right': 1280, 'bottom': 2772}},
            {'id': 2, 'layer': 1, 'bounds': {'left': 0, 'top': 152, 'right': 1280, 'bottom': 425}}]
        self.assertTrue(home_search_obscured(obs))
        obs['native_state']['windows'].pop()
        self.assertFalse(home_search_obscured(obs))

    def test_changed_shop_is_not_rebound_to_the_same_card_position(self):
        obs = frame([node('card', '', [0, 447, 1280, 755], clickable=True),
                     node('title', '测试手机512GB', [0, 447, 1280, 755], 'card'),
                     node('shop', '原店铺', [513, 671, 1185, 736], 'card')], 'com.taobao.taobao')
        fresh = copy.deepcopy(obs)
        fresh['targets'][2]['text'] = '另一家店铺'
        self.runtime._capture = Mock(return_value=fresh)
        action = {'type': 'tap', 'native_intent': 'OPEN_SELECTED_CANDIDATE', 'target_id': 'card', 'x': 640, 'y': 601}
        with patch('runtime.region_unchanged', return_value=True):
            self.assertIsNone(self.runtime._rebind_fused_action('t', self.context, 1, action, obs, {}, 'detail'))

    def test_offer_expand_arrow_is_preserved_when_rebinding_unnamed_row(self):
        obs = offer_frame()
        action = operation(obs, {'page_type': 'PRODUCT_DETAIL'}, {'navigation_intent': 'OPEN_OFFERS'}, self.context)['action']
        self.assertEqual((action['x'], action['y']), (1215, 1789))
        result, fresh = self.rebind(obs, action)
        self.assertIs(result, fresh)
        self.assertEqual((action['x'], action['y'], action['target_id']), (1215, 1789, 'fresh-row'))

    def test_repeated_unverified_offer_tap_is_never_dispatched(self):
        obs = offer_frame()
        action = {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL', 'x': 640, 'y': 1678}
        self.context['navigation_feedback'] = {'previous_action': dict(action), 'observation': obs, 'effect_verified': False}
        result, _ = self.rebind(obs, action)
        self.assertIsNone(result)
        event = self.runtime.store.event.call_args.kwargs['data']
        self.assertEqual(event, {'sent': False, 'reason': 'repeated_unverified_target'})

    def test_next_frame_failure_is_retained_for_the_next_navigation_call(self):
        obs = offer_frame()
        page = {'page_type': 'PRODUCT_DETAIL', 'platform': 'JD', 'page_loaded': True}
        action = {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL', 'x': 640, 'y': 1678}
        self.runtime._record_page = Runtime._record_page.__get__(self.runtime)
        self.runtime._save = Mock()
        self.runtime._navigation_effect = Mock(return_value=(None, 'Panel did not open'))
        self.runtime.store.get_task.return_value = {'context': self.context}
        self.context['pending_action_proof'] = {'action': action, 'before': page, 'observation': obs,
                                               'result_observation_id': 'before', 'request_id': 'r', 'sent': True}
        self.runtime._record_page('t', self.context, 1, obs, page)
        self.assertFalse(self.context['navigation_feedback']['effect_verified'])
        self.assertEqual(self.context['navigation_feedback']['previous_action'], action)
        self.assertNotIn('pending_action_proof', self.context)

    def test_switching_targets_does_not_allow_retrying_an_earlier_failed_tap(self):
        obs = offer_frame()
        action = {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL', 'x': 640, 'y': 1678}
        self.context['unconfirmed_navigation_targets'] = [
            {'previous_action': dict(action), 'observation': obs, 'effect_verified': False}]
        self.context['navigation_feedback'] = {'previous_action': {**action, 'x': 1215, 'y': 1789},
                                               'observation': obs, 'effect_verified': False}
        result, _ = self.rebind(obs, action)
        self.assertIsNone(result)


if __name__ == '__main__':
    unittest.main()
