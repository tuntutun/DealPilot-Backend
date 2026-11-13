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
