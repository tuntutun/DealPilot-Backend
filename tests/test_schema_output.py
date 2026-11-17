"""Strict final output after one vision/search collection; no phone actions."""
import copy
import json
from pathlib import Path
import unittest
from unittest import mock

from PIL import Image
import test_mobile_host as fixture
from agents import EngineError, validate_shape
from dealpilot_algorithm.roles import schema_for


class SchemaOutputTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def image(self):
        path = self.store.data_dir / 'tasks' / self.task['id'] / 'frame.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (400, 800), 'white').save(path)
        return str(path)

    def test_two_bad_results_repair_twice_without_reading_image_again(self):
        self.responses = [[], {'status': 'SUCCESS'}, self.answer]
        actual = self.engine.call('evidence_reviewer', self.task['id'],
            {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']}, [self.image()])
        self.assertEqual(actual, self.answer)
        self.assertEqual([request['response_mode'] for request in self.requests],
                         ['collect', 'structure', 'structure', 'structure'])
        self.assertTrue(self.requests[0]['images'])
        for request in self.requests[1:]:
            self.assertEqual(request['images'], [])
            self.assertFalse(request['web_search'])
            self.assertIn('collected_observation', request['input'])
            self.assertNotIn('repair', request)
            self.assertNotIn('output_schema', request['instructions'])
        events = self.store.events(self.task['id'])
        self.assertEqual(len([event for event in events if event['kind'] == 'ROLE_SCHEMA_RETRY']), 2)
        final = next(event for event in events if event['kind'] == 'ROLE_END')
        self.assertEqual(final['data']['output_mode'], 'json_schema')
        self.assertTrue(final['data']['strict'])
        self.assertEqual([timing['phase'] for timing in final['data']['transport_timings']],
                         ['collect', 'structure', 'structure', 'structure'])

    def test_three_bad_results_stop_and_resume_cannot_make_a_fourth(self):
        self.responses = [{}, {}, {}, self.answer]
        for _ in range(2):
            with self.assertRaises(EngineError):
                self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote'})
        self.assertEqual(len(self.requests), 3)

    def test_search_is_collected_once_and_repair_keeps_sources_in_contract(self):
        source = 'https://official.example/item'
        answer = {'status': 'PARTIAL', 'summary': '型号待核实', 'evidence_refs': [source],
                  'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '笔记本',
                  'source_platform': 'UNKNOWN', 'product_options': [], 'unknowns': [],
                  'clarification_question': None}}
        self.research_responses = [{'complete': True, 'content': '官方列出当前笔记本系列，具体配置待核实。',
                                   'search_sources': [{'url': source, 'title': '官方系列'}]}]
        self.responses = [[], answer]
        self.assertEqual(self.engine.call('demand', self.task['id'],
            {'subtask': 'propose_purchase_goals', 'web_search': True}), answer)
        self.assertEqual([request['web_search'] for request in self.requests], [True, False, False])
        for request in self.requests[1:]:
            schema = request['schema']
            self.assertEqual(schema['properties']['evidence_refs']['items']['enum'], [source])
            option = schema['properties']['data']['properties']['product_options']['items']
            self.assertEqual(option['properties']['evidence_refs']['items']['enum'], [source])
        self.assertEqual(self.requests[1]['input']['collected_observation'], self.requests[2]['input']['collected_observation'])

    def test_logged_taobao_and_jd_shapes_are_rejected_by_branch_contract(self):
        contract = schema_for('page_info', 'DETAIL_OFFER_ENTRY', 'discount')
        self.assertEqual(set(contract['properties']), {'status', 'summary', 'data', 'evidence_refs', 'missing_fields', 'conflicts'})
        with self.assertRaises(EngineError):
            validate_shape([], contract)
        with self.assertRaisesRegex(EngineError, 'footer_bounds'):
            validate_shape({'page': {}, 'discount': {}}, contract['properties']['data'])
        data = contract['properties']['data']
        with self.assertRaisesRegex(EngineError, 'identity_bounds'):
            validate_shape({'page': {}, 'discount': {}, 'footer_bounds': [], 'identity_bounds': []}, data)

    def test_local_fallback_enforces_new_schema_limits(self):
        contract = schema_for('page_info', 'CANDIDATES_SCORED')
        score = contract['properties']['data']['properties']['candidates']['items']['properties']['score']
        with self.assertRaises(EngineError):
            validate_shape(101, score)
        with self.assertRaises(EngineError):
            validate_shape('过长' * 50, contract['properties']['summary'])
        validate_shape(None, score)
        bounds = schema_for('page_info', 'DETAIL_OFFER_ENTRY', 'discount')['properties']['data']['properties']['footer_bounds']
        validate_shape([], bounds)
        validate_shape([0, 100, 400, 200], bounds)
        with self.assertRaises(EngineError):
            validate_shape([0, 100], bounds)


if __name__ == '__main__':
    unittest.main()
