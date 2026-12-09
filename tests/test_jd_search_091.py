"""0.5.91 real run (2026-12-02, 小米手环): JD's search bar, idle input page and results page."""
import re
import unittest

from test_search_cart_079 import observation
import guided_pages as pages
import guided_search as search

QUERY = '小米手环'


class JdSearchPagesTests(unittest.TestCase):
    def test_results_page_with_caption_and_rows_is_results_for_that_query(self):
        page = observation('jd-results-091.json')
        assessment = search.assess(page)
        self.assertEqual(pages.page(page), 'SEARCH_RESULTS')
        self.assertEqual(pages.result_query(page, assessment), QUERY)

    def test_idle_input_page_types_first_then_taps_the_search_button(self):
        page = observation('jd-search-input-idle-091.json')
        self.assertEqual(pages.page(page), 'SEARCH_INPUT')
        assessment = {**search.assess(page), 'search_scope': 'GLOBAL'}
        typed = search.operation(page, assessment, QUERY, {})
        self.assertEqual((typed['native_intent'], typed['target_id']), ('TYPE_SEARCH', 'n2'))
        # 0.5.100: the button can stay clickable=false after typing; a coordinate
        # tap on it still submits, as a finger would.
        filled = observation('jd-search-input-idle-091.json', n2=QUERY)
        action = search.operation(filled, {**search.assess(filled), 'search_scope': 'GLOBAL'}, QUERY, {})
        self.assertEqual((action['native_intent'], action['target_id']), ('SUBMIT_SEARCH', 'n6'))

    def test_recorded_search_label_submits_through_clickable_parent(self):
        page = observation('jd-search-parent-20261204.json')
        page.update(width=1280, height=2772)
        query = '小米18 Pro 新品手机'
        assessment = {**search.assess(page), 'search_scope': 'GLOBAL'}
        action = search.operation(page, assessment, query, {})
        self.assertEqual((action['native_intent'], action['target_id']), ('SUBMIT_SEARCH', 'n5'))
        self.assertIsNone(search.operation(page, {**assessment, 'search_scope': 'SHOP'}, query, {}))
        parent = next(n for n in page['targets'] if n['id'] == 'n5')
        parent['enabled'] = False
        self.assertIsNone(search.operation(page, assessment, query, {}))
        parent['enabled'] = True
        parent['clickable'] = False
        # No clickable ancestor at all: tap the visible label itself (0.5.100).
        action = search.operation(page, assessment, query, {})
        self.assertEqual((action['native_intent'], action['target_id']), ('SUBMIT_SEARCH', 'n6'))

    def test_current_recorded_parent_submits_without_tapping_suggestions(self):
        page = observation('jd-search-parent-20261208.json')
        page.update(width=1280, height=2772)
        query = '小米18 Pro'
        assessment = {**search.assess(page), 'search_scope': 'GLOBAL'}
        action = search.operation(page, assessment, query, {})
        self.assertEqual((action['native_intent'], action['target_id'], action['x'], action['y']),
                         ('SUBMIT_SEARCH', 'n5', 1113, 389))
        self.assertIsNone(search.operation(page, {**assessment, 'search_scope': 'UNKNOWN'}, query, {}))
        # A page wrapper is not a search button, even when it contains the label:
        # the tap goes to the label, never the wrapper's centre.
        parent = next(n for n in page['targets'] if n['id'] == 'n5')
        parent['bounds'] = [0, 0, 1280, 2772]
        action = search.operation(page, assessment, query, {})
        self.assertEqual(action['target_id'], 'n6')
        self.assertTrue(1021 <= action['x'] <= 1206 and 362 <= action['y'] <= 418, action)

    def test_home_bar_is_tapped_on_its_blank_part_not_a_hot_word(self):
        page = observation('jd-home-chips-091.json')
        action = search.operation(page, search.assess(page), QUERY, {'runtime': {}})
        self.assertEqual(action['native_intent'], 'OPEN_SEARCH')
        # Hot words end at x=559 ("徕卡影像"), 拍照购 starts at 763.
        self.assertTrue(559 < action['x'] < 763, action)



import time
import test_guided_shopping as flow


class ReopenTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    semantic_reader = flow.GuidedFlowTests.semantic_reader
    task = flow.GuidedFlowTests.task
    confirm_review = flow.GuidedFlowTests.confirm_review
    choose = flow.GuidedFlowTests.choose
    wait = flow.GuidedFlowTests.wait

    def test_a_search_bar_tap_that_left_home_unchanged_is_sent_once_more(self):
        self.bridge.routes[('home', 'OPEN_SEARCH')] = 'home'
        self.task()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and self.store.get_task(self.id)['status'] != 'ERROR':
            time.sleep(.02)
        self.assertEqual(self.bridge.operations.count('OPEN_SEARCH'), 2)
        self.assertNotIn('TYPE_SEARCH', self.bridge.operations)
        self.assertEqual(sum(e['kind'] == 'GUIDED_SEARCH_REOPEN' for e in self.store.events(self.id)), 1)

    def test_actual_parent_button_reaches_results_once_without_extra_model_or_polling(self):
        import copy
        import json
        from pathlib import Path
        from unittest.mock import Mock
        fixture = json.loads((Path(__file__).parent / 'fixtures' / 'jd-search-parent-native-096.json').read_text())
        self.demand.return_value['data']['search_query'] = '小米18 Pro'
        bridge, original = self.bridge, self.bridge.state
        def state():
            if bridge.page == 'input':
                bridge.views['input'] = copy.deepcopy(fixture['before']['targets'])
                field = next(n for n in bridge.views['input'] if n['ref'] == 'n1')
                field.update(text=bridge.query, value=bridge.query)
                bridge.metadata['input'] = {'width': 1280, 'height': 2772}
            return original()
        bridge.state = state
        self.runtime._pause = Mock()
        self.task('JD')
        self.wait('pick')
        self.assertEqual(bridge.operations, ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertEqual(bridge.submitted_query, '小米18 Pro')
        submit = next(e for e in self.store.events(self.id)
                      if e['kind'] == 'GUIDED_ACTION' and e['data']['intent'] == 'SUBMIT_SEARCH')
        self.assertEqual(submit['data']['target_id'], 'n5')
        self.runtime._pause.assert_not_called()
        self.assertEqual([call.args[0] for call in self.engine.call.call_args_list], ['demand'])

    def test_typed_search_taps_a_search_button_that_never_turns_clickable(self):
        # 0.5.100: after typing, JD's "搜索 按钮" stayed clickable=false; the
        # coordinate tap still submits, so it must not wait for the flag.
        from unittest.mock import Mock
        bridge = self.bridge
        original = bridge.state

        def state():
            if bridge.page == 'input':
                typed = 'TYPE_SEARCH' in bridge.operations
                bridge.views['input'] = [
                    flow.node('back', '返回', 12),
                    flow.node('field', bridge.query if typed else '', 70, editable=True, focused=True,
                              className='android.widget.EditText'),
                    flow.node('submit', '搜索 按钮', 130, clickable=False,
                              className='android.view.ViewGroup')]
            return original()
        bridge.state = state
        self.runtime._pause = Mock()
        self.task('JD')
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:4], ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.runtime._pause.assert_not_called()

    def test_a_home_frame_without_the_search_bar_is_read_again(self):
        # 0.5.100 event 10821: a JD home frame read mid-transition had the tabs and
        # channels but no search bar; the step stopped instead of reading again.
        import json
        from pathlib import Path
        from unittest.mock import Mock
        state = json.loads((Path(__file__).parent / 'fixtures' / 'jd-home-045.json').read_text())
        # The bar itself is missing; its separate 搜索 label is still drawn.
        bar = [n for n in state['targets'] if re.search('搜索栏|拍照购', n.get('text') or '')]
        partial = [n for n in state['targets'] if n not in bar]
        bridge, reads = self.bridge, {'home': 0}
        bridge.metadata['home'] = {k: state[k] for k in ('width', 'height', 'selectedSkuAdd')}
        original = bridge.state

        def state_():
            if bridge.page == 'home' and not bridge.operations[1:]:
                # Count only the reads the search step itself makes.
                reads['home'] += any(e['kind'] == 'GUIDED_SEARCH_SURFACE' for e in self.store.events(self.id))
                bridge.views['home'] = state['targets'] if reads['home'] > 2 else partial
            return original()
        bridge.state = state_
        self.runtime._pause = Mock()
        self.task('JD', text='华为手机')
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:4], ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertGreater(reads['home'], 2)
        self.assertLessEqual(self.runtime._pause.call_count, 3)  # at most 1.5 s

if __name__ == '__main__':
    unittest.main()
