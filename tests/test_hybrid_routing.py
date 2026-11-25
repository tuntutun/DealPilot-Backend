"""Missing search setup is a handoff; sourced Ark search is structured by Doubao."""
import json
import copy
import unittest
from unittest import mock

import test_mobile_host as fixture
from ark_search_fixture import search_response
from dealpilot_algorithm.workflow import AlgorithmWorkflow
from mobile_host import MobileBridgeError, _rpc


class SearchSetupTests(unittest.TestCase):
    def test_missing_search_configuration_waits_without_model_or_phone_calls(self):
        flow = AlgorithmWorkflow()
        flow.store = mock.Mock()
        flow.store.get_task.return_value = {'input': {'text': '最新款笔记本'}}
        flow.engine = mock.Mock(supports_goal_options=True, supports_web_research=True)
        flow.engine.research_configuration_required.return_value = True
        flow._call, flow._human = mock.Mock(), mock.Mock()
        flow._demand('task', {}, 0)
        flow._call.assert_not_called()
        self.assertEqual(flow._human.call_args.args[3], 'configure_search')
        self.assertEqual(flow._human.call_args.args[-1], 'demand')
        self.assertIn('豆包', flow._human.call_args.args[5])

    def test_native_configuration_error_keeps_its_type(self):
        bridge = mock.Mock()
        bridge.request.return_value = json.dumps({'ok': False, 'error': 'MISSING_SEARCH_CONFIG',
            'error_kind': 'research_configuration', 'message': '请配置豆包联网搜索'})
        with self.assertRaises(MobileBridgeError) as caught:
            _rpc(bridge, 'model', {})
        self.assertEqual(caught.exception.error_kind, 'research_configuration')

    def test_configuration_changed_during_call_still_hands_off_instead_of_failing(self):
        flow = AlgorithmWorkflow()
        flow.store = mock.Mock()
        flow.store.get_task.return_value = {'input': {'text': '最新款笔记本'}}
        flow.engine = mock.Mock(supports_goal_options=True, supports_web_research=True)
        flow.engine.research_configuration_required.return_value = False
        flow._call = mock.Mock(side_effect=MobileBridgeError('请配置豆包', 'research_configuration'))
        flow._human = mock.Mock()
        flow._demand('task', {}, 0)
        flow._call.assert_called_once()
        self.assertEqual(flow._human.call_args.args[3], 'configure_search')


class HybridEvidenceTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def test_guided_search_is_one_doubao_call_with_ark_web_search(self):
        answer = {'status': 'SUCCESS', 'summary': '按共同品类搜索', 'evidence_refs': [],
                  'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '耳机',
                  'source_platform': 'UNKNOWN', 'search_query': '耳机', 'requirements': [], 'unknowns': []}}
        calls = []
        def respond(bridge, method, payload):
            calls.append((payload['response_mode'], payload['web_search']))
            self.assertNotIn('product_options', payload['schema']['properties']['data']['properties'])
            return {'content': json.dumps(answer), 'research_response': search_response(json.dumps(answer))}
        with mock.patch('mobile_host._rpc', side_effect=respond):
            result = self.engine.call('demand', self.task['id'],
                                      {'subtask': 'prepare_platform_search', 'web_search': True,
                                       'task_input': {'text': '耳机'}})
        self.assertEqual(calls, [('structure', True)])
        self.assertEqual(result, answer)

    def test_one_call_keeps_cited_sources_and_one_provider_timing(self):
        url = 'https://official.example/current-series'
        answer = {'status': 'PARTIAL', 'summary': '具体配置待核实', 'evidence_refs': [url],
            'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '笔记本',
            'source_platform': 'UNKNOWN', 'product_options': [], 'unknowns': [], 'clarification_question': None}}
        requests = []
        def respond(bridge, method, payload):
            self.assertEqual(method, 'model')
            requests.append(copy.deepcopy(payload))
            return {'ok': True, 'provider': 'doubao', 'model': 'doubao-fixture', 'content': json.dumps(answer),
                    'research_response': search_response(json.dumps(answer), url)}
        with mock.patch('mobile_host._rpc', side_effect=respond):
            result = self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(result, answer)
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0]['web_search'])
        self.assertEqual(requests[0]['response_mode'], 'structure')
        final = next(event for event in self.store.events(self.task['id']) if event['kind'] == 'ROLE_END')
        self.assertEqual([timing['provider'] for timing in final['data']['transport_timings']], ['doubao'])
        self.assertEqual(final['data']['search_sources'][0]['url'], url)

    def test_an_uncited_answer_is_not_a_web_result(self):
        answer = {'status': 'SUCCESS', 'summary': 'x', 'evidence_refs': [], 'missing_fields': [], 'conflicts': [],
                  'data': {'product_goal': '手机', 'source_platform': 'UNKNOWN', 'search_query': '手机',
                           'requirements': [], 'unknowns': []}}
        receipt = search_response(json.dumps(answer))
        receipt['output'] = receipt['output'][1:]  # no web_search_call: the model did not search
        with mock.patch('mobile_host._rpc', return_value={'content': json.dumps(answer), 'research_response': receipt}):
            with self.assertRaisesRegex(RuntimeError, 'web_search'):
                self.engine.call('demand', self.task['id'], {'subtask': 'prepare_platform_search', 'web_search': True})

    def test_failure_prefix_is_provider_neutral(self):
        with mock.patch('mobile_host._rpc', side_effect=RuntimeError('豆包 HTTP 401')):
            with self.assertRaises(RuntimeError) as caught:
                self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote'})
        self.assertIn('模型请求失败：豆包 HTTP 401', str(caught.exception))
        self.assertNotIn('千问请求失败', str(caught.exception))

    def test_search_is_one_bounded_call(self):
        budgets = []
        answer = {'status': 'PARTIAL', 'summary': '配置待核实', 'evidence_refs': [],
            'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '手机',
            'source_platform': 'UNKNOWN', 'product_options': [], 'unknowns': [], 'clarification_question': None}}
        def respond(bridge, method, payload):
            budgets.append(payload['request_budget_ms'])
            return {'content': json.dumps(answer), 'research_response': search_response(json.dumps(answer))}
        with mock.patch('mobile_host._rpc', side_effect=respond):
            self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(budgets, [20000])
        self.assertNotIn('ROLE_TRANSPORT_RETRY', [e['kind'] for e in self.store.events(self.task['id'])])

    def test_one_slow_web_search_is_retried_once_with_a_fresh_window(self):
        # 0.5.53 on 2026-11-25: the first Qwen search timed out at 20 s and failed the
        # demand step; the user's manual retry then finished in 13 s.
        clock = [100.0]
        calls = []
        answer = {'status': 'PARTIAL', 'summary': '配置待核实', 'evidence_refs': [],
            'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '手机',
            'source_platform': 'UNKNOWN', 'product_options': [], 'unknowns': [], 'clarification_question': None}}
        def respond(bridge, method, payload):
            calls.append((payload['response_mode'], payload['request_budget_ms']))
            clock[0] += 20
            if len(calls) == 1:
                raise RuntimeError('豆包联网 timeout')
            return {'content': json.dumps(answer), 'research_response': search_response(json.dumps(answer))}
        with mock.patch('mobile_host.time.monotonic', side_effect=lambda: clock[0]), \
                mock.patch('mobile_host.time.sleep'), mock.patch('mobile_host._rpc', side_effect=respond):
            result = self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(result, answer)
        self.assertEqual([mode for mode, _ in calls], ['structure', 'structure'])
        self.assertEqual([e['kind'] for e in self.store.events(self.task['id'])].count('ROLE_TRANSPORT_RETRY'), 1)

    def test_a_second_slow_web_search_still_fails_instead_of_looping(self):
        clock = [100.0]
        def respond(bridge, method, payload):
            clock[0] += 20
            raise RuntimeError('豆包联网 timeout')
        with mock.patch('mobile_host.time.monotonic', side_effect=lambda: clock[0]), \
                mock.patch('mobile_host.time.sleep'), mock.patch('mobile_host._rpc', side_effect=respond) as rpc:
            with self.assertRaises(RuntimeError):
                self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(rpc.call_count, 2)

    def test_non_research_roles_cannot_enable_search_through_input_data(self):
        self.responses = [self.answer]
        self.engine.call('evidence_reviewer', self.task['id'],
                         {'subtask': 'verify_cart_quote', 'web_search': True, 'input_refs': ['original-frame']})
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.requests[0]['web_search'])
        self.assertEqual(self.requests[0]['response_mode'], 'structure')


if __name__ == '__main__':
    unittest.main()
