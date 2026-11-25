"""A text or photo request gets one search term from a short prompt (~1-2 s without search)."""
import json
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import test_mobile_host as fixture
from ark_search_fixture import search_response
from mobile_host import SEARCH_TERM_SCHEMA, _first_json_object


class SearchTermTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def ask(self, text, search, reply, images=None):
        sent = []
        def respond(bridge, method, payload):
            sent.append(json.loads(json.dumps(payload)))
            return reply
        with mock.patch('mobile_host._rpc', side_effect=respond):
            answer = self.engine.call('demand', self.task['id'], {
                'subtask': 'prepare_platform_search', 'web_search': search, 'fast_search_term': True,
                'task_input': {'text': text}, 'current_date': '2026-11-25', 'human_clarifications': [],
                'purchase_history': [{'chosen': ['小米18 Pro；黑色 16GB+512GB']}]}, images=images)
        return answer, sent

    def photo(self, name, size):
        path = self.store.data_dir / 'tasks' / self.task['id'] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', size, 'white').save(path)
        return str(path)

    def test_product_photo_is_read_in_the_same_single_call_from_a_small_copy(self):
        original = self.photo('upload.png', (3000, 4000))
        answer, sent = self.ask('', False, {'content': '{"search_query":"小米18 Pro 白色","source_platform":"UNKNOWN"}'},
                                images=[original])
        self.assertEqual(len(sent), 1)
        payload = sent[0]
        self.assertEqual(payload['subtask'], 'search_term')
        self.assertEqual(payload['response_mode'], 'structure')
        self.assertEqual(payload['schema'], SEARCH_TERM_SCHEMA)
        self.assertIn('不写价格', payload['instructions'])
        self.assertLess(len(payload['instructions']), 200)
        self.assertEqual(len(payload['images']), 1)
        sent_path = Path(payload['images'][0])
        self.assertNotEqual(str(sent_path), original)
        self.assertEqual(sent_path.parent, Path(original).parent)
        with Image.open(sent_path) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertEqual(max(image.size), 1024)
        with Image.open(original) as image:
            self.assertEqual(image.size, (3000, 4000))
        self.assertEqual(answer['data']['search_query'], '小米18 Pro 白色')
        self.assertEqual(answer['data']['product_goal'], '小米18 Pro 白色')

    def test_photo_requests_stay_bounded(self):
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'}, images=[self.photo('p%d.png' % i, (10, 10)) for i in range(9)])
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'}, images=[str(self.store.data_dir / 'missing.png')])
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'})

    def test_named_product_is_one_short_call_without_search(self):
        answer, sent = self.ask('小米18 Pro', False, {'content': '{"search_query":"小米18 Pro","source_platform":"UNKNOWN"}'})
        self.assertEqual(len(sent), 1)
        payload = sent[0]
        self.assertEqual(payload['subtask'], 'search_term')
        self.assertFalse(payload['web_search'])
        self.assertEqual(payload['schema'], SEARCH_TERM_SCHEMA)
        self.assertLess(len(payload['instructions']), 200)
        self.assertEqual(payload['input']['需求'], '小米18 Pro')
        self.assertEqual(answer['data']['search_query'], '小米18 Pro')
        self.assertEqual(answer['data']['product_goal'], '小米18 Pro')
        self.assertEqual(answer['evidence_refs'], [])

    def test_current_model_search_keeps_its_cited_source_and_reads_past_stray_text(self):
        url = 'https://www.mi.com/launch'
        reply = {'content': '>{"search_query": "小米18 Pro", "source_platform": "UNKNOWN"}',
                 'research_response': search_response('{}', url, '小米发布会')}
        answer, sent = self.ask('小米最新手机', True, reply)
        self.assertTrue(sent[0]['web_search'])
        self.assertEqual((sent[0]['search_limit'], sent[0]['max_tool_calls']), (2, 1))
        self.assertEqual(answer['data']['search_query'], '小米18 Pro')
        self.assertEqual(answer['evidence_refs'], [url])
        self.assertEqual(self.engine.research_sources(self.task['id'])[0]['url'], url)

    def test_uncited_search_answer_is_marked_for_the_user_not_failed(self):
        receipt = search_response('{}')
        receipt['output'][1]['content'][0]['annotations'] = []
        answer, _ = self.ask('苹果最新款笔记本', True, {'content': '{"search_query":"MacBook Pro M5","source_platform":"UNKNOWN"}',
                                                    'research_response': receipt})
        self.assertEqual(answer['data']['search_query'], 'MacBook Pro M5')
        self.assertEqual(answer['evidence_refs'], [])
        self.assertTrue(answer['data']['unknowns'])

    def test_platform_named_in_text_and_empty_answer(self):
        answer, _ = self.ask('京东买个戴森吹风机', False, {'content': '{"search_query":"戴森吹风机","source_platform":"JD"}'})
        self.assertEqual(answer['data']['source_platform'], 'JD')
        with self.assertRaises(Exception):
            self.ask('x', False, {'content': '{"search_query":"  ","source_platform":"UNKNOWN"}'})

    def test_json_object_is_found_after_stray_prefixes(self):
        for text in ['tool根据搜索结果…\n\n{"search_query":"A"}', '["```json\n{"search_query":"A"}', '月{"search_query":"A"}']:
            self.assertEqual(_first_json_object(text), {'search_query': 'A'})
        self.assertIsNone(_first_json_object('没有 JSON'))


if __name__ == '__main__':
    unittest.main()
