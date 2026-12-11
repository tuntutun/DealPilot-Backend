"""The user selects the spec and adds to cart; the agent only reads the selected cart."""
import unittest

import test_guided_shopping as flow
import guided_shopping


class UserOwnedAddTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    reading = flow.GuidedFlowTests.reading

    def test_after_offers_the_user_adds_and_the_agent_only_reads_the_selected_cart(self):
        self.assertFalse(guided_shopping.AGENT_ADDS_TO_CART)
        self.task('JD', 'https://item.jd.com/123456.html')
        waiting = self.wait('cart_select')
        request = waiting['manual_request']
        self.assertEqual([b['id'] for b in request['buttons']], ['open_cart', 'confirm_cart', 'finish'])
        self.assertIn('加入购物车', request['instructions'])
        self.assertNotIn('add_selected', [b['id'] for b in request['buttons']])
        # The user picks a spec, taps Add and opens the cart in the shopping app.
        self.bridge.page = 'cart'
        self.choose(waiting, 'confirm_cart')
        result = self.wait('result', 'COMPLETED')
        facts = result['context']['guided']['cart']
        self.assertEqual(facts['quote_scope'], 'user_selected_cart')
        self.assertEqual(result['result']['quote_status'], 'verified')
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)
        self.assertNotIn('SELECT_CART_ROW', self.bridge.operations)
        self.assertNotIn('DESELECT_CART_ROW', self.bridge.operations)

    def test_after_the_user_adds_the_assistant_opens_the_cart_and_reads_it(self):
        # 0.5.109 feedback: the cart entry is on the detail page; the user should not
        # have to navigate there. Spec and Add stay the user's; ticking is never changed.
        self.task('JD', 'https://item.jd.com/123456.html')
        waiting = self.wait('cart_select')
        self.assertEqual(self.bridge.page, 'detail')
        self.choose(waiting, 'open_cart')
        result = self.wait('result', 'COMPLETED')
        self.assertEqual(self.bridge.operations.count('OPEN_CART'), 1)
        self.assertEqual(result['context']['guided']['cart']['quote_scope'], 'user_selected_cart')
        for operation in ('ADD_SELECTED_SKU', 'SELECT_CART_ROW', 'DESELECT_CART_ROW'):
            self.assertNotIn(operation, self.bridge.operations)

    def test_a_cart_opened_by_the_assistant_is_quoted_only_with_this_item_ticked(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        waiting = self.wait('cart_select')
        self.bridge.other_checked = True  # another cart line is still ticked: 结算(2)
        self.choose(waiting, 'open_cart')
        again = self.wait('cart_select')
        self.assertIn('请只勾选本次加购的这一件', again['manual_request']['instructions'])
        self.assertEqual([b['id'] for b in again['manual_request']['buttons']], ['confirm_cart', 'finish'])
        self.assertTrue(again['context']['guided']['quote_pending'])
        self.assertNotIn('DESELECT_CART_ROW', self.bridge.operations)
        self.bridge.other_checked = False  # the user unticks it
        self.choose(again, 'confirm_cart')
        result = self.wait('result', 'COMPLETED')
        self.assertEqual(result['context']['guided']['cart']['selected_count'], 1)

    def test_agent_add_button_is_rejected_on_the_new_invitation(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        waiting = self.wait('cart_select')
        with self.assertRaises(ValueError):
            self.choose(waiting, 'add_selected')


if __name__ == '__main__':
    unittest.main()


class DrawerEndTests(unittest.TestCase):
    """0.5.53 Taobao drawer: two offers and the estimate disclaimer fit on one screen."""
    surface = {'offer_surface': {'bounds': [0, 430, 1080, 2180], 'content_bounds': [65, 540, 1015, 2172]}}

    def rows(self, *items):
        return [{'text': t, 'bounds': [40, y, 700, y + 45]} for t, y in items]

    def test_visible_disclaimer_or_blank_space_ends_the_drawer_without_scrolling(self):
        from guided_offer_surface import content_ended
        shown = self.rows(('更多优惠', 950), ('同地址下单部分地区满69包邮', 1060), ('购买预计可得599积分', 1160),
                          ('以上优惠为系统根据可享活动/优惠的预估值，查看详情>', 2060))
        self.assertTrue(content_ended(self.surface, shown))
        self.assertTrue(content_ended(self.surface, shown[:3]))

    def test_a_drawer_filled_to_its_bottom_still_scrolls(self):
        from guided_offer_surface import content_ended
        full = self.rows(*[('满%d减%d' % (100 * i, 10 * i), 600 + 140 * i) for i in range(1, 11)])
        self.assertFalse(content_ended(self.surface, full))
        self.assertFalse(content_ended({}, full))


class DemandSearchTests(unittest.TestCase):
    def test_only_current_model_questions_use_the_web(self):
        from guided_shopping import needs_web_search
        from dealpilot_algorithm.workflow import _needs_current_product as temporal
        for text in ['小米最新手机', '今年的新款苹果手机', '2026款MacBook Air', '小米刚出的平板']:
            self.assertTrue(needs_web_search(text, temporal(text), False), text)
        for text in ['小米18 Pro', '索尼WH-1000XM6耳机', '蓝牙耳机', '洗衣机 10公斤 滚筒']:
            self.assertFalse(needs_web_search(text, temporal(text), False), text)
        self.assertFalse(needs_web_search('最新款iPhone', True, True))


class PreferenceTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    task = flow.GuidedFlowTests.task
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    reading = flow.GuidedFlowTests.reading

    def finished(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        waiting = self.wait('cart_select')
        self.bridge.page = 'cart'
        self.choose(waiting, 'confirm_cart')
        return self.wait('result', 'COMPLETED')

    def recorded(self):
        import time
        for _ in range(60):
            kinds = [e['kind'] for e in self.store.events(self.id)]
            if 'PREFERENCE_RECORDED' in kinds or 'PREFERENCE_SKIPPED' in kinds:
                return kinds
            time.sleep(.05)
        return kinds

    def test_selected_cart_is_recorded_in_the_background_and_offered_to_the_next_demand(self):
        import guided_preferences as prefs
        result = self.finished()
        self.assertIsNone(result['manual_request'])
        self.assertIn('PREFERENCE_RECORDED', self.recorded())
        rows = prefs.load(self.store.data_dir)
        self.assertEqual(rows[-1]['task_id'], self.id)
        self.assertEqual(rows[-1]['source'], 'user_selected_cart')
        self.assertTrue(rows[-1]['items'][0]['title'])
        self.assertEqual(rows[-1]['basket_total_minor'], result['context']['guided']['cart']['basket_total_minor'])
        history = prefs.recent(self.store.data_dir)
        self.assertEqual(history[0]['platform'], 'JD')
        # The next demand receives the history as reference data.
        first = self.id
        self.task('JD', 'https://item.jd.com/123456.html')
        self.wait('cart_select')
        sent = self.demand.call_args.args[2]
        self.assertEqual(sent['purchase_history'][0]['chosen'], history[0]['chosen'])
        self.assertIn('不能替代', sent['purchase_history_note'])
        self.assertNotEqual(first, self.id)

    def test_record_is_replaced_per_task_and_bounded(self):
        import guided_preferences as prefs
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for i in range(prefs.KEEP + 5):
                prefs.save(folder, {'task_id': 't%d' % i, 'items': [{'title': 'x'}]})
            prefs.save(folder, {'task_id': 't%d' % (prefs.KEEP + 4), 'items': [{'title': 'changed'}]})
            rows = prefs.load(folder)
            self.assertEqual(len(rows), prefs.KEEP)
            self.assertEqual(rows[-1]['items'][0]['title'], 'changed')
            self.assertEqual(len({r['task_id'] for r in rows}), prefs.KEEP)

    def test_a_failed_recording_never_touches_the_task(self):
        import guided_preferences as prefs
        from unittest import mock
        result = self.finished()
        self.recorded()
        with mock.patch.object(prefs, 'save', side_effect=OSError('disk full')):
            prefs.record_later(self.store, self.id, 'SOURCE').join(2)
        events = [e for e in self.store.events(self.id) if e['kind'] == 'PREFERENCE_SKIPPED']
        self.assertTrue(events)
        self.assertEqual(self.store.get_task(self.id)['status'], result['status'])
