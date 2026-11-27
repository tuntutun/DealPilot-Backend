"""The fastest native return callback must see a persisted completed platform."""
import json
import time
import unittest
from unittest.mock import patch

import test_guided_shopping as flow
import mobile_host


class CartReturnCompletionTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    selected_panel = flow.GuidedFlowTests.selected_panel
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    reading = flow.GuidedFlowTests.reading

    def test_synchronous_workbench_entry_cannot_pause_completed_cart_quote(self):
        callbacks = []

        def show_task(task_id):
            # Models Android onResume being delivered immediately by startActivity,
            # before show_task returns to the Python shopping worker.
            result = json.loads(mobile_host.workbench_entered(task_id))
            callbacks.append((self.store.get_task(task_id), result))
            return True

        self.runtime.device.show_task = show_task
        with patch('guided_shopping.AGENT_ADDS_TO_CART', True), patch.object(
                mobile_host, '_host', {'runtime': self.runtime, 'store': self.store}):
            self.choose(self.selected_panel(), 'add_selected')
            self.choose(self.wait('cart_select'), 'confirm_cart')
            done = self.wait('result', 'COMPLETED')
            deadline = time.monotonic() + 2
            while not callbacks and time.monotonic() < deadline:
                time.sleep(.01)

        self.assertEqual(len(callbacks), 1)
        at_return, response = callbacks[0]
        self.assertFalse(response['paused'])
        self.assertEqual(at_return['status'], 'COMPLETED')
        self.assertEqual(at_return['result']['quote_status'], 'verified')
        self.assertEqual(at_return['result']['platform_reports']['source']['cart']['basket_total_minor'], 28000)
        self.assertFalse(at_return['context']['guided']['cart_observing'])
        self.assertIsNone(mobile_host._overlay_task(at_return))
        self.assertEqual(done['status'], 'COMPLETED')
        self.assertFalse(any(e.get('type') == 'WORKBENCH_PAUSED' for e in self.store.events(self.id)))


if __name__ == '__main__':
    unittest.main()
