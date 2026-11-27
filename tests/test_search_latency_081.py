"""Search uses a current window precheck and native-bound input, without blind waits."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import test_guided_shopping as flow
from guided_shopping import GuidedShopping


class SearchObservationTests(unittest.TestCase):
    def test_ready_search_page_is_read_before_any_delay(self):
        runtime = SimpleNamespace(_pause=Mock(), _guide_read=Mock(return_value={'ready': True}))
        result = GuidedShopping._guide_after(runtime, 'task', {'guided': {'step': 'search'}}, 1,
                                            lambda frame: frame['ready'])
        self.assertTrue(result['ready'])
        runtime._pause.assert_not_called()
        self.assertEqual(runtime._guide_read.call_count, 1)

    def test_unready_search_retains_a_bounded_retry_budget(self):
        runtime = SimpleNamespace(_pause=Mock(), _guide_read=Mock(return_value={'ready': False}))
        GuidedShopping._guide_after(runtime, 'task', {'guided': {'step': 'search'}}, 1,
                                    lambda frame: frame['ready'])
        self.assertEqual(runtime._guide_read.call_count, 5)
        self.assertEqual([call.args[1] for call in runtime._pause.call_args_list], [.45, 1.0, 1.8, 2.8])

    def test_offer_transitions_keep_their_existing_settle_wait(self):
        runtime = SimpleNamespace(_pause=Mock(), _guide_read=Mock(return_value={'ready': True}))
        GuidedShopping._guide_after(runtime, 'task', {'guided': {'step': 'detail'}}, 1, lambda frame: True)
        runtime._pause.assert_called_once_with('task', .25)


class SearchDispatchTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    wait = flow.GuidedFlowTests.wait
    choose = flow.GuidedFlowTests.choose
    confirm_review = flow.GuidedFlowTests.confirm_review
    semantic_reader = flow.GuidedFlowTests.semantic_reader

    def record_requests(self, change=None):
        requests = []
        original = self.bridge.request
        def record(method, payload):
            data = json.loads(payload)
            requests.append((method, copy.deepcopy(data)))
            if change:
                change(method, data)
            return original(method, payload)
        self.bridge.request = record
        return requests

    def test_launch_and_three_search_actions_keep_proofs_without_duplicate_full_prechecks(self):
        requests = self.record_requests()
        self.task('JD')
        pick = self.wait('pick')
        actions = [data for method, data in requests if method == 'execute']
        self.assertEqual([row['args'].get('native_intent', row['action']) for row in actions],
                         ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertEqual(sum(method == 'state' and data == {'window_only': True}
                             for method, data in requests), 4)
        # Initial observation plus the four verified outcomes. Prechecks retain
        # the original current-page proof rather than becoming empty evidence.
        self.assertEqual(sum(method == 'guided_state' for method, _ in requests), 5)
        for action in actions[1:]:
            self.assertTrue(action['args']['search_dispatch'])
            self.assertTrue(action['expected']['targets'])
            self.assertTrue(action['target']['bounds'])
        self.assertFalse(self.bridge.pictures)
        events = self.store.events(self.id)
        reads = [e for e in events if e['kind'] == 'GUIDED_SEARCH_READ']
        self.assertEqual([e['data']['after_action'] for e in reads],
                         ['initial', 'open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertTrue(all(e['duration_ms'] is not None for e in reads))
        self.assertTrue(all(e['duration_ms'] is not None for e in events if e['kind'] == 'GUIDED_ACTION'))
        self.assertEqual(pick['context']['guided']['search_submission']['query'], self.bridge.submitted_query)

    def test_changed_foreground_still_refuses_before_any_search_tap(self):
        def change(method, data):
            if method == 'state' and data.get('window_only') and self.bridge.page == 'home':
                self.bridge.page = 'foreign'
        self.record_requests(change)
        self.task('JD')
        self.wait('search', 'ERROR')
        self.assertNotIn('OPEN_SEARCH', self.bridge.operations)
        actions = [e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_ACTION']
        self.assertEqual(actions[-1]['data']['error'], 'page_state_changed')
        self.assertIs(actions[-1]['data']['sent'], False)

    def test_offer_and_picture_paths_never_use_window_only_as_evidence(self):
        requests = self.record_requests()
        self.task('JD')
        pick = self.wait('pick')
        requests.clear()
        self.bridge.page = 'detail'
        self.choose(pick, 'detail')
        self.wait('cart_select')
        self.assertFalse(any(method == 'state' and data.get('window_only') for method, data in requests))
        pictures = [data for method, data in requests if method == 'guided_picture']
        self.assertTrue(pictures)
        self.assertTrue(all(data['expected']['targets'] for data in pictures))
        self.assertTrue(all(not data['args'].get('search_dispatch') for method, data in requests
                            if method in {'execute', 'add_selected_sku'}))


class OfferCommandCaptureTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    wait = flow.GuidedFlowTests.wait
    choose = flow.GuidedFlowTests.choose
    confirm_review = flow.GuidedFlowTests.confirm_review
    semantic_reader = flow.GuidedFlowTests.semantic_reader

    def test_new_offer_command_refreshes_detail_and_panel_but_reuses_its_own_frame(self):
        self.task('JD')
        task = self.wait('pick')
        self.runtime._check = Mock()
        self.runtime._save = Mock()
        for section, page in [('detail', 'detail'), ('offers', 'panel')]:
            with self.subTest(section=section):
                context = copy.deepcopy(task['context'])
                context['guided'].update(step='picture_offers', command_id='first-command')
                self.bridge.page = page
                before = len(self.bridge.pictures)
                observation = self.runtime._guide_read(self.id, context, 0)
                _, first = self.runtime._handoff_frame(self.id, context, 0, observation, section)
                _, again = self.runtime._handoff_frame(self.id, context, 0, observation, section)
                self.assertEqual(first['observation_id'], again['observation_id'])
                self.assertEqual(len(self.bridge.pictures), before + 1)
                context['guided']['command_id'] = 'second-command'
                _, fresh = self.runtime._handoff_frame(self.id, context, 0, observation, section)
                _, reused = self.runtime._handoff_frame(self.id, context, 0, observation, section)
                self.assertNotEqual(first['observation_id'], fresh['observation_id'])
                self.assertEqual(fresh['observation_id'], reused['observation_id'])
                self.assertEqual(len(self.bridge.pictures), before + 2)


if __name__ == '__main__':
    unittest.main()
