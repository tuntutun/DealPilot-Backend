"""Same-frame JD cart entry landmarks stay separate from exact quote evidence."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import test_guided_shopping
import guided_pages as pages
import guided_offer_surface as surface
from guided_offer_scan import OfferScan

CASES = json.loads((Path(__file__).parent / 'fixtures/jd-footer-currency-087.json').read_text())['cases']


def frame(case):
    return {'observation_id': case['ref'], 'width': 1280, 'height': 2772, 'targets': [],
            'package': 'com.jingdong.app.mall', 'screenshot_path': 'saved-cart.png',
            'native_state': {'observerEpoch': 'fixture', 'windowId': 1, 'width': 1280,
                             'height': 2772, 'packageName': 'com.jingdong.app.mall', 'screenReady': True}}


def refined(case):
    # Replay the native merge contract: retain original amount + checkout,
    # replace the selection/details controls with their recorded crop reads.
    return [r for r in case['navigation_records'] if '购物车' in r['text'] or
            '结算' in r['text'] or r['text'].startswith('y6998.')] + case['navigation_refined_controls']


class CartOfferCurrencyTests(unittest.TestCase):
    def test_original_first_capture_and_refined_second_capture_locate_only_details(self):
        for index, case in enumerate(CASES):
            current = frame(case)
            self.assertTrue(surface.jd_cart_footer_proof(current, case['navigation_records']))
            self.assertEqual(pages.cart_photo_kind(current, case['navigation_records']), 'cart_screenshot')
            self.assertEqual(surface.cart_entry(current, case['navigation_records']) is not None, index == 0)
            action = surface.cart_entry(current, refined(case))
            self.assertEqual(action['target_text'], '明细')
            self.assertEqual(action['visual_offer_ref'], case['ref'])
            self.assertEqual(action['cart_checkout_bounds'], [992, 2614, 1180, 2660])
            self.assertLess(action['visual_cart_offer_entry'][2], 992 - 1280 * .04)

    def test_missing_duplicate_or_wrong_location_amount_never_proves_cart(self):
        for mutation in ('missing', 'duplicate', 'item_price', 'unknown_prefix', 'wrong_package'):
            case = copy.deepcopy(CASES[0]); current = frame(case); rows = refined(case)
            amount = next(r for r in rows if r['text'].startswith('y6998.'))
            if mutation == 'missing': rows.remove(amount)
            elif mutation == 'duplicate': rows.append(copy.deepcopy(amount))
            elif mutation == 'item_price': amount['bounds'] = [522, 1114, 887, 1167]
            elif mutation == 'unknown_prefix': amount['text'] = 'z6998.00'
            else: current['package'] = 'com.taobao.taobao'
            self.assertFalse(surface.jd_cart_footer_proof(current, rows), mutation)
            self.assertIsNone(surface.cart_entry(current, rows), mutation)

    def test_details_words_actions_and_checkout_exclusion_stay_strict(self):
        for text in ('共减滅¥500.00|明组へ', '共减滅¥500.00|领取', '明细',
                     '共减滅¥500.00|明细立即结算', '共减滅¥500.00|明细领取'):
            rows = refined(copy.deepcopy(CASES[1]))
            next(r for r in rows if r['text'].startswith('共减'))['text'] = text
            self.assertIsNone(surface.cart_entry(frame(CASES[1]), rows), text)
        rows = refined(copy.deepcopy(CASES[1]))
        next(r for r in rows if r['text'].startswith('共减'))['bounds'] = [950, 2656, 1180, 2689]
        self.assertIsNone(surface.cart_entry(frame(CASES[1]), rows))

    def test_scan_can_request_details_without_replacing_the_verified_quote(self):
        for index, case in enumerate(CASES):
            runtime = Mock(); current = frame(case)
            runtime._frame_words.return_value = case['navigation_records']
            runtime.text_reader.read_cart_offer.return_value = {
                'source_frame_ref': case['ref'], 'records': refined(case)}
            runtime._guide_action.return_value = False  # No live phone action.
            quote = {'basket_total_minor': 699800, 'selected_count': 1, 'quote_scope': 'user_selected_cart'}
            guide = {'cart': copy.deepcopy(quote)}
            OfferScan(runtime, 'task', {'guided': guide}, 1, scope='cart:' + case['ref']).cart(current, current)
            self.assertEqual(guide['cart'], quote)
            action = runtime._guide_action.call_args.args[4]
            self.assertEqual(action['target_text'], '明细')
            self.assertLess(action['x'], action['cart_checkout_bounds'][0])
            self.assertEqual(runtime.text_reader.read_cart_offer.call_count, index)


if __name__ == '__main__':
    unittest.main()
