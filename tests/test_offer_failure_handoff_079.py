"""58d8b640: an obscured offer entry must not become a cart invitation."""
import unittest
from unittest.mock import Mock

import test_guided_shopping as flow
from test_offer_retry_060 import RetryRuntime


class OfferFailureHandoffTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    semantic_reader = flow.GuidedFlowTests.semantic_reader

    def obstructed(self, sent=False):
        self.task('JD')
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.fail_dispatch['OPEN_DISCOUNT_PANEL'] = {
            'ok': False, 'sent': sent, 'error': 'input_point_obscured'}
        self.choose(pick, 'detail')
        return self.wait('offers_wait')

    def test_58d8_unsent_obscured_entry_keeps_retry_and_manual_paths(self):
        waiting = self.obstructed()
        guide = waiting['context']['guided']
        self.assertEqual(guide['offer_status'], 'unopened')
        self.assertEqual(guide['offer_scan_result']['frames'], 0)
        self.assertFalse(guide['offer_scan_result']['opened'])
        self.assertTrue(guide['offer_scan_result']['needs_manual_recovery'])
        self.assertEqual([b['id'] for b in waiting['manual_request']['buttons']],
                         ['picture_offers', 'read_offers', 'skip_offers', 'finish'])
        self.assertIn('优惠入口被遮挡', waiting['manual_request']['instructions'])
        self.assertNotIn('已保存 0', waiting['manual_request']['instructions'])
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 2)
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)
        self.assertNotIn('OPEN_CART', self.bridge.operations)
        with self.assertRaises(ValueError):
            self.choose(waiting, 'confirm_cart')

    def test_explicit_retry_relocates_a_proven_unsent_request(self):
        waiting = self.obstructed()
        del self.bridge.fail_dispatch['OPEN_DISCOUNT_PANEL']
        self.choose(waiting, 'picture_offers')
        ready = self.wait('cart_select')
        self.assertTrue(ready['context']['guided']['offer_evidence'])
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 3)
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_own_overlay_not_hidden_remains_waiting_with_a_clear_reason(self):
        self.task('JD')
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.fail_dispatch['OPEN_DISCOUNT_PANEL'] = {
            'ok': False, 'sent': False, 'error': 'overlay_not_hidden'}
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        self.assertIn('悬浮指引尚未收起，请稍后重试', waiting['manual_request']['instructions'])
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_manual_expansion_reads_the_current_panel_without_replaying_entry(self):
        waiting = self.obstructed()
        self.bridge.page = 'panel'
        self.choose(waiting, 'read_offers')
        ready = self.wait('cart_select')
        self.assertTrue(ready['context']['guided']['offer_evidence'])
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 2)

    def test_only_explicit_skip_advances_without_offer_evidence(self):
        waiting = self.obstructed()
        self.choose(waiting, 'skip_offers')
        ready = self.wait('cart_select')
        self.assertEqual(ready['context']['guided']['offer_status'], 'skipped')
        self.assertFalse(ready['context']['guided'].get('offer_evidence'))
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_uncertain_entry_is_not_replayed_even_after_explicit_retry(self):
        for sent in (True, None):
            with self.subTest(sent=sent):
                waiting = self.obstructed(sent)
                self.choose(waiting, 'picture_offers')
                self.wait('offers_wait')
                self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
                self.runtime.control(self.id, {'action': 'cancel'})
                self.bridge.operations.clear()
                self.bridge.page = 'app'

    def test_no_safe_entry_requires_a_choice_and_never_claims(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.unsafe = True
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        self.assertNotIn('OPEN_DISCOUNT_PANEL', self.bridge.operations)
        self.choose(waiting, 'skip_offers')
        self.wait('cart_select')
        self.assertFalse(any('CLAIM' in op or 'ADD_' in op for op in self.bridge.operations))

    def test_open_panel_without_saved_picture_does_not_silently_advance(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'panel'
        self.bridge.fail_picture = True
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        guide = waiting['context']['guided']
        self.assertTrue(guide['offer_scan_result']['opened'])
        self.assertEqual(guide['offer_scan_result']['frames'], 0)
        self.assertTrue(guide.get('offer_text_only'))
        self.assertEqual(self.bridge.page, 'panel')
        self.bridge.fail_picture = False
        self.choose(waiting, 'read_offers')
        self.assertTrue(self.wait('cart_select')['context']['guided']['offer_evidence'])

    def test_pause_resume_preserves_failed_offer_invitation(self):
        waiting = self.obstructed()
        self.runtime.control(self.id, {'action': 'pause'})
        self.runtime.control(self.id, {'action': 'resume'})
        resumed = self.wait('offers_wait')
        self.assertEqual(resumed['manual_request'], waiting['manual_request'])
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 2)


class ObscuredEntryRetryTests(unittest.TestCase):
    def test_unsent_obstruction_uses_one_fresh_picture_and_rechecks_target(self):
        runtime = RetryRuntime([{'ok': False, 'sent': False, 'error': 'input_point_obscured'},
                                {'ok': True, 'sent': True}])
        scan = runtime.scan()
        scan.find(runtime._guide_read(), None)
        self.assertEqual(len(runtime.sent), 2)
        self.assertTrue(runtime.captured)
        self.assertNotEqual(runtime.sent[0][1]['observation_id'], runtime.sent[1][1]['observation_id'])
        self.assertNotEqual(runtime.sent[0][0]['request_id'], runtime.sent[1][0]['request_id'])

    def test_same_point_obstructed_again_stops_after_one_relocation(self):
        runtime = RetryRuntime([{'ok': False, 'sent': False, 'error': 'input_point_obscured'}] * 3)
        runtime.scan().find(runtime._guide_read(), None)
        self.assertEqual(len(runtime.sent), 2)

    def test_relocation_without_a_fresh_picture_does_not_click_again(self):
        runtime = RetryRuntime([{'ok': False, 'sent': False, 'error': 'input_point_obscured'}])
        scan = runtime.scan()
        scan.probe = Mock(side_effect=lambda observation, scope: (observation, None))
        scan.find(runtime._guide_read(), None)
        self.assertEqual(len(runtime.sent), 1)
        self.assertEqual(scan.entry_result, 'obscured_retry_unpictured')


if __name__ == '__main__':
    unittest.main()
