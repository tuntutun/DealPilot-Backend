import copy
import json
import unittest
from unittest import mock

import mobile_host


class OverlayStatusTests(unittest.TestCase):
    def test_progress_payload_keeps_handoff_without_copying_images_or_full_context(self):
        request = {'title': '请确认', 'instructions': '详细说明' * 100}
        task = {'id': 't', 'status': 'PAUSED', 'phase': 'DETAIL_OFFER', 'side': 'SOURCE',
                'manual_request': request, 'context': {
                    'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'},
                    'source_selected_candidate': {'title': '所选商品'},
                    'source_detail_offer_progress': {'stage': 'CLOSING_PANEL', 'entry_observation': {'image': 'large'}},
                    'latest_observation': {'image': 'large'}}}
        original = copy.deepcopy(task)
        result = mobile_host._overlay_task(task)
        self.assertEqual(result['manual_request'], request)
        self.assertEqual(result['offer_stage'], 'CLOSING_PANEL')
        self.assertEqual(result['title'], '所选商品')
        self.assertNotIn('context', result)
        self.assertNotIn('large', json.dumps(result))
        self.assertEqual(task, original)

    def test_overlay_only_reports_its_own_active_calls(self):
        runtime = mock.Mock()
        runtime.status.return_value = {'active_task_id': 't', 'engine': {'active_roles': [
            {'task_id': 't', 'section': 'identity'}, {'task_id': 'other', 'section': 'discount'}]}}
        store = mock.Mock()
        store.get_task.return_value = {'id': 't', 'status': 'RUNNING'}
        with mock.patch.object(mobile_host, '_host', {'runtime': runtime, 'store': store}):
            result = json.loads(mobile_host.status())
        self.assertEqual(result['active_roles'], [{'task_id': 't', 'section': 'identity'}])

    def test_finished_latest_task_does_not_resurrect_older_paused_overlay(self):
        store = mock.Mock()
        store.list_tasks.return_value = [
            {'id':'paused','status':'PAUSED','updated_at':'2026-11-27T00:00:00+00:00'},
            {'id':'done','status':'COMPLETED','updated_at':'2026-11-27T00:01:00+00:00'}]
        now = mobile_host.datetime.fromisoformat('2026-11-27T00:02:00+00:00').timestamp()
        self.assertIsNone(mobile_host._recent_task_id(store, now))
        store.list_tasks.return_value[1]['status'] = 'PAUSED'
        self.assertEqual(mobile_host._recent_task_id(store, now), 'done')

    def test_completed_active_task_replaces_cached_old_overlay(self):
        runtime, store = mock.Mock(), mock.Mock()
        runtime.status.return_value = {'active_task_id':'done'}
        store.get_task.side_effect = lambda tid: {'id':tid,'status':'COMPLETED' if tid=='done' else 'PAUSED'}
        cache = {'at':mobile_host.time.monotonic(),'task_id':'older-paused'}
        with mock.patch.object(mobile_host, '_host', {'runtime':runtime,'store':store}), mock.patch.object(mobile_host, '_overlay_cache', cache):
            self.assertIsNone(json.loads(mobile_host.status())['task'])
            runtime.status.return_value = {'active_task_id':None}
            self.assertIsNone(json.loads(mobile_host.status())['task'])
