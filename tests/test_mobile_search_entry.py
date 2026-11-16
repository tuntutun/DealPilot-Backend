import sys
from pathlib import Path
import unittest
import threading
import unittest.mock
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
import mobile_host
from mobile_host import mobile_runtime_type


class MobileSearchEntryTests(unittest.TestCase):
    def test_initial_goal_choice_starts_search_without_restoring_an_old_shop_page_first(self):
        class Base:
            def control(self, task_id, payload):
                return {'status': 'QUEUED'}
        runtime = mobile_runtime_type(Base, None)()
        runtime._condition = threading.Condition()
        runtime.store = Mock()
        runtime.store.get_task.return_value = {'manual_request': {'type': 'choose_product_goal'}}
        self.assertEqual(runtime.control('task', {'action': 'choose'})['status'], 'QUEUED')

    def setUp(self):
        mobile_host.HOME_READY_WAIT_S = 0
        class Base:
            def _drive(self, *args):
                self.last_base_args = args
                return args[-1]
        self.runtime = mobile_runtime_type(Base, None)()
        self.old, self.home = {'page': 'chat'}, {'page': 'home'}
        self.runtime._capture = Mock(return_value=self.old)
        self.runtime._execute = Mock(return_value=self.home)
        self.runtime._fast_page = Mock(return_value={'page_type': 'HOME'})
        self.runtime._save = Mock()
        self.context = {'runtime': {'side': 'SOURCE', 'stage': 'side_start', 'serial': 'phone'},
                        'source_platform': 'TAOBAO_FAMILY'}
        self.facts = {'navigation_intent': 'SEARCH', 'platform': 'TAOBAO_FAMILY'}

    def test_new_search_starts_at_home_even_when_app_restores_customer_chat(self):
        self.assertIs(self.runtime._drive('task', self.context, 0, 'search', self.facts), self.home)
        action = self.runtime._execute.call_args.args[3]
        self.assertEqual(action['type'], 'open_app')
        self.assertTrue(action['search_home'])

    def test_search_resume_does_not_reset_progress_a_second_time(self):
        self.runtime._drive('task', self.context, 0, 'search', self.facts)
        self.runtime._drive('task', self.context, 0, 'search', self.facts, initial_observation=self.old)
        self.assertEqual(self.runtime._execute.call_count, 1)
        self.assertIs(self.runtime.last_base_args[-1], self.old)

    def test_launcher_chat_page_uses_local_back_instead_of_navigation_model(self):
        # Unrecognized pages first get time to finish loading; a page that
        # stays unrecognized (shop chat) is then left with a local back.
        self.runtime._fast_page.side_effect = [None, None, None, {'page_type': 'HOME'}]
        self.runtime._execute.side_effect = [self.old, self.home]
        self.assertIs(self.runtime._drive('task', self.context, 0, 'search', self.facts), self.home)
        self.assertEqual([c.args[3]['type'] for c in self.runtime._execute.call_args_list], ['open_app', 'back'])

    def test_cold_start_splash_is_waited_out_not_backed_out_of(self):
        splash = {'page': 'splash', 'package': 'com.taobao.taobao'}
        self.runtime._execute.side_effect = [splash]
        self.runtime._capture.side_effect = [self.old, self.home]
        self.runtime._fast_page.side_effect = [None, {'page_type': 'HOME'}]
        self.assertIs(self.runtime._drive('task', self.context, 0, 'search', self.facts), self.home)
        self.assertEqual([c.args[3]['type'] for c in self.runtime._execute.call_args_list], ['open_app'])

    def test_leaving_the_shop_reopens_it_instead_of_pressing_back_outside(self):
        launcher = {'page': 'launcher', 'package': 'com.miui.home'}
        self.runtime._execute.side_effect = [launcher, self.home]
        self.runtime._fast_page.side_effect = [None, {'page_type': 'HOME'}]
        self.assertIs(self.runtime._drive('task', self.context, 0, 'search', self.facts), self.home)
        self.assertEqual([c.args[3]['type'] for c in self.runtime._execute.call_args_list], ['open_app', 'open_app'])

    def test_choosing_a_candidate_rechecks_the_result_list_after_returning_to_the_shop(self):
        class Base:
            def control(self, task_id, payload):
                return {'status': 'QUEUED', 'platform': 'TAOBAO_FAMILY',
                        'context': {'runtime': {'stage': 'open_candidate', 'side': 'SOURCE'}}}
        bridge = Mock()
        bridge.request.side_effect = lambda method, payload: {
            'restore_shop': '{"ok": true, "launched": "com.taobao.taobao"}',
            'state': '{"ok": true, "state": {"packageName": "com.taobao.taobao"}}'}[method]
        runtime = mobile_runtime_type(Base, bridge)()
        runtime._condition = threading.Condition()
        runtime.store = Mock()
        runtime.store.get_task.return_value = {'manual_request': {'type': 'choose_candidate'}}
        runtime.store.update_task.side_effect = lambda task_id, patch: {'status': 'QUEUED', **patch}
        with unittest.mock.patch.object(mobile_host.time, 'sleep'):
            result = runtime.control('task', {'action': 'choose', 'candidate_id': 'c1'})
        self.assertTrue(result['context']['runtime']['restart_requires_observation'])

    def test_detail_cart_and_return_results_restore_existing_pages(self):
        for stage, intent in (('open_candidate', 'OPEN_SELECTED'), ('cart', 'OPEN_CART'), ('side_start', 'RETURN_RESULTS')):
            with self.subTest(stage=stage, intent=intent):
                self.context['runtime']['stage'] = stage
                self.runtime._drive('task', self.context, 0, 'continue', {'navigation_intent': intent}, initial_observation=self.old)
        self.runtime._execute.assert_not_called()


    def test_home_popup_is_settled_before_any_back_navigation(self):
        self.runtime._fast_page.side_effect = [
            {'page_type': 'UNKNOWN', 'overlays': [{'type': 'AD_PROMPT', 'blocking': True}]},
            {'page_type': 'HOME'}]
        self.runtime._settle_page_popups = Mock(return_value=self.home)
        self.runtime._drive('task', self.context, 0, 'search', self.facts)
        self.runtime._settle_page_popups.assert_called_once()
        self.assertEqual([c.args[3]['type'] for c in self.runtime._execute.call_args_list], ['open_app'])

if __name__ == '__main__':
    unittest.main()
