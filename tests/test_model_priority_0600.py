"""Doubao slots go to the most urgent waiting call (0.6.0: the cart spec waited 27 s)."""
import threading
import time
import unittest

import test_guided_shopping  # noqa: F401
from mobile_host import PrioritySlots, role_priority


class PrioritySlotTests(unittest.TestCase):
    def test_urgent_waiter_overtakes_earlier_background_waiter(self):
        slots = PrioritySlots(1)
        self.assertTrue(slots.acquire(timeout=1))
        order = []

        def wait(name, priority):
            while not slots.acquire(timeout=.05, priority=priority):
                pass
            order.append(name)
            time.sleep(.05)
            slots.release()

        background = threading.Thread(target=wait, args=('offers', 2))
        background.start()
        time.sleep(.1)
        urgent = threading.Thread(target=wait, args=('cart', 0))
        urgent.start()
        time.sleep(.1)
        slots.release()
        background.join(2)
        urgent.join(2)
        self.assertEqual(order, ['cart', 'offers'])

    def test_free_slot_is_not_held_back_without_a_more_urgent_waiter(self):
        slots = PrioritySlots(2)
        self.assertTrue(slots.acquire(timeout=.1, priority=2))
        self.assertTrue(slots.acquire(timeout=.1, priority=2))
        self.assertFalse(slots.acquire(timeout=.05, priority=0))

    def test_role_levels(self):
        self.assertEqual(role_priority('page_info', 'CART_FACTS'), 0)
        self.assertEqual(role_priority('demand'), 0)
        self.assertEqual(role_priority('offer_reader'), 2)
        self.assertEqual(role_priority('offer_interpreter'), 2)
        self.assertEqual(role_priority('evidence_reviewer'), 1)


if __name__ == '__main__':
    unittest.main()
