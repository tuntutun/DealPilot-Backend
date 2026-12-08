"""Offer entry decided by the page alone (0.5.72 run, 2026-11-26)."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
import test_mobile_host  # noqa: F401  (Android shims)
from event_device import targets_for_state
import guided_offer_scan as scan_module
import guided_pages as pages
from guided_offer_scan import OfferScan

FIXTURE = json.loads((ROOT / 'tests/fixtures/jd-applied-row-072.json').read_text())


def jd_detail(state=None):
    state = state or FIXTURE['state']
    return {'package': state['packageName'], 'width': state['width'], 'height': state['height'],
            'targets': targets_for_state(state), 'native_state': state, 'observation_id': 'jd-detail'}


def edit_row(change):
    state = copy.deepcopy(FIXTURE['state'])
    obs = jd_detail(state)
    row = next(n for n in obs['targets'] if pages.label(n).startswith('已享受：，'))
    for raw in state['targets']:
        if raw.get('id') == row['id'] or raw.get('text') == pages.label(row) or raw.get('desc') == pages.label(row):
            change(raw)
    return jd_detail(state)


class JdAppliedRowTests(unittest.TestCase):
    def test_applied_row_opens_the_offer_drawer_without_a_model(self):
        obs = jd_detail()
        self.assertIsNone(pages.entry(obs))
        action = pages.offer_action(obs, True)
        self.assertEqual(action['native_intent'], 'OPEN_DISCOUNT_PANEL')
        row = next(n for n in obs['targets'] if n['id'] == action['target_id'])
        self.assertTrue(pages.label(row).startswith('已享受'))
        self.assertEqual((action['x'], action['y']), (540, 1394))

    def test_only_jd_detail_rows_qualify(self):
        self.assertIsNone(pages.offer_action({**jd_detail(), 'package': 'com.taobao.taobao'}, True))

    def test_claim_wording_is_not_an_entry(self):
        def claim(raw):
            for key in ('text', 'desc', 'contentDescription'):
                if raw.get(key):
                    raw[key] = raw[key] + '，立即领取'
        self.assertIsNone(pages.offer_action(edit_row(claim), True))

    def test_narrow_row_is_not_an_entry(self):
        def narrow(raw):
            b = raw.get('bounds')
            if isinstance(b, dict):
                b['right'] = b['left'] + 400
            elif isinstance(b, list):
                b[2] = b[0] + 400
        self.assertIsNone(pages.offer_action(edit_row(narrow), True))


class MissingEntryTests(unittest.TestCase):
    def run_scan(self, frame):
        runtime = Mock()
        runtime._frame_words.return_value = []
        guide = {'title': '商品', 'query': '商品'}
        scan = OfferScan(runtime, 'task', {'guided': guide}, 1)
        scan.product_changed = Mock(return_value=False)
        scan.semantic_flow = Mock(side_effect=lambda o, *a, **k: o)
        obs = {'package': 'com.taobao.taobao', 'observation_id': 'o', 'targets': [], 'native_state': {},
               'width': 1080, 'height': 2340}
        with patch.object(scan_module.pages, 'page', return_value='PRODUCT_DETAIL'), \
             patch.object(scan_module.pages, 'detail_title', return_value='商品'), \
             patch.object(scan_module, 'surface_name', return_value=None):
            scan.run(obs, frame)
        return scan, guide

    def test_page_without_rule_entry_gets_a_bounded_image_fallback(self):
        scan, guide = self.run_scan({'observation_id': 'o', 'screenshot_url': 'x'})
        scan.semantic_flow.assert_called_once()
        self.assertEqual(scan.semantic.state['inspection_limit'], 2)
        self.assertNotIn('offer_entry_absent', guide)
        self.assertTrue(scan.needs_manual_recovery)

    @patch.object(scan_module, 'USE_MODEL_FOR_MISSING_ENTRY', False)
    def test_disabled_fallback_records_the_rule_gap_without_a_model(self):
        scan, guide = self.run_scan({'observation_id': 'o', 'screenshot_url': 'x'})
        scan.semantic_flow.assert_not_called()
        self.assertTrue(guide['offer_entry_absent'])

    def test_unpictured_page_still_gets_the_fallback(self):
        scan, guide = self.run_scan(None)
        scan.semantic_flow.assert_called_once()
        self.assertNotIn('offer_entry_absent', guide)


if __name__ == '__main__':
    unittest.main()
