"""Compact text demand keeps the normal role's proof, corrections and failure gates."""
import json
import unittest
from unittest import mock

from PIL import Image
import test_mobile_host as fixture
from ark_search_fixture import search_response
from dealpilot_algorithm.guided_contract import model_contract, schema_for_guided
from guided_cart_isolation import model_contract as cart_contract


class CompactDemandTests(unittest.TestCase):
    def setUp(self):
        fixture.ModelAdapterTests.setUp(self)
        self.store.update_task(self.task['id'], {'context': {'guided': {'step': 'demand'}}})
        self.answer = {'status': 'SUCCESS', 'summary': '按补充需求搜索苹果手机',
            'evidence_refs': [], 'missing_fields': [], 'conflicts': [],
            'data': {'product_goal': '在京东买苹果 iPhone 17，预算不超过六千元',
                     'source_platform': 'JD', 'search_query': '苹果 iPhone 17',
                     'requirements': ['预算不超过6000元'], 'unknowns': []}}

    tearDown = fixture.ModelAdapterTests.tearDown

    def request(self, **extra):
        return {'subtask': 'prepare_platform_search', 'web_search': False,
                'task_input': {'text': '京东买华为手机', 'quantity': 1},
                'human_clarifications': [{'type': 'clarify', 'note': '改成苹果 iPhone 17，预算六千以内'}],
                'purchase_history': [{'chosen': ['历史小米手机']}],
                'current_date': '2026-11-25', **extra}

    def directory(self):
        return self.store.data_dir / 'tasks' / self.task['id']

    def test_shorter_policy_keeps_corrections_full_result_and_role_budget(self):
        original = self.request()
        self.responses = [self.answer]
        result = self.engine.call('demand', self.task['id'], original)
        payload = self.requests[0]
        self.assertEqual(result, self.answer)
        self.assertNotEqual(result['data']['product_goal'], original['task_input']['text'])
        for key, value in original.items():
            self.assertEqual(payload['input'][key], value)
        full = model_contract('demand', 'prepare_platform_search')
        cart_contract(full)
        compact = payload['input']['runtime_contract']
        self.assertEqual(compact['demand'], full['demand'])
        self.assertEqual(set(compact), {'version', 'authority', 'task', 'demand'})
        self.assertLess(len(json.dumps(compact, ensure_ascii=False)),
                        len(json.dumps(full, ensure_ascii=False)) * .4)
        expected_schema = schema_for_guided('demand', 'prepare_platform_search')
        # The existing non-research evidence gate correctly permits no source refs.
        expected_schema['properties']['evidence_refs']['maxItems'] = 0
        self.assertEqual(payload['schema'], expected_schema)
        self.assertEqual(payload['max_output_tokens'], 1600)
        self.assertEqual((payload['search_limit'], payload['max_tool_calls']), (2, 1))
        self.assertGreater(payload['request_budget_ms'], 19000)
        self.assertLessEqual(payload['request_budget_ms'], self.engine.role_budgets_ms['demand'])
        self.assertNotIn('runtime_contract', original)
        self.assertEqual(self.engine.status()['active_roles'], [])

    def test_completed_research_keeps_all_replay_files_and_real_sources(self):
        source = 'https://official.example/current-series'
        self.answer['evidence_refs'] = [source]
        self.responses = [self.answer]
        self.research_responses = [search_response(json.dumps(self.answer), source)]
        result = self.engine.call('demand', self.task['id'], self.request(web_search=True))
        self.assertEqual(result, self.answer)
        self.assertEqual(len(self.requests), 1)
        event = next(e for e in self.store.events(self.task['id']) if e['kind'] == 'ROLE_END')
        request_id = event['data']['request_id']
        directory = self.directory()
        for prefix, suffix in [('input', 'json'), ('schema', 'json'), ('prompt', 'txt'),
                               ('collected', 'json'), ('answer', 'json')]:
            self.assertTrue((directory / f'{prefix}-{request_id}.{suffix}').is_file(), prefix)
        saved = json.loads((directory / f'input-{request_id}.json').read_text())
        self.assertEqual(saved['input']['human_clarifications'], self.request()['human_clarifications'])
        self.assertIn('改成苹果', (directory / f'prompt-{request_id}.txt').read_text())
        collected = json.loads((directory / f'collected-{request_id}.json').read_text())
        self.assertEqual(collected['search_sources'][0]['url'], source)
        self.assertEqual(collected['web_search_receipt']['status'], 'completed')
        self.assertEqual(json.loads((directory / f'answer-{request_id}.json').read_text()), self.answer)
        self.assertEqual(event['data']['search_sources'][0]['url'], source)

    def test_unfinished_failed_or_uncited_search_never_returns_success(self):
        for failure in ('incomplete', 'failed_call', 'mixed_pending', 'no_citation'):
            with self.subTest(failure=failure):
                task = self.store.create_task({'text': '最新款手机', 'quantity': 1})
                self.store.update_task(task['id'], {'context': {'guided': {'step': 'demand'}}})
                receipt = search_response(json.dumps(self.answer))
                if failure == 'incomplete':
                    receipt['status'] = 'in_progress'
                elif failure == 'failed_call':
                    receipt['output'][0]['status'] = 'failed'
                elif failure == 'mixed_pending':
                    receipt['output'].append({'type': 'web_search_call', 'status': 'in_progress'})
                else:
                    receipt['output'][1]['content'][0]['annotations'] = []
                response = {'content': json.dumps(self.answer), 'research_response': receipt}
                with mock.patch('mobile_host._rpc', return_value=response):
                    with self.assertRaises(RuntimeError):
                        self.engine.call('demand', task['id'], self.request(web_search=True))
                final = next(e for e in self.store.events(task['id']) if e['kind'] == 'ROLE_END')
                self.assertEqual(final['status'], 'FAILED')
                self.assertEqual(self.engine.research_sources(task['id']), [])
                self.assertEqual(list((self.store.data_dir / 'tasks' / task['id']).glob('answer-*.json')), [])

    def test_image_demand_keeps_full_contract_and_collection_path(self):
        path = self.directory() / 'reference.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (400, 800), 'white').save(path)
        self.responses = [self.answer]
        result = self.engine.call('demand', self.task['id'], self.request(), images=[str(path)])
        self.assertEqual(result, self.answer)
        self.assertEqual([p['response_mode'] for p in self.requests], ['collect', 'structure'])
        self.assertTrue(self.requests[0]['images'])
        for payload in self.requests:
            self.assertIn('cart', payload['input']['runtime_contract'])
            self.assertIn('positions', payload['input']['runtime_contract'])
            self.assertNotIn('max_output_tokens', payload)
            self.assertNotIn('search_limit', payload)
        self.assertIn('collected_observation', self.requests[1]['input'])

    def test_schema_repair_reuses_sources_within_existing_retry_pipeline(self):
        source = 'https://official.example/current-series'
        self.answer['evidence_refs'] = [source]
        self.responses = [{}, self.answer]
        self.research_responses = [search_response('{}', source)]
        result = self.engine.call('demand', self.task['id'], self.request(web_search=True))
        self.assertEqual(result, self.answer)
        self.assertEqual([p['web_search'] for p in self.requests], [True, False])
        self.assertEqual(self.requests[1]['schema']['properties']['evidence_refs']['items']['enum'], [source])
        self.assertEqual(self.requests[1]['input']['human_clarifications'], self.request()['human_clarifications'])
        self.assertEqual(self.requests[1]['max_output_tokens'], 1600)
        self.assertEqual(sum(e['kind'] == 'ROLE_SCHEMA_RETRY' for e in self.store.events(self.task['id'])), 1)

    def test_cancel_after_response_cannot_save_a_successful_answer(self):
        cancelled = [False]
        def respond(*args):
            cancelled[0] = True
            return {'content': json.dumps(self.answer)}
        with mock.patch('mobile_host._rpc', side_effect=respond):
            with self.assertRaises(RuntimeError):
                self.engine.call('demand', self.task['id'], self.request(), cancelled=lambda: cancelled[0])
        final = next(e for e in self.store.events(self.task['id']) if e['kind'] == 'ROLE_END')
        self.assertEqual(final['status'], 'CANCELLED')
        self.assertEqual(list(self.directory().glob('answer-*.json')), [])


if __name__ == '__main__':
    unittest.main()
