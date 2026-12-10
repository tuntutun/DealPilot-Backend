"""0.5.107 real sheets that were saved folded: each must now expand by its own control.

Records are the phone's ML Kit output and the PP-OCR shadow output for the same
screenshot; both must give the same decision. Page area above the sheets is blanked.
"""
import copy
import json
import unittest
from pathlib import Path

import test_cart_amount_drawer_060  # noqa: F401  (repository imports)
import guided_offer_surface as viewer

FIXTURE = Path(__file__).parent / 'fixtures/offer-expand-107'
DATA = json.loads((FIXTURE / 'ocr.json').read_text())


def bound(name, engine, cart=False, records=None):
    case = DATA[name]
    frame = {'observation_id': case['observation_id'], 'width': case['width'], 'height': case['height'],
             'package': case['package'], 'screenshot_path': str(FIXTURE / (name + '.png'))}
    words = copy.deepcopy(case['records'][engine]) if records is None else records
    observation = {'package': case['package'], 'width': case['width'], 'height': case['height'], 'targets': []}
    if cart:
        observation['cart_offer_probe'] = True
    return viewer.bind(observation, frame, words), words


class OfferExpand107Tests(unittest.TestCase):
    def test_jd_detail_drawer_opens_all_applied_offers(self):
        for engine in ('mlkit', 'ppocr'):
            with self.subTest(engine=engine):
                observation, words = bound('jd-detail-drawer', engine)
                self.assertEqual(observation['offer_surface']['name'], '京东优惠明细')
                action = viewer.expand(observation, words, [])
                self.assertEqual(action['target_text'], '全部优惠')
                self.assertTrue(viewer.inside(action['visual_offer_control'], observation['offer_surface']['bounds']))
                self.assertIsNone(viewer.expand(observation, words, ['全部优惠']))

    def test_jd_cart_amount_sheet_binds_and_unfolds_each_row_once(self):
        for engine in ('mlkit', 'ppocr'):
            with self.subTest(engine=engine):
                self.assertNotIn('offer_surface', bound('jd-cart-amount', engine)[0], 'only inside a cart probe')
                observation, words = bound('jd-cart-amount', engine, cart=True)
                self.assertEqual(observation['offer_surface']['kind'], 'cart_amount_breakdown')
                self.assertEqual(viewer.cart_discount_state(observation, words), 'collapsed')
                visited = []
                for label in ('促销', '优惠券', '红包'):
                    action = viewer.expand(observation, words, visited)
                    self.assertEqual(action['target_text'], label)
                    self.assertTrue(action['visual_breakdown_row'])
                    # The tap is on the arrow at the right, never the amount or the checkout row.
                    self.assertGreater(action['visual_offer_control'][0], 980)
                    self.assertLess(action['visual_offer_control'][3], 1700)
                    visited.append(label)
                self.assertIsNone(viewer.expand(observation, words, visited))

    def test_taobao_cart_sheet_without_ocr_close_still_binds_from_pixels(self):
        observation, words = bound('taobao-cart-amount', 'mlkit', cart=True)
        self.assertNotIn('X', [r['text'] for r in words], 'ML Kit skipped the close glyph here')
        surface = observation['offer_surface']
        self.assertEqual(surface['kind'], 'cart_amount_breakdown')
        self.assertGreater(surface['close_bounds'][0], 960)
        for engine in ('mlkit', 'ppocr'):
            with self.subTest(engine=engine):
                observation, words = bound('taobao-cart-amount', engine, cart=True)
                # "店铺优惠含官方立减" is one OCR line; "一¥115v" / "-¥115" both carry the pixel ∨.
                action = viewer.expand(observation, words, [])
                self.assertEqual(action['target_text'], '店铺优惠')

    def test_a_folded_row_label_never_borrows_another_rows_amount(self):
        observation, words = bound('jd-cart-amount', 'ppocr', cart=True)
        moved = [{**r, 'bounds': [r['bounds'][0], r['bounds'][1] + 200, r['bounds'][2], r['bounds'][3] + 200]}
                 if r['text'] == '促销' else r for r in words]
        observation, moved = bound('jd-cart-amount', 'ppocr', cart=True, records=moved)
        self.assertNotEqual(viewer.expand(observation, moved, [])['target_text'], '促销')


if __name__ == '__main__':
    unittest.main()
