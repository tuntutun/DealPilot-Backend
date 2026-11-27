"""A saved two-platform comparison cannot be reopened by a cart observer."""
import copy
import unittest

import test_guided_shopping as flow
from mobile_host import _overlay_task


class ComparisonCompletionTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown

    def make_task(self, side='TARGET', partial=False):
        self.id = self.store.create_task({'text': '示例商品', 'source_platform': 'TAOBAO_FAMILY'})['id']
        facts = {'quote_scope': 'user_selected_cart', 'selected_count': 1,
            'user_handoff': 'confirmed', 'image_row_ref': 'target-frame',
            'basket_total_minor': None if partial else 23900, 'cart_total_minor': None if partial else 23900,
            'selected_items': [], 'item_details_complete': False}
        guide = {'platform': 'JD' if side == 'TARGET' else 'TAOBAO_FAMILY', 'step': 'read_cart',
            'title': '示例商品', 'cart': facts, 'cart_ref': 'target-frame', 'cart_frame_ref': 'target-frame',
            'cart_selection_owner': 'user', 'user_cart_ack': 'confirmed', 'cart_observing': True,
            'cart_observation_requested': True, 'automatic_cart': False, 'dispatches': [],
            'offer_evidence': [{'ref': 'offer-frame'}], 'quote_pending': partial}
        source = {'platform': 'TAOBAO_FAMILY', 'cart_frame_ref': 'source-frame', 'cart_observing': True,
            'cart': {'quote_scope': 'user_selected_cart', 'selected_count': 1, 'basket_total_minor': 38000},
            'purchase': {'baseline': {'status': 'verified', 'amount_minor': 38000, 'observing': True}},
            'offer_evidence': [{'ref': 'source-offer'}]}
        context = {'guided': guide, 'runtime': {'side': side, 'serial': 'android-local', 'stage': 'guided'},
            'platform_reports': {'source': source} if side == 'TARGET' else {}}
        self.store.update_task(self.id, {'status': 'RUNNING', 'platform': guide['platform'],
            'side': side, 'context': context})
        directory = self.store.data_dir / 'tasks' / self.id
        directory.mkdir(parents=True, exist_ok=True)
        for name in ('source-frame', 'target-frame', 'offer-frame'):
            (directory / ('screen-' + name + '.png')).write_bytes(b'preserved evidence')
        return context

    def finish(self, context):
        self.runtime._guide_finish(self.id, context, self.runtime._flag(self.id)['generation'], '已保存本平台结果')
        return self.store.get_task(self.id)

    def test_both_reports_finish_stops_watch_releases_phone_and_preserves_evidence(self):
        context = self.make_task()
        done = self.finish(context)
        guide = done['context']['guided']
        self.assertEqual(done['status'], 'COMPLETED')
        self.assertFalse(guide['cart_observing'])
        self.assertFalse(guide['cart_observation_requested'])
        self.assertEqual(guide['result_actions']['buttons'], [])
        self.assertEqual(self.runtime._device_status['owner'], 'NONE')
        for side, amount, ref in [('source', 38000, 'source-frame'), ('target', 23900, 'target-frame')]:
            report = done['result']['platform_reports'][side]
            self.assertFalse(report['cart_observing'])
            self.assertFalse(report['purchase']['baseline']['observing'])
            self.assertEqual(report['purchase']['baseline']['amount_minor'], amount)
            self.assertEqual(report['cart_frame_ref'], ref)
            self.assertTrue((self.store.data_dir / 'tasks' / self.id / ('screen-' + ref + '.png')).is_file())
        self.assertEqual(done['result']['platform_reports']['target']['offer_evidence'], [{'ref': 'offer-frame'}])
        self.assertIsNone(_overlay_task(done))
        self.assertEqual(self.bridge.operations, [])

    def test_partial_platform_explicitly_finished_stops_without_inventing_a_quote(self):
        done = self.finish(self.make_task(partial=True))
        self.assertEqual(done['result']['quote_status'], 'incomplete')
        self.assertIsNone(done['result']['platform_reports']['target']['purchase']['baseline']['amount_minor'])
        self.assertFalse(done['context']['guided']['cart_observing'])
        self.assertIsNone(_overlay_task(done))

    def test_single_platform_keeps_only_explicit_compare_without_observation(self):
        done = self.finish(self.make_task(side='SOURCE'))
        self.assertFalse(done['context']['guided']['cart_observing'])
        self.assertIsNone(_overlay_task(done))
        self.assertIn('compare', [b['id'] for b in done['context']['guided']['result_actions']['buttons']])

    def test_single_platform_old_cart_observer_cannot_restart(self):
        done = self.finish(self.make_task(side='SOURCE'))
        for legacy in (False, True):
            context = copy.deepcopy(done['context'])
            if legacy:
                context['guided'].update(cart_observing=True, cart_observation_requested=True)
            self.store.update_task(self.id, {'context': context})
            with self.assertRaisesRegex(ValueError, '需要你明确开始'):
                self.runtime.control(self.id, {'action': 'guided_step', 'choice': 'read_cart',
                    'handoff_id': context['guided']['result_actions']['id'], 'actor': 'cart_observer'})
            self.assertEqual(self.store.get_task(self.id)['status'], 'COMPLETED')
            self.assertEqual(self.bridge.operations, [])

    def test_explicit_message_can_continue_only_saved_first_platform(self):
        context = self.make_task(side='SOURCE')
        context['target_platform'] = 'JD'
        done = self.finish(context)
        updated = self.runtime._conversation_continue_comparison(self.id)
        self.assertEqual(updated['status'], 'QUEUED')
        self.assertEqual(updated['side'], 'TARGET')
        self.assertEqual(updated['context']['guided']['step'], 'search')
        self.assertEqual(updated['context']['platform_reports']['source'], done['result']['platform_reports']['source'])
        self.assertEqual(self.bridge.operations, [])

    def test_already_queued_single_platform_observer_is_retired(self):
        done = self.finish(self.make_task(side='SOURCE'))
        context = copy.deepcopy(done['context'])
        context['guided'].update(step='read_cart', cart_observation_requested=True, cart_observing=True)
        self.store.update_task(self.id, {'status': 'RUNNING', 'context': context, 'result': None})
        self.runtime._run(self.id, self.runtime._flag(self.id)['generation'])
        closed = self.store.get_task(self.id)
        self.assertEqual(closed['status'], 'COMPLETED')
        self.assertIn('compare', [b['id'] for b in closed['context']['guided']['result_actions']['buttons']])
        self.assertEqual(self.bridge.pictures, [])
        self.assertEqual(self.bridge.operations, [])

    def test_stale_observer_cannot_reopen_new_or_legacy_completed_comparison(self):
        done = self.finish(self.make_task())
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                saved = copy.deepcopy(done)
                if legacy:
                    saved['context']['guided']['cart_observing'] = True
                    saved['context']['guided']['cart_observation_requested'] = True
                    self.store.update_task(self.id, {'context': saved['context']})
                self.assertIsNone(_overlay_task(saved))
                token = saved['context']['guided']['result_actions']['id']
                with self.assertRaisesRegex(ValueError, '本次任务已结束'):
                    self.runtime.control(self.id, {'action': 'guided_step', 'choice': 'read_cart',
                        'handoff_id': token, 'actor': 'cart_observer'})
                self.assertEqual(self.store.get_task(self.id)['status'], 'COMPLETED')
                self.assertNotIn(self.id, self.runtime._queue)
                self.assertEqual(self.bridge.operations, [])

    def test_old_manual_tokens_cannot_restart_a_completed_comparison(self):
        done = self.finish(self.make_task())
        for legacy in (False, True):
            context = copy.deepcopy(done['context'])
            if legacy:
                context['guided']['result_actions'] = {'id': 'legacy-invitation', 'buttons': [
                    {'id': choice, 'label': choice} for choice in ('refresh', 'follow', 'compare', 'read_cart')]}
            self.store.update_task(self.id, {'context': context})
            for choice in ('refresh', 'follow', 'compare', 'read_cart'):
                with self.subTest(legacy=legacy, choice=choice):
                    with self.assertRaisesRegex(ValueError, '回首页发起新任务'):
                        self.runtime.control(self.id, {'action': 'guided_step', 'choice': choice,
                            'handoff_id': context['guided']['result_actions']['id'], 'actor': 'user'})
                    current = self.store.get_task(self.id)
                    self.assertEqual(current['status'], 'COMPLETED')
                    self.assertEqual(current['result'], done['result'])
                    self.assertNotIn(self.id, self.runtime._queue)
                    self.assertEqual(self.bridge.operations, [])

    def test_resume_of_old_paused_observer_ends_without_reopening_cart_or_rewriting_quotes(self):
        done = self.finish(self.make_task())
        context = copy.deepcopy(done['context'])
        context['guided'].update(step='read_cart', cart_observing=True, cart_observation_requested=True)
        context['guided'].pop('result_actions')
        context['platform_reports']['target']['cart_observing'] = True
        context['platform_reports']['target']['purchase']['baseline']['observing'] = True
        self.store.update_task(self.id, {'status': 'PAUSED', 'context': context, 'result': None})
        before = copy.deepcopy(context['platform_reports'])
        resumed = self.runtime.control(self.id, {'action': 'resume'})
        self.assertEqual(resumed['status'], 'COMPLETED')
        self.assertFalse(resumed['context']['guided']['cart_observation_requested'])
        self.assertEqual(resumed['context']['guided']['result_actions']['buttons'], [])
        for report in before.values():
            report['cart_observing'] = False
            report['purchase']['baseline']['observing'] = False
        self.assertEqual(resumed['result']['platform_reports'], before)
        self.assertNotIn(self.id, self.runtime._queue)
        self.assertEqual(self.bridge.operations, [])
        self.assertEqual(self.runtime._device_status['owner'], 'NONE')
        self.assertIsNone(_overlay_task(resumed))

    def test_already_queued_legacy_observer_is_retired_before_any_phone_read(self):
        context = self.make_task()
        done = self.finish(context)
        context = copy.deepcopy(done['context'])
        context['guided'].update(step='read_cart', cart_observation_requested=True, cart_observing=True)
        self.store.update_task(self.id, {'status': 'RUNNING', 'context': context, 'result': None})
        self.runtime._run(self.id, self.runtime._flag(self.id)['generation'])
        self.assertEqual(self.store.get_task(self.id)['status'], 'COMPLETED')
        self.assertEqual(self.bridge.pictures, [])
        self.assertEqual(self.bridge.operations, [])

    def test_old_pending_report_keeps_saved_amount_evidence_without_becoming_verified(self):
        done = self.finish(self.make_task())
        context = copy.deepcopy(done['context'])
        context['guided'].update(step='read_cart', cart_observation_requested=True, quote_pending=True)
        report = context['platform_reports']['target']
        report['quote_pending'] = True
        report['purchase']['baseline'].update(status='pending', amount_minor=None, observing=True)
        self.store.update_task(self.id, {'status': 'PAUSED', 'context': context, 'result': None})
        closed = self.runtime.control(self.id, {'action': 'resume'})
        saved = closed['result']['platform_reports']['target']
        self.assertEqual(saved['cart']['basket_total_minor'], 23900)
        self.assertEqual(saved['cart_frame_ref'], 'target-frame')
        self.assertEqual(saved['purchase']['baseline']['status'], 'pending')
        self.assertIsNone(saved['purchase']['baseline']['amount_minor'])
        self.assertEqual(closed['result']['quote_status'], 'incomplete')
        self.assertEqual(self.bridge.operations, [])

    def test_closing_old_observer_does_not_release_a_different_tasks_phone(self):
        done = self.finish(self.make_task())
        context = copy.deepcopy(done['context'])
        context['guided'].update(step='read_cart', cart_observation_requested=True)
        self.store.update_task(self.id, {'status': 'PAUSED', 'context': context})
        self.runtime._active_task_id = 'another-task'
        self.runtime._device_status['owner'] = 'AGENT'
        closed = self.runtime.control(self.id, {'action': 'resume'})
        self.assertEqual(closed['status'], 'COMPLETED')
        self.assertEqual(self.runtime._active_task_id, 'another-task')
        self.assertEqual(self.runtime._device_status['owner'], 'AGENT')
        self.runtime._active_task_id = None


if __name__ == '__main__': unittest.main()
