"""Choosing the other platform after a finished side (0.5.72 run, 2026-11-26)."""
import copy
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
import test_mobile_host  # noqa: F401  (Android shims)
import guided_shopping
from guided_shopping import GuidedShopping, compare_query


class CompareQueryTests(unittest.TestCase):
    def test_search_term_plus_bought_spec_not_the_listing_title(self):
        guide = {'query': '小米18pro', 'title': '小米18Pro手机新品上市小米徕卡双两亿超清影像小米官方旗舰店官网',
                 'cart': {'selected_items': [{'title': '小米18 Pro新品手机小米官方', 'spec': '黑色、16GB+1024GB、官方标配'}]}}
        self.assertEqual(compare_query(guide), '小米18pro 黑色 16GB+1024GB')

    def test_cart_spec_label_and_repeated_words_are_dropped(self):
        self.assertEqual(compare_query({'query': '小米18pro 白色', 'cart': {'spec': '已选：白色、12GB+512GB'}}),
                         '小米18pro 白色 12GB+512GB')

    def test_add_evidence_when_cart_rows_are_not_read_yet(self):
        self.assertEqual(compare_query({'query': 'iPhone 17', 'cart': {'item_details_pending': True},
                                        'add_evidence': {'spec': '蓝色 / 256 GB'}}), 'iPhone 17 蓝色 256 GB')

    def test_a_spec_that_names_the_model_replaces_the_short_search_term(self):
        # 0.5.100: searched "小米手环" on Taobao, bought "小米手环11 NFC版、银色".
        self.assertEqual(compare_query({'query': '小米手环', 'cart': {'spec': '小米手环11 NFC版、银色'}}),
                         '小米手环11 NFC版 银色')

    def test_several_bought_items_leave_the_search_term_alone(self):
        cart = {'selected_items': [{'title': 'a', 'spec': '黑色'}, {'title': 'b', 'spec': '白色'}]}
        self.assertEqual(compare_query({'query': '小米18pro', 'cart': cart}), '小米18pro')


class FakeStore:
    def __init__(self, context):
        self.task = {'id': 't', 'context': context}
        self.events = []

    def get_task(self, task_id):
        return copy.deepcopy(self.task)

    def update_task(self, task_id, patch):
        self.task.update(copy.deepcopy(patch))

    def event(self, task_id, kind, **data):
        self.events.append(kind)


class Host(GuidedShopping):
    def __init__(self, context):
        self.store = FakeStore(context)
        self._condition = threading.Condition(threading.RLock())


def pending_cart_context(state='pending'):
    return {'platform_reports': {'source': {'cart_frame_ref': 'c1', 'cart': {'item_details_pending': True}}},
            'guided_readings': {'source': {'cart': {'ref': 'c1', 'state': state}}}}


class PreferenceTests(unittest.TestCase):
    def test_pending_rows_defer_the_record_to_their_reading(self):
        host = Host(pending_cart_context())
        with patch.object(guided_shopping.guided_preferences, 'record_later') as record:
            self.assertTrue(host._defer_preference('t', 'source'))
            record.assert_not_called()
            report = host.store.task['context']['platform_reports']['source']
            self.assertTrue(report['preference_pending'])
            host._preference_after_cart('t', 'source')
            record.assert_called_once_with(host.store, 't', 'source')
            self.assertNotIn('preference_pending', host.store.task['context']['platform_reports']['source'])
            host._preference_after_cart('t', 'source')
            record.assert_called_once()

    def test_rows_already_read_are_recorded_at_finish(self):
        host = Host(pending_cart_context('read'))
        self.assertFalse(host._defer_preference('t', 'source'))


class CompareRefineTests(unittest.TestCase):
    """0.5.100: the Taobao cart rows landed 14 s after JD's search opened."""

    def rows_read(self, host):
        context = host.store.task['context']
        context['platform_reports']['source']['cart'] = {'spec': '小米手环11 NFC版、银色'}
        context['guided_readings']['source']['cart']['state'] = 'read'

    def test_pending_rows_keep_the_flag_then_replace_the_term_on_a_later_try(self):
        host, guide = Host(pending_cart_context()), {'query': '小米手环', 'compare_spec_pending': True}
        self.assertFalse(host._compare_refine('t', guide))
        self.assertEqual(guide, {'query': '小米手环', 'compare_spec_pending': True})
        self.rows_read(host)
        self.assertTrue(host._compare_refine('t', guide))
        self.assertEqual(guide, {'query': '小米手环11 NFC版 银色'})
        self.assertEqual(host.store.events, ['GUIDED_COMPARE_QUERY'])

    def test_typing_waits_for_the_rows_being_read(self):
        host, guide = Host(pending_cart_context()), {'query': '小米手环', 'compare_spec_pending': True}
        host._pause = lambda task_id, seconds: self.rows_read(host)
        self.assertTrue(host._compare_refine('t', guide, wait=20))
        self.assertEqual(guide['query'], '小米手环11 NFC版 银色')

    def test_rows_that_never_arrive_stop_waiting_and_keep_the_term(self):
        host, guide = Host(pending_cart_context()), {'query': '小米手环', 'compare_spec_pending': True}
        with patch.object(guided_shopping.time, 'monotonic', side_effect=[0, 0, 30]):
            host._pause = lambda task_id, seconds: False
            self.assertFalse(host._compare_refine('t', guide, wait=20))
        self.assertEqual(guide, {'query': '小米手环'})


if __name__ == '__main__':
    unittest.main()
