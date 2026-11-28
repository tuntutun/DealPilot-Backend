"""A visible retry restarts one failed step and never acknowledges a manual step."""
import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_guided_shopping  # Configure the same production module paths as flow tests.
from guided_retry import retry_capability, retry_failed_step
from guided_shopping import GuidedShopping
from guided_readings import HandoffReadings
from mobile_host import _overlay_task, mobile_runtime_type
from store import Store


class RetryHarness(GuidedShopping):
    def __init__(self, store):
        self.store = store
        self._condition = threading.Condition(threading.RLock())
        self._stopping = threading.Event()
        self._archiving = set()
        self._active_task_id = None
        self._queue = []
        self._reading_jobs = set()
        self._renew = Mock()
        self._check = Mock()
        self.engine = Mock()
        self._owner = Mock()
        self.device = Mock()
        self.device.execute.return_value = {'ok': True, 'sent': True}

    def _save(self, task_id, context, generation, **patch):
        return self.store.update_task(task_id, {'context': context, **patch})


class CurrentStepRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'tasks', Path(self.tmp.name) / 'library')
        self.runtime = RetryHarness(self.store)
        task = self.store.create_task({'text': '已确认的手机', 'quantity': 1})
        self.id = task['id']
        self.store.update_task(self.id, {'status': 'ERROR', 'phase': 'DETAIL_OFFER', 'side': 'TARGET',
            'platform': 'JD', 'error': '优惠读取失败', 'context': {
                'runtime': {'stage': 'guided', 'side': 'TARGET', 'serial': 'test'},
                'demand': {'product_goal': '已确认的手机'},
                'platform_reports': {'source': {'platform': 'TAOBAO_FAMILY', 'cart': {'total_minor': 12345}}},
                'guided': {'step': 'read_offers', 'platform': 'JD', 'query': '已确认的手机',
                    'title': '用户选择的商品', 'command_id': 'old-command', 'reading_epoch': 'epoch',
                    'dispatches': ['OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH', 'OPEN_DISCOUNT_PANEL'],
                    'offer_evidence': [{'ref': 'existing-image'}], 'offers': [{'text': '满300减20'}]},
                'guided_readings': {'target': {
                    'offers': {'section': 'offers', 'ref': 'old-pending', 'state': 'pending'},
                    'offers:done': {'section': 'offers', 'ref': 'existing-image', 'state': 'read',
                                    'facts': {'offers': [{'text': '满300减20'}]}},
                    'detail': {'section': 'detail', 'ref': 'detail-pending', 'state': 'pending'}}}}})

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def task(self):
        return self.store.get_task(self.id)

    def change(self, status=None, step=None, **guide_patch):
        task = self.task()
        if step:
            task['context']['guided']['step'] = step
        task['context']['guided'].update(guide_patch)
        return self.store.update_task(self.id, {'context': task['context'], **({'status': status} if status else {})})

    def retry(self):
        return retry_failed_step(self.runtime, self.id, retry_capability(self.task())['token'])

    def handoff(self, step, choice, marked=True, ack=False):
        self.change('HUMAN_WAIT', step, **({'user_cart_ack': 'previous-user-confirmation',
                                         'cart_selection_owner': 'user'} if ack else {}))
        manual = {'id': 'failure-invitation', 'type': 'guided_shop', 'buttons': [{'id': choice}]}
        if marked:
            manual['retry_choice'] = choice
        return self.store.update_task(self.id, {'manual_request': manual, 'error': None})

    def test_offer_error_only_restarts_current_step_and_preserves_completed_data(self):
        before = self.task()
        result = self.retry()
        self.assertEqual(result['status'], 'QUEUED')
        self.assertEqual(result['phase'], before['phase'])
        self.assertEqual(result['side'], 'TARGET')
        self.assertEqual(result['context']['guided']['step'], 'read_offers')
        self.assertEqual(result['context']['demand'], before['context']['demand'])
        self.assertEqual(result['context']['platform_reports'], before['context']['platform_reports'])
        for field in ('title', 'query', 'offer_evidence', 'offers', 'dispatches'):
            self.assertEqual(result['context']['guided'][field], before['context']['guided'][field])
        reads = result['context']['guided_readings']['target']
        self.assertEqual(reads['offers']['state'], 'superseded')
        self.assertEqual(reads['offers:done'], before['context']['guided_readings']['target']['offers:done'])
        self.assertEqual(reads['detail']['state'], 'pending')
        self.runtime._renew.assert_called_once_with(self.id)
        self.assertEqual(self.runtime._queue, [self.id])

    def test_paused_running_finished_and_normal_manual_states_have_no_retry(self):
        for status in ('PAUSED', 'RUNNING', 'QUEUED', 'COMPLETED', 'CANCELLED'):
            self.change(status)
            self.assertIsNone(retry_capability(self.task()), status)
        for step, choice in [('pick', 'detail'), ('add', 'add_selected'), ('cart_select', 'confirm_cart'),
                            ('confirm_demand', 'confirm_search'), ('blocked', 'recover')]:
            self.handoff(step, choice, marked=False)
            self.assertIsNone(retry_capability(self.task()), step)

    def test_even_a_mislabelled_handoff_cannot_confirm_product_or_add(self):
        for step, choice in [('pick', 'detail'), ('add', 'add_selected'), ('blocked', 'recover')]:
            self.handoff(step, choice)
            self.assertIsNone(retry_capability(self.task()))
        self.handoff('cart_select', 'confirm_cart', ack=False)
        self.assertIsNone(retry_capability(self.task()))

    def test_duplicate_and_stale_requests_do_not_restart_again(self):
        token = retry_capability(self.task())['token']
        self.retry()
        with self.assertRaises(ValueError):
            retry_failed_step(self.runtime, self.id, token)
        self.change('ERROR')
        self.assertNotEqual(retry_capability(self.task())['token'], token)
        with self.assertRaises(ValueError):
            retry_failed_step(self.runtime, self.id, token)
        self.runtime._renew.assert_called_once()
        self.assertEqual(self.runtime._queue, [self.id])
        self.retry()
        self.assertEqual(self.runtime._renew.call_count, 2)
        self.assertEqual(self.runtime._queue, [self.id])

    def test_changed_step_rejects_displayed_token(self):
        token = retry_capability(self.task())['token']
        self.change(step='search')
        with self.assertRaises(ValueError):
            retry_failed_step(self.runtime, self.id, token)
        self.assertEqual(self.task()['status'], 'ERROR')
        self.runtime._renew.assert_not_called()

    def test_same_error_after_an_existing_resume_has_a_new_failure_token(self):
        token = retry_capability(self.task())['token']
        self.change(resume_attempt_id='new-resume-attempt')
        self.assertNotEqual(retry_capability(self.task())['token'], token)
        with self.assertRaises(ValueError):
            retry_failed_step(self.runtime, self.id, token)
        self.runtime._renew.assert_not_called()

    def test_finished_current_platform_cannot_be_reopened(self):
        task = self.task()
        task['context']['platform_reports']['target'] = {'platform': 'JD'}
        self.store.update_task(self.id, {'context': task['context']})
        self.assertIsNone(retry_capability(self.task()))
        with self.assertRaises(ValueError):
            retry_failed_step(self.runtime, self.id, 'old-token')

    def test_other_phone_owner_and_archived_task_are_rejected(self):
        other = self.store.create_task({'text': 'other'})
        self.store.update_task(other['id'], {'status': 'RUNNING'})
        self.runtime._active_task_id = other['id']
        with self.assertRaises(ValueError):
            self.retry()
        self.runtime._active_task_id = None
        self.runtime._archiving.add(self.id)
        with self.assertRaises(ValueError):
            self.retry()
        self.runtime._renew.assert_not_called()

    def test_error_cart_requires_previous_user_ack_and_never_adds(self):
        self.change(step='picture_cart')
        self.assertIsNone(retry_capability(self.task()))
        self.change(user_cart_ack='user-ack', cart_selection_owner='user', cart_ref='old-cart',
                    add_evidence={'dispatch': 'sent', 'spec': '256GB'})
        result = self.retry()
        guide = result['context']['guided']
        self.assertEqual(guide['step'], 'picture_cart')
        self.assertEqual(guide['user_cart_ack'], 'user-ack')
        self.assertEqual(guide['cart_ref'], 'old-cart')
        self.assertEqual(guide['add_evidence'], {'dispatch': 'sent', 'spec': '256GB'})
        self.assertFalse(guide['automatic_cart'])
        self.assertFalse(guide['from_add'])
        self.runtime.device.execute.assert_not_called()

    def test_explicit_offer_failure_uses_current_handoff_and_fresh_attempt(self):
        self.handoff('offers_wait', 'picture_offers')
        before = self.task()['context']['guided']['offer_evidence']
        result = self.retry()
        self.assertEqual(result['context']['guided']['step'], 'picture_offers')
        self.assertEqual(result['context']['guided']['offer_evidence'], before)
        self.assertIsNone(result['manual_request'])
        self.assertEqual(result['context']['guided_readings']['target']['offers']['state'], 'superseded')

    def test_explicit_cart_failure_only_rereads_already_selected_cart(self):
        for step, choice in [('cart_select', 'confirm_cart'), ('cart_review', 'reread_cart')]:
            with self.subTest(step=step):
                self.handoff(step, choice, ack=True)
                result = self.retry()
                self.assertEqual(result['context']['guided']['step'], 'picture_cart')
                self.assertFalse(result['context']['guided']['automatic_cart'])
                self.runtime.device.execute.assert_not_called()

    def test_background_cart_failure_exposes_the_same_current_step_retry(self):
        self.change('HUMAN_WAIT', 'cart_reading', user_cart_ack='user-ack',
                    cart_selection_owner='user', cart_frame_ref='failed-cart')
        task = self.task()
        task['context']['guided_readings']['target']['cart'] = {
            'section': 'cart', 'ref': 'failed-cart', 'state': 'unreadable',
            'native': {'facts': {}}, 'facts': {}}
        self.store.update_task(self.id, {'context': task['context'], 'manual_request': None, 'error': None})
        self.runtime._settle_cart_reading(self.id, 'target', 'failed-cart')
        failure = self.task()
        self.assertEqual(failure['context']['guided']['step'], 'cart_review')
        self.assertEqual(failure['manual_request']['retry_choice'], 'reread_cart')
        capability = retry_capability(failure)
        self.assertEqual(capability['choice'], 'reread_cart')
        retried = self.retry()
        self.assertEqual(retried['context']['guided']['step'], 'picture_cart')
        self.assertEqual(retried['context']['platform_reports'], task['context']['platform_reports'])
        self.assertFalse(retried['context']['guided']['automatic_cart'])
        self.runtime.device.execute.assert_not_called()

    def test_search_retry_keeps_query_and_completed_platform_but_resets_its_dispatch_budget(self):
        self.change(step='search', search_attempts={'OPEN_SEARCH': 3}, search_submission={'query': 'old'})
        result = self.retry()
        guide = result['context']['guided']
        self.assertEqual(guide['query'], '已确认的手机')
        self.assertNotIn('OPEN_SEARCH', guide['dispatches'])
        self.assertIn('OPEN_DISCOUNT_PANEL', guide['dispatches'])
        self.assertNotIn('search_attempts', guide)
        self.assertNotIn('search_submission', guide)
        self.assertEqual(result['context']['platform_reports']['source']['cart']['total_minor'], 12345)

    def test_retry_runs_offer_step_without_search_demand_or_restore(self):
        result = self.retry()
        r = self.runtime
        r._conversation_run = Mock(return_value=False)
        r._resume_readings = Mock()
        r._serial = Mock(return_value='test')
        r._guide_read = Mock(return_value={'package': test_guided_shopping.JD})
        r._guide_detail = Mock()
        r._guide_search = Mock()
        r._guide_demand = Mock()
        r._guide_restore = Mock()
        r._run(self.id, 1)
        r._guide_detail.assert_called_once()
        r._guide_search.assert_not_called()
        r._guide_demand.assert_not_called()
        r._guide_restore.assert_not_called()
        self.assertEqual(r._guide_detail.call_args.args[1]['guided']['step'], result['context']['guided']['step'])

    def test_old_inflight_image_result_cannot_publish_after_explicit_retry(self):
        self.change(step='picture_cart', user_cart_ack='user-ack', cart_selection_owner='user')
        task = self.task()
        reading = {'section': 'cart', 'ref': 'old-cart', 'state': 'pending', 'platform': 'JD',
                   'native': {'user_cart': True, 'facts': {}}, 'width': 500, 'height': 1000}
        task['context']['guided_readings']['target']['cart'] = reading
        self.store.update_task(self.id, {'context': task['context']})
        entered, release = threading.Event(), threading.Event()
        def delayed(*args):
            entered.set()
            release.wait(3)
            return {'target_total_minor': 99999}
        key = (self.id, 'target', 'cart', 'old-cart')
        self.runtime._reading_jobs.add(key)
        with patch('guided_user_cart.read_items_later', side_effect=delayed):
            thread = threading.Thread(target=HandoffReadings._read_saved,
                args=(self.runtime, key, {**copy.deepcopy(reading), 'reading_epoch': 'epoch'}))
            thread.start()
            self.assertTrue(entered.wait(2))
            self.retry()
            release.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
        saved = self.task()['context']['guided_readings']['target']['cart']
        self.assertEqual(saved['state'], 'superseded')
        self.assertNotIn('facts', saved)
        self.assertNotIn(key, self.runtime._reading_jobs)

    def test_overlay_exports_capability_and_new_command_never_calls_resume(self):
        self.assertEqual(_overlay_task(self.task())['retry_current_step']['step'], 'read_offers')
        class Base:
            __init__ = RetryHarness.__init__
        kind = mobile_runtime_type(Base, Mock())
        runtime = kind(self.store)
        runtime._guide_restore = Mock(side_effect=AssertionError('must not restore/resume'))
        result = runtime.control(self.id, {'action': 'retry_step', 'token': retry_capability(self.task())['token']})
        self.assertEqual(result['status'], 'QUEUED')
        runtime._guide_restore.assert_not_called()

    def test_new_explicit_attempt_rebinds_readonly_action_but_same_attempt_does_not_repeat(self):
        self.retry()
        context = self.task()['context']
        observation = {'observation_id': 'fresh-current-page'}
        action = {'type': 'tap', 'native_intent': 'OPEN_DISCOUNT_PANEL'}
        self.assertTrue(self.runtime._guide_action(self.id, context, 1, observation, action))
        self.assertFalse(self.runtime._guide_action(self.id, context, 1, observation, action))
        request = self.runtime.device.execute.call_args.args[2]
        self.assertIn(':step-retry:', request['request_id'])
        self.assertEqual(self.runtime.device.execute.call_count, 1)

    def test_explicit_retry_keeps_unsent_target_relocation_within_the_current_step(self):
        from test_offer_retry_060 import RetryRuntime
        r = RetryRuntime([{'ok': False, 'sent': False, 'error': 'target_changed'},
                          {'ok': True, 'sent': True}])
        r.context['guided'].update(step_retry_id='explicit-retry', step_retry_stage='detail')
        obs, _ = r.scan().find(r._guide_read(), None)
        self.assertEqual(len(r.sent), 2)
        self.assertTrue(any(t['text'] == '优惠明细' for t in obs['targets']))
        self.assertNotEqual(r.sent[0][0]['request_id'], r.sent[1][0]['request_id'])
        self.assertTrue(r.context['guided']['last_offer_action']['accepted'])


if __name__ == '__main__':
    unittest.main()
