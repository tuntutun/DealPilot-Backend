"""Native overlay submissions use the real conversation worker and task lifecycle."""
import copy
import json
import threading
import unittest
from unittest.mock import patch

import test_conversation_intent as conversation
import mobile_host


class OverlayMessageTests(unittest.TestCase):
    setUp = conversation.ConversationTests.setUp
    tearDown = conversation.ConversationTests.tearDown
    semantic_reader = conversation.ConversationTests.semantic_reader
    setup_intent = conversation.ConversationTests.setup_intent
    create = conversation.ConversationTests.create
    until = conversation.ConversationTests.until
    ready = conversation.ConversationTests.ready

    def prepare(self):
        self.setup_intent()
        self.create()
        self.ready()
        self.runtime.control(self.id, {'action': 'pause'})
        self.intent.reset_mock()
        self.demand.reset_mock()
        self.intent.return_value['data'].update(intent='answer', resolved_request='', reply='已保留当前需求。')

    def send(self, text='看看刚才的结果', request='overlay-one', task_id=None):
        with patch.object(mobile_host, '_host', {'runtime': self.runtime, 'store': self.store}):
            return json.loads(mobile_host.message_task(task_id or self.id, request, text))

    def settled(self):
        return self.until(lambda t: not t['conversation'].get('pending'))

    def test_pause_must_be_persisted_before_accepting_and_empty_text_is_not_a_message(self):
        self.prepare()
        before = copy.deepcopy(self.store.get_task(self.id)['conversation'])
        self.runtime.control(self.id, {'action': 'resume'})
        self.assertFalse(self.send()['accepted'])
        self.runtime.control(self.id, {'action': 'pause'})
        for text, request in [('   ', 'empty'), ('x' * 20001, 'long'), ('补充', '../request')]:
            self.assertFalse(self.send(text, request)['accepted'])
        self.assertEqual(self.store.get_task(self.id)['conversation'], before)
        self.intent.assert_not_called()

    def test_other_active_task_archived_deleted_and_ended_tasks_reject_new_submission(self):
        self.prepare()
        with self.runtime._condition:
            self.runtime._active_task_id = 'different-task'
            self.assertFalse(self.send()['accepted'])
            self.runtime._active_task_id = self.id
        self.store.set_task_archived(self.id, True)
        self.assertFalse(self.send()['accepted'])
        self.store.set_task_archived(self.id, False)
        self.assertFalse(self.send(task_id='deleted-task')['accepted'])
        self.runtime.control(self.id, {'action': 'cancel'})
        self.assertFalse(self.send()['accepted'])
        self.intent.assert_not_called()

    def test_accepted_message_uses_five_rounds_and_same_request_retry_is_idempotent(self):
        self.prepare()
        task = self.store.get_task(self.id)
        task['conversation']['turns'] = [{'id': str(i), 'user': {'text': '需求' + str(i)},
            'assistant': {'text': '回复' + str(i)}} for i in range(8)]
        self.store.update_task(self.id, {'conversation': task['conversation']})
        entered, release = threading.Event(), threading.Event()
        answer = copy.deepcopy(self.intent.return_value)
        self.intent.side_effect = lambda *a, **k: (entered.set(), release.wait(2), answer)[-1]
        try:
            ack = self.send('积分能抵多少？')
            self.assertEqual((ack['accepted'], ack['task_id'], ack['request_id']), (True, self.id, 'overlay-one'))
            self.assertTrue(entered.wait(1))
            retry = self.send('积分能抵多少？')
            self.assertTrue(retry['accepted'])
            self.assertFalse(self.send('换了一条消息')['accepted'])
            self.assertEqual(len(self.store.get_task(self.id)['conversation']['turns']), 9)
            args = self.intent.call_args.args[2]
            self.assertEqual([row['user'] for row in args['history']], ['需求3', '需求4', '需求5', '需求6', '需求7'])
            self.assertEqual(args['latest_message'], '积分能抵多少？')
            self.assertFalse(args['web_search'])
            self.assertEqual(self.bridge.operations, [])
        finally:
            release.set()
        self.settled()
        self.assertEqual(self.intent.call_count, 1)
        self.demand.assert_not_called()

    def test_spec_change_preserves_old_results_and_requires_fresh_confirmation(self):
        self.prepare()
        old = self.store.get_task(self.id)
        old['context']['platform_reports'] = {'source': {'platform': 'JD', 'amount': 299}}
        self.store.update_task(self.id, {'context': old['context'], 'result': {'amount': 299}})
        self.intent.return_value['data'].update(intent='modify', resolved_request='手机 512G')
        self.assertTrue(self.send('改成512G')['accepted'])
        task = self.ready()
        self.assertEqual(task['input']['text'], '手机 512G')
        self.assertIsNone(task['result'])
        self.assertEqual(task['conversation']['turns'][-1]['previous_result']['result'], {'amount': 299})
        self.assertNotIn('platform_reports', task['context'])
        self.assertEqual(self.bridge.operations, [])

    def test_new_task_keeps_old_report_and_late_retry_cannot_submit_to_replacement(self):
        self.prepare()
        self.store.update_task(self.id, {'result': {'amount': 299}})
        self.intent.return_value['data'].update(intent='new_task', resolved_request='咖啡机')
        self.assertTrue(self.send('再看下咖啡机')['accepted'])
        old = self.until(lambda t: t['conversation']['active_task_id'] != self.id)
        new_id = old['conversation']['active_task_id']
        self.assertEqual(old['status'], 'CANCELLED')
        self.assertEqual(old['result'], {'amount': 299})
        self.assertTrue(self.send('再看下咖啡机')['accepted'])
        self.assertEqual(self.intent.call_count, 1)
        self.assertFalse(self.send('旧窗口再修改', 'different-request')['accepted'])
        self.assertEqual(self.store.get_task(new_id)['input']['text'], '咖啡机')

    def test_model_failure_keeps_accepted_message_for_existing_retry_path(self):
        self.prepare()
        self.intent.side_effect = RuntimeError('测试模型暂时不可用')
        self.assertTrue(self.send()['accepted'])
        failed = self.until(lambda t: t['status'] == 'ERROR')
        self.assertEqual(failed['conversation']['pending']['request_id'], 'overlay-one')
        self.assertTrue(self.send()['accepted'])
        self.assertEqual(self.intent.call_count, 1)
        self.intent.side_effect = None
        self.runtime.control(self.id, {'action': 'resume'})
        self.settled()
        self.assertEqual(len(self.store.get_task(self.id)['conversation']['turns']), 2)
        self.demand.assert_not_called()

    def test_stopped_error_accepts_a_new_user_modification_without_resuming_old_attempt(self):
        self.prepare()
        self.intent.side_effect = RuntimeError('测试模型暂时不可用')
        self.assertTrue(self.send('先看看当前结果')['accepted'])
        self.until(lambda t: t['status'] == 'ERROR')
        self.assertEqual(self.intent.call_count, 1)
        self.intent.side_effect = None
        self.intent.return_value['data'].update(intent='modify', resolved_request='手机 512G')
        self.assertTrue(self.send('改为512G再看', 'edit-stopped-error')['accepted'])
        task = self.ready()
        self.assertEqual(task['input']['text'], '手机 512G')
        self.assertEqual(task['conversation']['turns'][-2]['state'], 'superseded')
        self.assertEqual(task['conversation']['turns'][-1]['request_id'], 'edit-stopped-error')
        self.assertEqual(self.intent.call_count, 2)
        self.assertEqual(self.bridge.operations, [])

    def test_explicit_model_confirmed_stop_uses_cancel_and_keeps_evidence(self):
        self.prepare()
        directory = self.store.data_dir / 'tasks' / self.id
        directory.mkdir(parents=True, exist_ok=True)
        evidence = directory / 'previous.png'
        evidence.write_bytes(b'previous evidence')
        self.store.update_task(self.id, {'result': {'amount': 25999}})
        self.intent.return_value['data'].update(intent='cancel_task', cancel_authorization='explicit_current_task')
        self.assertTrue(self.send('结束这次任务')['accepted'])
        task = self.until(lambda t: t['status'] == 'CANCELLED')
        self.assertEqual(task['conversation']['decision']['intent'], 'cancel_task')
        self.assertIsNone(task['conversation']['pending'])
        self.assertEqual(task['result']['amount'], 25999)
        self.assertTrue(evidence.exists())
        self.assertIsNone(mobile_host._overlay_task(task))
        self.assertEqual(self.bridge.operations, [])
        self.demand.assert_not_called()

    def test_unconfirmed_or_negated_stop_never_cancels(self):
        self.prepare()
        for index, (message, authorization) in enumerate([
            ('我不确定要不要结束', 'unclear'), ('不要终止任务', 'not_requested'),
            ('怎么终止任务？', 'not_requested'), ('结束那个', None),
        ]):
            with self.subTest(message=message):
                self.intent.return_value['data'].update(intent='cancel_task')
                self.intent.return_value['data'].pop('cancel_authorization', None)
                if authorization is not None:
                    self.intent.return_value['data']['cancel_authorization'] = authorization
                self.runtime.control(self.id, {'action': 'pause'})
                self.assertTrue(self.send(message, 'uncertain-' + str(index))['accepted'])
                task = self.settled()
                self.assertNotEqual(task['status'], 'CANCELLED')
                self.assertEqual(task['conversation']['decision']['intent'], 'clarify')
        self.demand.assert_not_called()

    def test_unclear_stop_keeps_original_pick_invitation_and_explicit_continue_restores_it(self):
        self.prepare()
        self.runtime.control(self.id, {'action': 'resume'})
        conversation.fixtures.GuidedFlowTests.choose(self, self.ready(), 'confirm_search')
        pick = self.until(lambda t: t['status'] == 'HUMAN_WAIT' and t['context']['guided']['step'] == 'pick')
        self.runtime.control(self.id, {'action': 'pause'})
        operations = list(self.bridge.operations)
        self.intent.return_value['data'].update(intent='clarify', cancel_authorization='unclear')
        self.assertTrue(self.send('要不要结束？')['accepted'])
        paused = self.settled()
        self.assertEqual(paused['status'], 'PAUSED')
        self.assertEqual(paused['manual_request'], pick['manual_request'])
        self.intent.return_value['data'].update(intent='continue_task', cancel_authorization='not_requested')
        self.assertTrue(self.send('不结束，继续刚才的任务', 'resume-original')['accepted'])
        resumed = self.until(lambda t: t['status'] == 'HUMAN_WAIT' and not t['conversation'].get('pending'))
        self.assertEqual(resumed['manual_request']['id'], pick['manual_request']['id'])
        self.assertEqual(resumed['context']['guided']['step'], 'pick')
        self.assertEqual(self.bridge.operations, operations)

    def test_stop_uncertainty_cannot_trigger_the_one_round_auto_search_policy(self):
        self.prepare()
        task = self.store.get_task(self.id)
        task['conversation']['demand_preparation'] = {'asked_rounds': 1, 'known_request': '手机 256G'}
        self.store.update_task(self.id, {'conversation': task['conversation']})
        self.intent.return_value['data'].update(intent='clarify', cancel_authorization='unclear', resolved_request='手机 256G')
        self.assertTrue(self.send('还要不要继续这次比价？')['accepted'])
        task = self.settled()
        self.assertEqual(task['status'], 'PAUSED')
        self.assertEqual(task['conversation']['decision']['intent'], 'clarify')
        self.assertEqual(task['conversation']['demand_preparation']['known_request'], '手机 256G')
        self.demand.assert_not_called()
        self.assertEqual(self.bridge.operations, [])

    def test_late_cancel_decision_cannot_override_pause_or_new_message(self):
        self.prepare()
        entered, release = threading.Event(), threading.Event()
        answer = copy.deepcopy(self.intent.return_value)
        answer['data'].update(intent='cancel_task', cancel_authorization='explicit_current_task')
        self.intent.side_effect = lambda *a, **k: (entered.set(), release.wait(2), answer)[-1]
        try:
            self.assertTrue(self.send('终止这次')['accepted'])
            self.assertTrue(entered.wait(1))
            self.runtime.control(self.id, {'action': 'pause'})
            self.assertTrue(self.send('等等，不要终止', 'keep-task')['accepted'])
            self.intent.side_effect = None
        finally:
            release.set()
        task = self.settled()
        self.assertEqual(task['status'], 'PAUSED')
        self.assertEqual(task['conversation']['turns'][-2]['state'], 'superseded')
        self.assertEqual(task['conversation']['decision']['intent'], 'answer')
        self.demand.assert_not_called()


class OverlayIntentTransportTests(unittest.TestCase):
    setUp = conversation.IntentTransportTests.setUp
    tearDown = conversation.IntentTransportTests.tearDown

    def test_doubao_schema_carries_explicit_stop_authorization_and_no_web_search(self):
        answer = {'intent': 'cancel_task', 'reply': '结束当前任务。', 'resolved_request': '',
                  'quantity': 1, 'source_platform': 'AUTO', 'product_url': '',
                  'cancel_authorization': 'explicit_current_task'}
        self.responses.append(answer)
        result = self.engine.call('demand', self.task['id'], {'subtask': 'conversation_intent',
            'history': [], 'latest_message': '结束当前任务', 'current_task': {'status': 'PAUSED'},
            'observed_result': {}, 'initial': False})
        request = self.requests[0]
        self.assertEqual(result['data'], answer)
        self.assertFalse(request['web_search'])
        self.assertIn('cancel_task', request['schema']['properties']['intent']['enum'])
        self.assertEqual(request['schema']['properties']['cancel_authorization']['enum'],
                         ['explicit_current_task', 'unclear', 'not_requested'])


if __name__ == '__main__':
    unittest.main()
