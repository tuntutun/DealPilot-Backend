"""A rule-explained stop runs no diagnosis model; other failures at most once per task (0.5.79)."""
import time
import unittest

import test_guided_shopping as fixtures


class DiagnosisGateTests(unittest.TestCase):
    setUp = fixtures.GuidedFlowTests.setUp
    tearDown = fixtures.GuidedFlowTests.tearDown
    semantic_reader = fixtures.GuidedFlowTests.semantic_reader

    def diagnoses(self):
        time.sleep(.15)
        return sum(1 for c in self.engine.call.call_args_list if c.args[0] == 'diagnosis')

    def guided_task(self):
        task = self.store.create_task({'text': '手机', 'url': '', 'images': [], 'quantity': 1, 'source_platform': 'AUTO'})
        self.store.update_task(task['id'], {'context': {'guided': {'step': 'search', 'dispatches': []},
                                                        'runtime': {'stage': 'guided', 'side': 'SOURCE'}}})
        return task['id']

    def test_known_search_stop_skips_the_diagnosis_model(self):
        task_id = self.guided_task()
        self.runtime._diagnose_async(task_id, '搜索「小米17 Ultra 顶配版」中断：搜索入口已点击，但尚未完成输入。')
        self.runtime._diagnose_async(task_id, '购物 App 的弹窗挡住了搜索栏，自动关闭未成功，请手动关闭弹窗。')
        self.runtime._diagnose_async(task_id, None)
        self.assertEqual(self.diagnoses(), 0)

    def test_an_unexplained_failure_is_diagnosed_once_per_task(self):
        task_id = self.guided_task()
        self.runtime._diagnose_async(task_id, '意外错误 A')
        self.runtime._diagnose_async(task_id, '意外错误 B')
        self.assertEqual(self.diagnoses(), 1)
        self.assertTrue(self.store.get_task(task_id)['context']['diagnosed'])


if __name__ == '__main__':
    unittest.main()
