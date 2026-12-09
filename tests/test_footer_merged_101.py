"""0.5.101 JD cart: OCR merged the footer amount into the checkout caption."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping  # noqa: F401  (Android shims)
import guided_cart_footer as footer
import guided_pages as pages
import guided_user_cart as cart

CASE = json.loads((Path(__file__).parent / 'fixtures/jd-footer-merged-101.json').read_text())


class MergedFooterTests(unittest.TestCase):
    def read(self, crop_records):
        frame = {'observation_id': CASE['ref'], 'width': CASE['width'], 'height': CASE['height'],
                 'package': 'com.jingdong.app.mall', 'targets': [], 'screenshot_path': 'saved-cart.png'}
        runtime = Mock()
        runtime._frame_words.return_value = CASE['records']
        runtime.text_reader.read_crop.return_value = crop_records
        runtime.engine.call.return_value = {'evidence_refs': [CASE['ref']], 'data': {
            'page': {'page_type': 'CART', 'platform': 'JD'}, 'cart': CASE['model']}}
        with patch.object(cart, 'visible_image_rows', return_value=[]), \
                patch.object(cart, 'reading_fingerprint', return_value=CASE['ref']):
            facts = cart.read(runtime, 'task', {'platform': 'JD', 'user_cart_ack': 'confirmed'},
                              frame, lambda: True, model=False)
        return facts, runtime

    def test_caption_is_split_off_and_the_clipped_amount_dropped(self):
        rows = footer.split_amount_caption(CASE['records'], CASE['height'])
        checkout = footer.checkout_records(rows, CASE['height'])
        self.assertEqual([r['text'] for r in checkout], ['领券结算(1)'])
        left = checkout[0]['bounds'][0]
        # The visible price ends near x=736 and the red button starts near x=762.
        self.assertTrue(736 <= left <= 790, checkout[0]['bounds'])
        self.assertFalse(any(r['text'].strip() == '71.15' for r in rows))
        self.assertEqual(rows, footer.split_amount_caption(rows, CASE['height']))
        # A product-row price with a caption-like tail is not a footer.
        row = {'text': '271.15 去结算', 'bounds': [395, 859, 733, 898]}
        self.assertEqual(footer.split_amount_caption([row], CASE['height']), [row])

    def test_count_and_the_reread_total_reach_a_verified_basket_quote(self):
        facts, runtime = self.read(CASE['crop_records_assumed'])
        self.assertEqual(facts['selected_count'], 1)
        self.assertEqual(facts['basket_total_minor'], 27115)
        self.assertEqual(pages.missing_cart(facts), [])
        self.assertEqual(facts['footer_diagnostic']['reason'], 'supported')
        crop = runtime.text_reader.read_crop.call_args[0][1]
        self.assertLessEqual(crop[2], 790)

    def test_the_clipped_amount_alone_never_becomes_the_total(self):
        facts, _ = self.read([])
        self.assertIsNone(facts.get('basket_total_minor'))
        self.assertNotEqual(facts.get('cart_total_minor'), 7115)
        facts, _ = self.read([{'text': '71.15', 'bounds': [632, 2104, 737, 2162],
                               'source_frame_ref': CASE['ref'], 'crop_ref': 'c'}])
        self.assertIsNone(facts.get('basket_total_minor'))


if __name__ == '__main__':
    unittest.main()
