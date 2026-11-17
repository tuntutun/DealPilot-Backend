"""Regression coverage for unavailable goods and native search wrappers."""
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
from runtime import Runtime
from target_regions import resolve_target

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime.__new__(Runtime)
        self.runtime.store = Mock()
        self.runtime._check = Mock()
        self.runtime._drive = Mock()
        self.runtime._save = Mock()
        self.runtime._collect_candidates = Mock()
        self.runtime.text_reader = Mock()
        self.runtime.text_reader.read.return_value = {}
        self.context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'},
                        'source_platform': 'JD', 'source_search_query': '手机',
                        'source_selected_candidate': {'id': 'old'},
                        'source_candidate_analysis': {'collection_complete': True},
                        'source_detail_offer_progress': {'stage': 'PANEL_READ'}}

    def test_sold_out_returns_and_recollects(self):
        self.runtime._recover_unavailable_candidate('t', self.context, 1,
            {'observation_id': 'fresh', 'targets': [{'text': '已售罄'}]})
        self.assertEqual(self.runtime._drive.call_args.args[4]['navigation_intent'], 'RETURN_RESULTS')
        self.runtime._collect_candidates.assert_called_once()
        self.assertNotIn('source_selected_candidate', self.context)
        self.assertNotIn('source_candidate_analysis', self.context)
        self.assertEqual(self.context['runtime']['stage'], 'collect_candidates')

    def test_failed_red_packet_preserves_main_task(self):
        self.runtime._recover_unavailable_candidate('t', self.context, 1,
            {'targets': [{'text': '红包已过期'}]})
        self.runtime._collect_candidates.assert_not_called()
        self.runtime._drive.assert_not_called()
        observation = {'targets': [{'text': '红包已过期'}]}
        reason = self.runtime._promotion_failure(observation)
        self.runtime._skip_promotion_claim('t', self.context, 1, observation, reason)
        self.assertEqual(self.context['runtime']['stage'], 'detail_offer')
        self.assertEqual(self.context['source_selected_candidate']['id'], 'old')
        self.assertEqual(self.context['source_detail_offer_progress']['stage'], 'PANEL_READ')

    def test_no_visible_offers_does_not_reject_candidate(self):
        self.runtime._recover_unavailable_candidate('t', self.context, 1,
            {'targets': [{'text': '暂无可用优惠券'}]})
        self.runtime._drive.assert_not_called()

    def test_return_failure_preserves_choice_and_clears_recursion_guard(self):
        self.runtime._drive.side_effect = RuntimeError('navigation blocked')
        with self.assertRaises(RuntimeError):
            self.runtime._recover_unavailable_candidate('t', self.context, 1, {}, reason='商品已售罄')
        self.assertIn('source_selected_candidate', self.context)
        self.assertNotIn('returning_unavailable_candidate', self.context['runtime'])
        self.runtime._collect_candidates.assert_not_called()

    def test_skipped_claim_is_dismissed_and_offer_management_continues(self):
        self.runtime._check = Mock()
        self.runtime._recover_unavailable_candidate = Mock()
        self.runtime._record_page = Mock()
        self.context['pending_action_proof'] = {}
        popup = {'page_type': 'UNKNOWN', 'page_loaded': True, 'promotion_claim': {'label': '立即领取'},
                 'overlays': [{'type': 'PROMOTION_RESULT', 'blocking': True}]}
        management = {'page_type': 'OFFER_PANEL', 'page_loaded': True, 'overlays': []}
        observation = {'targets': [{'text': '红包已失效'}]}
        restored = {'targets': [{'text': '优惠管理'}]}
        self.runtime._fast_page = Mock(side_effect=[popup, management])
        self.runtime._local_operation = Mock(return_value={'action': {'type': 'tap', 'native_intent': 'CLOSE_AD',
            'target_text': '关闭领取异常弹窗', 'x': 500, 'y': 1500}})
        self.runtime._rebind_fused_action = Mock(return_value=observation)
        self.runtime._execute = Mock(return_value=restored)
        result = self.runtime._settle_page_popups('t', self.context, 1, observation, preserve_offer_panel=True)
        self.assertIs(result, restored)
        self.assertEqual(self.runtime._execute.call_args.args[3]['native_intent'], 'CLOSE_AD')
        self.assertEqual(self.context['runtime']['stage'], 'detail_offer')
        self.runtime._collect_candidates.assert_not_called()

    def test_submit_rebind_ignores_dynamic_pixels_with_verified_chrome(self):
        from unittest.mock import patch
        node = {'id': 'old', 'text': '', 'bounds': [0, 0, 100, 40],
                'center': [50, 20], 'clickable': True}
        before = {'package': 'com.jingdong.app.mall', 'width': 400, 'height': 800,
                  'native_state': {'protocol': 1}, 'targets': [node]}
        fresh = {**before, 'targets': [{**node, 'id': 'new'},
                    {'id': 'label', 'parent_id': 'new', 'text': '搜索'}]}
        self.runtime._capture = Mock(return_value=fresh)
        self.runtime._settle_page_popups = Mock(return_value=fresh)
        self.runtime._fast_page = Mock(return_value=None)
        self.runtime._input_controls_unchanged = Mock(return_value=True)
        self.runtime._record_page = Mock()
        self.context['runtime']['serial'] = 'phone'
        action = {'type': 'tap', 'native_intent': 'SUBMIT_SEARCH', 'target_id': 'old',
                  'target_text': '搜索', 'x': 50, 'y': 20}
        with patch('runtime.region_unchanged', return_value=False):
            result = self.runtime._rebind_fused_action('t', self.context, 1, action, before,
                        {'page_type': 'SEARCH_INPUT', 'search_scope': 'GLOBAL'}, 'search')
        self.assertIs(result, fresh)
        self.assertEqual(action['target_id'], 'new')

    def test_search_wrapper_uses_current_child_semantics(self):
        expected = {'id': 'old', 'text': '', 'semantic_label': '搜索',
                    'bounds': [0, 0, 100, 40], 'clickable': True}
        current = {**expected, 'id': 'new'}
        current.pop('semantic_label')
        observation = {'targets': [current, {'id': 'label', 'parent_id': 'new', 'text': '搜索'}]}
        self.assertEqual(resolve_target(expected, observation)['id'], 'new')
        observation['targets'][1]['text'] = '购买'
        self.assertIsNone(resolve_target(expected, observation))

if __name__ == '__main__':
    unittest.main()
