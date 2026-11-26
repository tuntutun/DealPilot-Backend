"""A drawer drawn as a web layer is closed before the phone is handed back (0.5.71 Taobao)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
import guided_offer_scan as scan_module
from guided_offer_scan import OfferScan

TB = 'com.taobao.taobao'
TOOLBAR = ['加入购物车', '店铺', '客服', '收藏']


def product_page(**extra):
    # The tree under an open Weex drawer still shows the product page's toolbar.
    targets = [{'id': str(i), 'text': t, 'bounds': [i * 200, 2200, i * 200 + 180, 2300], 'center': [i * 200 + 90, 2250]}
               for i, t in enumerate(TOOLBAR)]
    return {'package': TB, 'observation_id': 'o', 'targets': targets,
            'native_state': {}, 'width': 1080, 'height': 2340, **extra}


class RestoreTests(unittest.TestCase):
    def scan(self):
        runtime = Mock()
        scan = OfferScan(runtime, 'task', {'guided': {'title': '小米手环10Pro', 'query': '小米手环'}}, 1)
        scan.package = TB
        scan.product_changed = Mock(return_value=False)
        scan.action = Mock(return_value=True)
        scan.after = Mock(side_effect=lambda predicate, waits=None: product_page())
        return scan

    def restore(self, scan, probes):
        scan.read = Mock(return_value=product_page())
        scan.probe = Mock(side_effect=probes)
        with patch.object(scan_module, 'page_kind', return_value='PRODUCT_DETAIL'), \
             patch.object(scan_module.pages, 'detail_title', return_value=None), \
             patch.object(scan_module.pages, 'page', return_value='PRODUCT_DETAIL'):
            return scan.restore('PRODUCT_DETAIL')

    def test_tree_alone_cannot_prove_a_visual_drawer_closed(self):
        scan = self.scan()
        scan.seen_visual_drawer = True
        scan.observation = product_page()  # the last picture failed: no offer_surface
        self.assertFalse(self.restore(scan, [(product_page(), None)]))
        scan.action.assert_not_called()

    def test_a_drawer_still_in_the_fresh_picture_is_closed(self):
        scan = self.scan()
        scan.seen_visual_drawer = True
        scan.observation = product_page()
        surface = {'ref': 'f', 'bounds': [0, 400, 1080, 2200], 'close_bounds': [990, 470, 1030, 510]}
        open_drawer = (product_page(offer_surface=surface), {'observation_id': 'f'})
        closed = (product_page(), {'observation_id': 'g'})
        with patch.object(scan_module, 'surface_name', side_effect=lambda o: '优惠' if o.get('offer_surface') else None):
            self.assertTrue(self.restore(scan, [open_drawer, closed]))
        action = scan.action.call_args.args[1]
        self.assertEqual(action['native_intent'], 'CLOSE_OFFER_VIEW')
        self.assertEqual(action['visual_offer_close'], [990, 470, 1030, 510])

    def test_without_a_visual_drawer_the_tree_is_enough(self):
        scan = self.scan()
        scan.observation = product_page()
        self.assertTrue(self.restore(scan, []))
        scan.action.assert_not_called()
        scan.probe.assert_not_called()


if __name__ == '__main__':
    unittest.main()
