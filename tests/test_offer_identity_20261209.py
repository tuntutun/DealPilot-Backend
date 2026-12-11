"""Recorded title regression; dispatch and post-click pictures are simulated."""
import unittest
from unittest.mock import Mock, patch

import test_offer_semantic_071 as semantic
from test_offer_semantic_071 import answer, control
from guided_offer_scan import OfferScan

NATIVE = ('小米Xiaomi 18 Pro 妙享背屏 2nm第六代骁龙8\u00a0&至尊 徕卡双2亿 防窥屏 星河蓝      '
          '小米Xiaomi 18 Pro 妙享背屏 2nm第六代骁龙8\u00a0&至尊 徕卡双2亿 防窥屏 星河蓝 12GB+512GB')
VISUAL = '自营,秒送小米Xiaonmi 18Pro妙享背屏 2nm第六代骁龙8°至尊 徠卡双2亿防窥屏星河蓝'


class OfferIdentityTests(unittest.TestCase):
    setUp = semantic.SemanticOfferTests.setUp
    frame = semantic.SemanticOfferTests.frame

    def detail(self, ref='f1'):
        frame = self.frame(ref)
        frame['targets'] = [{'id': 'title', 'text': NATIVE, 'bounds': [20, 600, 980, 680],
                             'center': [500, 640], 'clickable': False,
                             'resource_id': 'test:id/product_name'}]
        self.context['guided'].update(title=NATIVE, query='小米18 Pro')
        return frame

    def test_recorded_ocr_transcription_cannot_replace_current_native_title(self):
        view = self.detail()
        view['semantic_offer'] = {'valid': True, 'frame_ref': 'f1',
                                  'page_kind': 'PRODUCT_DETAIL', 'product_title': VISUAL}
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        with patch('guided_offer_scan.pages.page', return_value='PRODUCT_DETAIL'):
            self.assertFalse(scan.product_changed(view, NATIVE))
        self.assertFalse(scan.identity_conflict)
        self.assertEqual(scan.issues, [])

    def test_current_native_changes_still_block_despite_old_visual_title(self):
        for old, new in [('18 Pro', '19 Pro'), ('512GB', '256GB'), ('星河蓝', '白色')]:
            with self.subTest(change=new):
                view = self.detail()
                view['targets'][0]['text'] = NATIVE.replace(old, new)
                view['semantic_offer'] = {'valid': True, 'frame_ref': 'f1',
                                          'page_kind': 'PRODUCT_DETAIL', 'product_title': NATIVE}
                scan = OfferScan(self.runtime, 'task', self.context, 1)
                with patch('guided_offer_scan.pages.page', return_value='PRODUCT_DETAIL'):
                    self.assertTrue(scan.product_changed(view))

    def test_visual_fallback_requires_its_current_valid_frame(self):
        for valid, ref, expected in [(True, 'f1', True), (False, 'f1', False), (True, 'old', False)]:
            with self.subTest(valid=valid, ref=ref):
                view = self.detail()
                view['targets'] = []
                view['semantic_offer'] = {'valid': valid, 'frame_ref': ref,
                                          'page_kind': 'PRODUCT_DETAIL', 'product_title': '另一款商品256GB'}
                scan = OfferScan(self.runtime, 'task', self.context, 1)
                with patch('guided_offer_scan.pages.page', return_value='PRODUCT_DETAIL'):
                    self.assertEqual(scan.product_changed(view), expected)

    def run_entry(self, purpose='OPEN_OFFERS', *, verified=True, sent=True, more=False):
        first, after = self.detail(), self.frame('opened', 'red')
        self.runtime.engine.call.side_effect = [
            answer('f1', control(purpose), page_kind='PRODUCT_DETAIL', product_title=VISUAL),
            answer('opened', control() if more else None, verification={'before_ref': 'f1', 'purpose': 'OPEN_OFFERS',
                'result': 'ACHIEVED' if verified else 'UNKNOWN', 'reason': 'simulated panel'})]
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        scan.capture = Mock(side_effect=[(first, first), (after, after)])
        scan.read = Mock(return_value=after)
        # The read-only popup scroll (0.6.1) is covered in test_offer_scan_0600.
        scan.readonly_scroll = Mock(side_effect=lambda observation, data: observation)

        def dispatch(task, context, generation, observation, action, *, key):
            context['guided']['last_offer_action'] = {'key': key, 'source': observation['observation_id'],
                'intent': action['native_intent'], 'sent': sent, 'accepted': sent is True}
            return sent is True

        self.runtime._guide_action.side_effect = dispatch
        with patch('guided_offer_scan.pages.page', return_value='PRODUCT_DETAIL'):
            scan.run(first, first)
        return scan

    def test_stable_native_title_reaches_dispatch_and_fresh_panel_verification(self):
        scan = self.run_entry()
        self.assertFalse(scan.identity_conflict)
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.context['guided']['offer_entry_mode'], 'visual_action_verified')
        self.assertEqual(scan.semantic.state['attempts'][0]['state'], 'verified')
        request = self.runtime.engine.call.call_args_list[0].args[2]
        self.assertEqual(request['allowed_purposes'], ['OPEN_OFFERS'])

    def test_recorded_wrong_purpose_is_explained_and_never_dispatched(self):
        scan = self.run_entry('EXPAND_DETAILS')
        self.assertFalse(scan.identity_conflict)
        self.runtime._guide_action.assert_not_called()
        self.assertTrue(any('建议动作与当前页面不符' in issue for issue in scan.issues))
        self.assertEqual(self.context['guided']['offer_entry_mode'], 'unopened')

    def test_accepted_without_verified_panel_does_not_count_as_opened(self):
        scan = self.run_entry(verified=False)
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertNotEqual(self.context['guided']['offer_entry_mode'], 'visual_action_verified')
        self.assertEqual(scan.semantic.state['attempts'][0]['state'], 'unconfirmed')

    def test_unknown_send_receipt_is_not_replayed(self):
        scan = self.run_entry(sent=None)
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(scan.semantic.state['attempts'][0]['state'], 'unknown')
        self.assertEqual(self.context['guided']['offer_entry_mode'], 'unopened')

    def test_post_open_budget_limit_does_not_claim_entry_was_not_clicked(self):
        scan = self.run_entry(more=True)
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.context['guided']['offer_entry_mode'], 'visual_action_verified')
        self.assertTrue(any('自动浏览次数已用完' in issue for issue in scan.issues))
        self.assertFalse(any('未发送点击' in issue for issue in scan.issues))


if __name__ == '__main__':
    unittest.main()
