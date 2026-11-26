"""Explicit resume gets fresh, bounded popup close dispatch identities."""
import unittest

import test_guided_shopping as flow


class PopupResumeTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    wait = flow.GuidedFlowTests.wait
    choose = flow.GuidedFlowTests.choose
    confirm_review = flow.GuidedFlowTests.confirm_review
    popup_home = flow.GuidedFlowTests.popup_home

    def blocked_search(self):
        self.bridge.views['popup_home'] = self.popup_home()
        self.bridge.routes[('app', 'open_app')] = 'popup_home'
        self.bridge.routes[('popup_home', 'CLOSE_POPUP')] = 'popup_home'
        self.task()
        self.wait('search', 'ERROR')
        self.assertEqual(self.bridge.operations.count('CLOSE_POPUP'), 2)

    def close_requests(self):
        return [e['data']['request_id'] for e in self.store.events(self.id)
                if e['kind'] == 'GUIDED_ACTION' and e['data'].get('intent') == 'CLOSE_POPUP']

    def test_explicit_resume_sends_new_close_then_searches_once(self):
        self.blocked_search()
        before = self.close_requests()
        self.bridge.routes[('popup_home', 'CLOSE_POPUP')] = 'home'
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('pick')
        after = self.close_requests()
        self.assertEqual(len(after), 3)
        self.assertEqual(len(set(after)), 3)
        self.assertEqual(after[:2], before)
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)

    def test_resume_remains_bounded_if_popup_still_does_not_close(self):
        self.blocked_search()
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('search', 'ERROR')
        self.assertEqual(self.bridge.operations.count('CLOSE_POPUP'), 4)
        self.assertEqual(len(set(self.close_requests())), 4)
        self.assertNotIn('TYPE_SEARCH', self.bridge.operations)
        self.assertNotIn('SUBMIT_SEARCH', self.bridge.operations)
