"""Entry attribution uses this scan's actual dispatch and existing page proof only."""
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping as flow
import test_offer_failure_handoff_079 as failure
import test_offer_handoff_097 as saved
import test_offer_semantic_071 as semantic
from test_offer_semantic_071 import answer, control
from guided_offer_scan import OfferScan


class EntryBridgeTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    semantic_reader = flow.GuidedFlowTests.semantic_reader
    obstructed = failure.OfferFailureHandoffTests.obstructed

    def assert_mode(self, task, expected):
        self.assertEqual(task['context']['guided']['offer_entry_mode'], expected)
        events = [e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_OFFER_COVERAGE']
        self.assertEqual(events[-1]['data']['entry_mode'], expected)

    def test_native_open_has_new_accepted_receipt_and_confirmed_page(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        task = self.wait('cart_select')
        self.assert_mode(task, 'native_action_verified')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
        self.assertEqual(self.bridge.operations.count('CLOSE_OFFER_VIEW'), 1)
        self.assertNotIn('BROWSE_OFFER_READONLY', self.bridge.operations)
        self.assertNotIn('OPEN_CART', self.bridge.operations)
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)

    def test_user_opens_panel_before_handoff_agent_only_reads_and_closes(self):
        self.task('JD')
        pick = self.wait('pick')
        before = len(self.bridge.operations)
        self.bridge.page = 'panel'  # The user's operation, not an Agent dispatch.
        self.choose(pick, 'detail')
        self.assert_mode(self.wait('cart_select'), 'already_open')
        self.assertEqual(self.bridge.operations[before:], ['CLOSE_OFFER_VIEW'])

    def test_manual_retry_does_not_reuse_rejected_entry_or_call_it_success(self):
        failed = self.obstructed()
        self.assert_mode(failed, 'unopened')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 2)
        before = len(self.bridge.operations)
        self.bridge.page = 'panel'
        self.choose(failed, 'read_offers')
        self.assert_mode(self.wait('cart_select'), 'already_open')
        self.assertEqual(self.bridge.operations[before:], ['CLOSE_OFFER_VIEW'])

    def test_explicit_retry_attributes_only_the_new_successful_dispatch(self):
        failed = self.obstructed()
        self.assert_mode(failed, 'unopened')
        del self.bridge.fail_dispatch['OPEN_DISCOUNT_PANEL']
        self.choose(failed, 'picture_offers')
        self.assert_mode(self.wait('cart_select'), 'native_action_verified')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 3)
        self.assertEqual(self.bridge.operations.count('CLOSE_OFFER_VIEW'), 1)
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_accepted_click_without_open_page_is_not_native_success(self):
        self.bridge.hold_panel = True
        self.task('JD', 'https://item.jd.com/123456.html')
        self.assert_mode(self.wait('offers_wait'), 'unopened')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
        self.assertNotIn('BROWSE_OFFER_READONLY', self.bridge.operations)


class SavedImageEntryTests(unittest.TestCase):
    setUp = saved.ManualOfferHandoffTests.setUp

    def test_manual_image_binding_ignores_old_visual_success_receipts(self):
        guide = self.context['guided']
        guide['offer_entry_mode'] = 'visual_action_verified'
        guide['last_offer_action'] = {'key': 'old', 'source': 'old-frame',
                                     'intent': 'BROWSE_OFFER_READONLY', 'sent': True, 'accepted': True}
        guide['semantic_offer_browse'] = {guide['command_id']: {
            'attempts': [{'state': 'verified', 'key': 'old', 'digest': 'old-digest'}],
            'inspections': {'old-frame': {'valid': True, 'frame_ref': 'old-frame'}}, 'stopped': False}}
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        scan.run(self.frame, self.frame)
        self.assertEqual(guide['offer_entry_mode'], 'already_open')
        self.assertEqual(guide['offer_scan_result'],
                         {'opened': True, 'frames': 1, 'needs_manual_recovery': False, 'entry_result': None})
        self.assertEqual(self.runtime._guide_action.call_args.args[4]['native_intent'], 'SCROLL_OFFER_CONTENT')
        self.assertEqual(guide['offer_coverage'], 'partial')
        self.runtime._guide_read.assert_not_called()
        self.runtime.engine.call.assert_not_called()
        self.assertEqual(self.runtime._queue_reading.call_count, 1)


class SemanticEntryTests(unittest.TestCase):
    setUp = semantic.SemanticOfferTests.setUp
    frame = semantic.SemanticOfferTests.frame

    def run_scan(self, replies, *, accepted=True, sent=True, prior=None):
        first, after = self.frame(), self.frame('opened', 'red')
        if prior:
            self.context['guided'].update(prior)
        self.runtime.engine.call.side_effect = replies
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        # Images and model responses are test fixtures; production reservation,
        # receipt validation, transition verification and scan.action all run.
        scan.capture = Mock(side_effect=[(first, first), (after, after)])
        scan.read = Mock(return_value=after)

        def dispatch(task, context, generation, observation, action, *, key):
            context['guided']['last_offer_action'] = {
                'key': key, 'source': observation['observation_id'],
                'intent': action['native_intent'], 'sent': sent, 'accepted': accepted}
            return accepted

        self.runtime._guide_action.side_effect = dispatch
        with patch('guided_offer_scan.pages.page', return_value='PRODUCT_DETAIL'):
            scan.run(first, first)
        return scan

    @staticmethod
    def open_reply():
        return answer('f1', control('OPEN_OFFERS', '展开'), page_kind='PRODUCT_DETAIL', offer_regions=[])

    @staticmethod
    def after_reply(result='ACHIEVED'):
        return answer('opened', verification={'before_ref': 'f1', 'purpose': 'OPEN_OFFERS',
                                              'result': result, 'reason': '测试页面核验'})

    def assert_mode(self, expected):
        self.assertEqual(self.context['guided']['offer_entry_mode'], expected)
        events = [call for call in self.runtime.store.event.call_args_list
                  if call.args[1] == 'GUIDED_OFFER_COVERAGE']
        self.assertEqual(events[-1].kwargs['data']['entry_mode'], expected)

    def test_visual_open_requires_one_sent_action_and_fresh_verified_postimage(self):
        scan = self.run_scan([self.open_reply(), self.after_reply()])
        self.assert_mode('visual_action_verified')
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.runtime.engine.call.call_count, 2)
        self.assertEqual(scan.capture.call_count, 2)
        self.assertEqual(scan.semantic.state['attempts'][0]['state'], 'verified')
        self.assertEqual(self.context['guided']['offer_scan_result'],
                         {'opened': True, 'frames': 1, 'needs_manual_recovery': False,
                          'entry_result': 'entry_not_found'})

    def test_inspection_that_only_recognizes_existing_panel_is_already_open(self):
        self.run_scan([answer('f1')])
        self.assert_mode('already_open')
        self.runtime._guide_action.assert_not_called()
        self.assertEqual(self.runtime.engine.call.call_count, 1)

    def test_inspection_without_opening_does_not_inherit_previous_success(self):
        self.run_scan([answer('f1', page_kind='PRODUCT_DETAIL', offer_regions=[])],
                      prior={'offer_entry_mode': 'visual_action_verified'})
        self.assert_mode('unopened')
        self.runtime._guide_action.assert_not_called()
        self.assertEqual(self.runtime.engine.call.call_count, 1)

    def test_rejected_visual_action_is_not_a_success(self):
        self.run_scan([self.open_reply()], accepted=False, sent=False)
        self.assert_mode('unopened')
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.runtime.engine.call.call_count, 1)

    def test_panel_after_unverified_transition_keeps_unknown_origin(self):
        self.run_scan([self.open_reply(), self.after_reply('UNKNOWN')])
        self.assert_mode('unknown')
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.runtime.engine.call.call_count, 2)

    def test_confirmed_picture_with_uncertain_sent_receipt_does_not_get_credit(self):
        self.run_scan([self.open_reply(), self.after_reply()], sent=None)
        self.assert_mode('unknown')
        self.assertEqual(self.runtime._guide_action.call_count, 1)
        self.assertEqual(self.runtime.engine.call.call_count, 2)


if __name__ == '__main__':
    unittest.main()
