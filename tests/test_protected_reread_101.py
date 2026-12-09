"""0.5.100 / 0.5.101 JD: one transitional frame read as a verification page."""
import unittest
from unittest.mock import Mock

import test_guided_shopping as flow


class ProtectedRereadTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    semantic_reader = flow.GuidedFlowTests.semantic_reader
    task = flow.GuidedFlowTests.task
    confirm_review = flow.GuidedFlowTests.confirm_review
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait

    def test_a_single_protected_frame_after_submit_is_read_again(self):
        bridge, original, seen = self.bridge, self.bridge.state, {'blocked': 0}

        def state():
            if 'SUBMIT_SEARCH' in bridge.operations and not seen['blocked']:
                seen['blocked'] = 1
                saved, bridge.page = bridge.page, 'blocked'
                try:
                    return original()
                finally:
                    bridge.page = saved
            return original()
        bridge.state = state
        self.runtime._pause = Mock()
        self.task('JD')
        self.wait('pick')
        self.assertEqual(seen['blocked'], 1)
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)
        self.runtime._pause.assert_any_call(self.id, 1.0)
        self.assertFalse([e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_PROTECTED'])

    def test_a_verification_page_that_stays_still_stops_and_names_the_word(self):
        self.bridge.routes[('input', 'SUBMIT_SEARCH')] = 'blocked'
        self.runtime._pause = Mock()
        self.task('JD')
        failed = self.wait('search', 'ERROR')
        self.assertIn('登录、验证或操作受限', failed['error'])
        event = next(e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_PROTECTED')
        self.assertEqual(event['data']['matched'], ['安全验证'])


if __name__ == '__main__':
    unittest.main()
