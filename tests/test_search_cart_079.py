"""0.5.79 real run (2026-11-27): JD search editor, notification banner, user's own search, grey cart."""
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
import test_mobile_host  # noqa: F401  (Android shims)
import test_guided_shopping as flow
import guided_cart_isolation as isolation
import guided_pages as pages
import guided_search as search
from guided_offer_regions import valid_records

FIXTURES = ROOT / 'tests' / 'fixtures'


def observation(name, **edit):
    data = json.loads((FIXTURES / name).read_text())
    targets = []
    for c in data['controls']:
        text = edit.get(c['id'], c['text']) or ''
        b = c['bounds']
        targets.append({'id': c['id'], 'parent_id': c['parent_id'], 'text': text, 'resource_id': c['resource_id'],
                        'class': c['class'], 'bounds': b, 'clickable': c['clickable'], 'editable': c['editable'],
                        'enabled': True, 'value': text if c['editable'] else None,
                        'center': [(b[0] + b[2]) // 2, (b[1] + b[3]) // 2]})
    return {'package': data['package'], 'observation_id': name, 'width': 1080, 'height': 2340, 'targets': targets,
            'input_allowed': True, 'native_state': {'protocol': 1, 'screenReady': True, 'stateVersion': 1, 'windows': data['windows']}}


class JdSearchInputTests(unittest.TestCase):
    def test_id_less_editor_with_search_button_is_the_input_page(self):
        page = observation('jd-search-input-079.json')
        assessment = search.assess(page)
        self.assertEqual(assessment['page_type'], 'SEARCH_INPUT')
        self.assertEqual(pages.page(page), 'SEARCH_INPUT')
        typed = search.operation(page, {**assessment, 'search_scope': 'GLOBAL'}, '小米17 Ultra 顶配版', {})
        self.assertEqual((typed['native_intent'], typed['target_id']), ('TYPE_SEARCH', 'n2'))
        filled = observation('jd-search-input-079.json', n2='小米17 Ultra 顶配版')
        submit = search.operation(filled, {**search.assess(filled), 'search_scope': 'GLOBAL'}, '小米17 Ultra 顶配版', {})
        self.assertEqual((submit['native_intent'], submit['target_id']), ('SUBMIT_SEARCH', 'n6'))

    def test_unknown_scope_or_other_shop_does_not_type(self):
        page = observation('jd-search-input-079.json')
        self.assertIsNone(search.operation(page, search.assess(page), '小米17 Ultra', {}))
        self.assertIsNone(search.jd_search_input({**page, 'package': 'com.taobao.taobao'}))


class BannerTests(unittest.TestCase):
    def test_heads_up_notification_over_the_search_button_is_detected(self):
        page = observation('taobao-banner-079.json')
        self.assertEqual(search.system_banner(page)['id'], 432)
        windows = [w for w in page['native_state']['windows'] if w['id'] != 432]
        self.assertIsNone(search.system_banner({**page, 'native_state': {**page['native_state'], 'windows': windows}}))


class GreyCartTests(unittest.TestCase):
    def test_selected_row_survives_ocr_glyphs_and_grey_background(self):
        root = FIXTURES / 'cart-grey-079'
        frame = {'observation_id': 'grey', 'screenshot_path': str(root / 'screen.png'), 'width': 1080, 'height': 2340}
        words = valid_records(json.loads((root / 'ocr.json').read_text())['records'])
        model = json.loads((root / 'model.json').read_text())['cart']
        rows = isolation.visible_image_rows(model, words, frame, None, partial_details=True)
        selected = [r for r in rows if r.get('selected') is True]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['title'], '小米17ultra徕卡版手机官方旗舰')
        self.assertEqual(selected[0]['spec'], '黑银色、16GB+1TB')
        self.assertEqual(sum(r.get('selected') is False for r in rows), 3)

    def test_ocr_title_tolerance_keeps_model_numbers_apart(self):
        self.assertTrue(pages.cart_name_matches('小米17ultra徕卡版手机官方旗舰', '小米17utra侠卡版手机官方旗舰 x1'))
        self.assertFalse(pages.cart_name_matches('小米17ultra徕卡版手机', '小米18ultra徕卡版手机'))
        self.assertFalse(pages.cart_name_matches('小米18 Pro新品手机小米官方', '小米17utra侠卡版手机官方旗舰'))


class UserSearchTests(unittest.TestCase):
    setUp = flow.GuidedFlowTests.setUp
    tearDown = flow.GuidedFlowTests.tearDown
    semantic_reader = flow.GuidedFlowTests.semantic_reader
    task = flow.GuidedFlowTests.task
    wait = flow.GuidedFlowTests.wait
    confirm_review = flow.GuidedFlowTests.confirm_review
    choose = flow.GuidedFlowTests.choose

    def test_after_a_stop_the_users_own_results_page_continues_to_product_choice(self):
        self.bridge.routes[('home', 'OPEN_SEARCH')] = 'home'
        self.task()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and self.store.get_task(self.id)['status'] != 'ERROR':
            time.sleep(.02)
        self.assertEqual(self.store.get_task(self.id)['status'], 'ERROR')
        self.bridge.page = 'results'
        operations = list(self.bridge.operations)
        self.runtime.control(self.id, {'action': 'resume'})
        picked = self.wait('pick')
        self.assertTrue(picked['context']['guided']['search_by_user'])
        self.assertNotIn('TYPE_SEARCH', self.bridge.operations[len(operations):])
        self.assertTrue(any(e['kind'] == 'GUIDED_SEARCH_BY_USER' for e in self.store.events(self.id)))


if __name__ == '__main__':
    unittest.main()
