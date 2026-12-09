"""Short search-term calls (text or product photos) preserve corrections, source receipts and bounded execution."""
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

    def test_named_product_is_one_short_call_without_search(self):
        answer, sent = self.ask('小米18 Pro', False, {'content': '{"product_goal":"小米18 Pro","search_query":"小米18 Pro","source_platform":"UNKNOWN"}'})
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

    def test_purchase_history_is_sent_only_when_the_request_points_back_to_it(self):
        # 0.5.100: "小米手环" became "小米手环11 NFC版 银色" from history.
        reply = {'content': '{"product_goal":"小米手环","search_query":"小米手环","source_platform":"UNKNOWN"}'}
        _, sent = self.ask('小米手环', False, reply)
        self.assertNotIn('以往购买（仅在需求含糊时参考）', sent[0]['input'])
        _, sent = self.ask('上次买的那款手机再买一台', False, reply)
        self.assertEqual(sent[0]['input']['以往购买（仅在需求含糊时参考）'], [['小米18 Pro；黑色 16GB+512GB']])

    def test_missing_product_is_only_an_explicit_true(self):
        answer, _ = self.ask('小米18 Pro', False, {'content': '{"product_goal":"小米18 Pro","search_query":"小米18 Pro","source_platform":"UNKNOWN"}'})
        self.assertFalse(answer['data']['missing_product'])
        answer, _ = self.ask('直接开始吧', False, {'content': '{"product_goal":"未说明","search_query":"直接开始","source_platform":"UNKNOWN","missing_product":true}'})
        self.assertTrue(answer['data']['missing_product'])

    def test_current_model_search_keeps_its_cited_source_and_reads_past_stray_text(self):
        url = 'https://www.mi.com/launch'
        reply = {'content': '>{"product_goal":"小米最新手机","search_query": "小米18 Pro", "source_platform": "UNKNOWN"}',
                 'research_response': search_response('{}', url, '小米发布会')}
        answer, sent = self.ask('小米最新手机', True, reply)
        self.assertTrue(sent[0]['web_search'])
        self.assertEqual((sent[0]['search_limit'], sent[0]['max_tool_calls']), (2, 1))
        self.assertEqual(answer['data']['search_query'], '小米18 Pro')
        self.assertEqual(answer['evidence_refs'], [url])
        self.assertEqual(answer['data']['product_goal'], '小米最新手机')
        self.assertEqual(self.engine.research_sources(self.task['id'])[0]['url'], url)

    def test_uncited_search_answer_is_marked_for_the_user_not_failed(self):
        receipt = search_response('{}')
        receipt['output'][1]['content'][0]['annotations'] = []
        answer, _ = self.ask('苹果最新款笔记本', True, {'content': '{"product_goal":"苹果最新款笔记本","search_query":"MacBook Pro M5","source_platform":"UNKNOWN"}',
                                                    'research_response': receipt})
        self.assertEqual(answer['data']['search_query'], 'MacBook Pro M5')
        self.assertEqual(answer['evidence_refs'], [])
        self.assertTrue(answer['data']['unknowns'])
        self.assertEqual(answer['status'], 'PARTIAL')

    def test_platform_named_in_text_and_empty_answer(self):
        answer, _ = self.ask('京东买个戴森吹风机', False, {'content': '{"product_goal":"京东买戴森吹风机","search_query":"戴森吹风机","source_platform":"JD"}'})
        self.assertEqual(answer['data']['source_platform'], 'JD')
        with self.assertRaises(Exception):
            self.ask('x', False, {'content': '{"product_goal":"x","search_query":"  ","source_platform":"UNKNOWN"}'})

    def test_json_object_is_found_after_stray_prefixes(self):
        for text in ['tool根据搜索结果…\n\n{"search_query":"A"}', '["```json\n{"search_query":"A"}', '月{"search_query":"A"}']:
            self.assertEqual(_first_json_object(text), {'search_query': 'A'})
        self.assertIsNone(_first_json_object('没有 JSON'))

    def request(self, **extra):
        return {'subtask': 'prepare_platform_search', 'web_search': False, 'fast_search_term': True,
                'task_input': {'text': '京东买华为手机'}, 'current_date': '2026-11-25',
                'human_clarifications': [{'note': '改成苹果 iPhone 17，预算六千以内'}], **extra}

    def reply(self, **extra):
        return {'content': json.dumps({'product_goal': '在京东买苹果 iPhone 17，预算六千以内',
                'search_query': '苹果 iPhone 17', 'source_platform': 'JD'}, ensure_ascii=False), **extra}

    def directory(self):
        return self.store.data_dir / 'tasks' / self.task['id']

    def test_latest_correction_and_all_evidence_files_are_preserved(self):
        source = 'https://official.example/phone'
        request = self.request(web_search=True)
        reply = self.reply(research_response=search_response('当前型号', source))
        with mock.patch('mobile_host._rpc', return_value=reply) as rpc:
            result = self.engine.call('demand', self.task['id'], request)
        self.assertEqual(rpc.call_count, 1)
        self.assertIn('苹果 iPhone 17', result['data']['product_goal'])
        self.assertNotIn('华为', result['data']['product_goal'])
        self.assertEqual(result['evidence_refs'], [source])
        event = self.store.events(self.task['id'])[-1]
        request_id = event['data']['request_id']
        for prefix, suffix in [('input', 'json'), ('schema', 'json'), ('prompt', 'txt'),
                               ('collected', 'json'), ('answer', 'json')]:
            self.assertTrue((self.directory() / f'{prefix}-{request_id}.{suffix}').is_file(), prefix)
        saved = json.loads((self.directory() / f'input-{request_id}.json').read_text())
        self.assertEqual(saved['input'], request)
        self.assertEqual(saved['model_input']['需求'], '京东买华为手机')
        self.assertIn('改成苹果', (self.directory() / f'prompt-{request_id}.txt').read_text())
        collected = json.loads((self.directory() / f'collected-{request_id}.json').read_text())
        self.assertEqual(collected['research_response'], reply['research_response'])
        self.assertEqual(collected['search_sources'][0]['url'], source)
        self.assertEqual(json.loads((self.directory() / f'answer-{request_id}.json').read_text()), result)
        self.assertEqual(event['data']['output_ref'], str(self.directory() / f'answer-{request_id}.json'))
        self.assertEqual(self.engine.status()['active_roles'], [])

    def test_unfinished_failed_or_missing_search_is_never_accepted(self):
        for failure in ('in_progress', 'failed', 'failed_call', 'pending_call', 'mixed_pending', 'no_search'):
            with self.subTest(failure=failure):
                task = self.store.create_task({'text': '最新手机'})
                receipt = search_response('型号')
                if failure in ('in_progress', 'failed'):
                    receipt['status'] = failure
                elif failure in ('failed_call', 'pending_call'):
                    receipt['output'][0]['status'] = 'failed' if failure == 'failed_call' else 'in_progress'
                elif failure == 'mixed_pending':
                    receipt['output'].append({'type': 'web_search_call', 'status': 'in_progress'})
                else:
                    receipt['output'] = receipt['output'][1:]
                self.engine._research_sources[task['id']] = [{'url': 'https://stale.example'}]
                with mock.patch('mobile_host._rpc', return_value=self.reply(research_response=receipt)) as rpc:
                    with self.assertRaises(RuntimeError):
                        self.engine.call('demand', task['id'], self.request(web_search=True))
                self.assertEqual(rpc.call_count, 1)
                self.assertEqual(self.store.events(task['id'])[-1]['status'], 'FAILED')
                self.assertEqual(self.engine.research_sources(task['id']), [])
                directory = self.store.data_dir / 'tasks' / task['id']
                self.assertEqual(list(directory.glob('answer-*.json')), [])
                self.assertEqual(len(list(directory.glob('collected-*.json'))), 1)

    def test_short_schema_rejects_wrong_types_length_enum_and_extra_fields(self):
        base = json.loads(self.reply()['content'])
        for changes in ({'search_query': 'a' * 61}, {'search_query': ['iPhone']}, {'search_query': '  '},
                        {'source_platform': 'AMAZON'}, {'unknown': True},
                        {'product_goal': None, 'search_query': None}):
            with self.subTest(changes=changes):
                task = self.store.create_task({'text': '手机'})
                self.engine._research_sources[task['id']] = [{'url': 'https://stale.example'}]
                with mock.patch('mobile_host._rpc', return_value={'content': json.dumps({**base, **changes})}):
                    with self.assertRaises(RuntimeError):
                        self.engine.call('demand', task['id'], self.request())
                self.assertEqual(self.store.events(task['id'])[-1]['data']['error_kind'], 'output_contract')
                self.assertEqual(self.engine.research_sources(task['id']), [])
                self.assertEqual(list((self.store.data_dir / 'tasks' / task['id']).glob('answer-*.json')), [])

    def test_missing_or_unusable_goal_falls_back_to_the_users_words(self):
        base = json.loads(self.reply()['content'])
        expected = '最新补充：改成苹果 iPhone 17，预算六千以内；原需求：京东买华为手机'
        for changes in ({'product_goal': None}, {'product_goal': '   '}, {'product_goal': 'a' * 101},
                        {'product_goal': ['手机']}):
            with self.subTest(changes=changes):
                task = self.store.create_task({'text': '手机'})
                body = {k: v for k, v in {**base, **changes}.items() if v is not None}
                with mock.patch('mobile_host._rpc', return_value={'content': '根据搜索结果：' + json.dumps(body, ensure_ascii=False)}):
                    answer = self.engine.call('demand', task['id'], self.request())
                self.assertEqual(answer['status'], 'SUCCESS')
                self.assertEqual(answer['data']['product_goal'], expected)
                self.assertEqual(answer['data']['search_query'], '苹果 iPhone 17')
                events = self.store.events(task['id'])
                self.assertIn('ROLE_SEARCH_GOAL_FILLED', [e['kind'] for e in events])
                self.assertEqual(events[-1]['status'], 'SUCCESS')
                directory = self.store.data_dir / 'tasks' / task['id']
                self.assertEqual(len(list(directory.glob('invalid-*-goal.json'))), 1)
                self.assertEqual(len(list(directory.glob('answer-*.json'))), 1)

    def test_missing_goal_keeps_latest_correction_before_long_original_and_older_notes(self):
        original = '京东买华为手机，' + '原需求补充信息。' * 20
        correction = '改成苹果 iPhone 17，预算六千以内'
        request = self.request(task_input={'text': original}, human_clarifications=[
            {'note': '华为黑色，' + '此前配置说明。' * 20}, {'note': correction}, {'note': '   '}])
        body = {'search_query': '苹果 iPhone 17', 'source_platform': 'JD'}
        with mock.patch('mobile_host._rpc', return_value={'content': json.dumps(body, ensure_ascii=False)}) as rpc:
            result = self.engine.call('demand', self.task['id'], request)
        self.assertEqual(rpc.call_count, 1)
        self.assertTrue(result['data']['product_goal'].startswith('最新补充：' + correction))
        self.assertLessEqual(len(result['data']['product_goal']), 100)
        self.assertEqual(result['data']['search_query'], '苹果 iPhone 17')
        event = self.store.events(self.task['id'])[-1]
        saved = json.loads((self.directory() / f"input-{event['data']['request_id']}.json").read_text())
        self.assertEqual(saved['input'], request)
        self.assertEqual(saved['model_input']['需求'], original)
        self.assertIn(correction, saved['model_input']['补充'])

    def test_missing_goal_without_corrections_keeps_user_intent_not_inferred_model(self):
        answer, _ = self.ask('小米最新手机', False, {'content':
            '{"search_query":"小米18 Pro","source_platform":"UNKNOWN"}'})
        self.assertEqual(answer['data']['product_goal'], '小米最新手机')
        self.assertEqual(answer['data']['search_query'], '小米18 Pro')

    def test_goal_falls_back_to_the_search_term_for_a_photo_only_request(self):
        path = self.store.data_dir / 'tasks' / self.task['id'] / 'upload.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        Image.new('RGB', (40, 80), 'white').save(path)
        with mock.patch('mobile_host._rpc', return_value={'content': '{"search_query":"小米18 Pro 白色","source_platform":"UNKNOWN"}'}):
            answer = self.engine.call('demand', self.task['id'], {
                'subtask': 'prepare_platform_search', 'web_search': False, 'fast_search_term': True,
                'task_input': {'text': ''}, 'current_date': '2026-11-25'}, images=[str(path)])
        self.assertEqual(answer['data']['product_goal'], '小米18 Pro 白色')

    def test_cancellation_before_and_after_rpc_never_publishes_an_answer(self):
        for when in ('before', 'after'):
            with self.subTest(when=when):
                task = self.store.create_task({'text': '手机'})
                self.engine._research_sources[task['id']] = [{'url': 'https://stale.example'}]
                stopped = [when == 'before']
                def respond(*args):
                    stopped[0] = True
                    return self.reply()
                with mock.patch('mobile_host._rpc', side_effect=respond) as rpc:
                    with self.assertRaisesRegex(RuntimeError, '暂停或取消'):
                        self.engine.call('demand', task['id'], self.request(), cancelled=lambda: stopped[0])
                self.assertEqual(rpc.call_count, 0 if when == 'before' else 1)
                self.assertEqual(self.store.events(task['id'])[-1]['status'], 'CANCELLED')
                self.assertEqual(self.engine.research_sources(task['id']), [])
                self.assertEqual(list((self.store.data_dir / 'tasks' / task['id']).glob('answer-*.json')), [])
                self.assertEqual(self.engine.status()['active_roles'], [])

    def test_cancelled_transport_is_not_retried(self):
        with mock.patch('mobile_host._rpc', side_effect=RuntimeError('cancelled timeout')) as rpc:
            with self.assertRaisesRegex(RuntimeError, '暂停或取消'):
                self.engine.call('demand', self.task['id'], self.request())
        self.assertEqual(rpc.call_count, 1)
        self.assertEqual(self.store.events(self.task['id'])[-1]['status'], 'CANCELLED')

    def test_transport_retry_shares_total_deadline(self):
        now, budgets = [100.0], []
        def respond(bridge, method, payload):
            budgets.append(payload['request_budget_ms'])
            if len(budgets) == 1:
                now[0] += 12
                raise RuntimeError('timeout')
            return self.reply()
        with mock.patch('mobile_host.time.monotonic', side_effect=lambda: now[0]), \
             mock.patch('mobile_host._rpc', side_effect=respond):
            result = self.engine.call('demand', self.task['id'], self.request())
        self.assertEqual(budgets, [12000, 8000])
        self.assertEqual(result['status'], 'SUCCESS')

    def test_exhausted_deadline_does_not_retry_or_accept_late_output(self):
        for late in (False, True):
            with self.subTest(late=late):
                task = self.store.create_task({'text': '手机'})
                now = [100.0]
                def respond(*args):
                    now[0] += 21
                    if late:
                        return self.reply()
                    raise RuntimeError('timeout')
                with mock.patch('mobile_host.time.monotonic', side_effect=lambda: now[0]), \
                     mock.patch('mobile_host._rpc', side_effect=respond) as rpc:
                    with self.assertRaisesRegex(RuntimeError, '预算已用完'):
                        self.engine.call('demand', task['id'], self.request())
                self.assertEqual(rpc.call_count, 1)
                self.assertEqual(list((self.store.data_dir / 'tasks' / task['id']).glob('answer-*.json')), [])

    def test_unresolved_attempt_limit_survives_repeated_calls(self):
        with mock.patch('mobile_host._rpc', side_effect=RuntimeError('timeout')) as rpc:
            for _ in range(3):
                with self.assertRaises(RuntimeError):
                    self.engine.call('demand', self.task['id'], self.request())
        self.assertEqual(rpc.call_count, 3)
        self.assertIn('累计尝试 3 次', self.store.events(self.task['id'])[-1]['message'])

    def photo(self, name, size):
        path = self.store.data_dir / 'tasks' / self.task['id'] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', size, 'white').save(path)
        return str(path)

    def test_product_photo_is_read_in_the_same_single_call_from_a_small_copy(self):
        original = self.photo('upload.png', (3000, 4000))
        reply = {'content': '{"product_goal":"买图里这款手机","search_query":"小米18 Pro 白色","source_platform":"UNKNOWN"}'}
        with mock.patch.object(self.engine, '_call_single') as full:
            answer, sent = self.ask('', False, reply, images=[original])
        full.assert_not_called()
        self.assertEqual(len(sent), 1)
        payload = sent[0]
        self.assertEqual(payload['subtask'], 'search_term')
        self.assertEqual(payload['response_mode'], 'structure')
        self.assertEqual(payload['schema'], SEARCH_TERM_SCHEMA)
        self.assertIn('不写价格', payload['instructions'])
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

    def test_photo_requests_stay_bounded(self):
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'}, images=[self.photo('p%d.png' % i, (10, 10)) for i in range(9)])
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'}, images=[str(self.store.data_dir / 'missing.png')])
        with self.assertRaises(RuntimeError):
            self.ask('', False, {'content': '{}'})

    def test_photo_only_replay_retains_original_evidence_and_sends_a_fresh_copy(self):
        from replay_role import prepare_replay, replay
        original = self.photo('original.png', (1600, 2000))
        reply = {'content': '{"product_goal":"买图里这款手机","search_query":"手机","source_platform":"UNKNOWN"}'}
        _, sent = self.ask('', False, reply, images=[original])
        start = next(event for event in self.store.events(self.task['id']) if event['kind'] == 'ROLE_START')
        prepared = prepare_replay(self.store, self.task['id'], start['data']['request_id'])
        self.assertEqual(prepared[1], [original])
        self.assertEqual(start['data']['original_images'], [original])
        self.assertEqual(start['data']['sent_images'], sent[0]['images'])
        with mock.patch('mobile_host._rpc', return_value=reply) as rpc:
            result = replay(self.store, self.engine, self.task['id'], start['data']['request_id'], prepared=prepared)
        self.assertEqual(result['output']['status'], 'SUCCESS')
        replay_images = rpc.call_args.args[2]['images']
        self.assertEqual(len(replay_images), 1)
        self.assertNotEqual(replay_images, sent[0]['images'])
        self.assertEqual(Path(replay_images[0]).parent.name, result['run_id'])
        with Image.open(original) as image:
            self.assertEqual(image.size, (1600, 2000))


if __name__ == '__main__':
    unittest.main()
