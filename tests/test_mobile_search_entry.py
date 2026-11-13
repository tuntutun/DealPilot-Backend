import sys
from pathlib import Path
import unittest
import threading
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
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
        self.runtime._fast_page.side_effect = [None, {'page_type': 'HOME'}]
        self.runtime._execute.side_effect = [self.old, self.home]
        self.assertIs(self.runtime._drive('task', self.context, 0, 'search', self.facts), self.home)
        self.assertEqual([c.args[3]['type'] for c in self.runtime._execute.call_args_list], ['open_app', 'back'])

    def test_detail_cart_and_return_results_restore_existing_pages(self):
        for stage, intent in (('open_candidate', 'OPEN_SELECTED'), ('cart', 'OPEN_CART'), ('side_start', 'RETURN_RESULTS')):
            with self.subTest(stage=stage, intent=intent):
                self.context['runtime']['stage'] = stage
                self.runtime._drive('task', self.context, 0, 'continue', {'navigation_intent': intent}, initial_observation=self.old)
        self.runtime._execute.assert_not_called()


if __name__ == '__main__':
    unittest.main()
