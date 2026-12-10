"""Glyph-confusable OCR comparison (2026-12-09), with real ML Kit misreads from the logs."""
import unittest

import test_guided_shopping  # noqa: F401  (Android shims)
import guided_cart_image as image
import guided_offer_regions as regions
from guided_shopping import compare_query

TITLE = '超级立减 小米手环11智能手环运动'
# 0.5.102 task dc8718d7, Taobao cart frame 45d8aaea: the selected row.
ROW = [{'text': '超级立减小米手环11智能手环运动 x1', 'bounds': [404, 433, 995, 467]},
       {'text': '小米手坏11NFC版黑色>', 'bounds': [405, 495, 767, 527]},
       {'text': '店铺优惠后¥349 ¥499>', 'bounds': [405, 613, 796, 649]}]


class ConfusableTests(unittest.TestCase):
    def test_real_misreads_still_prove_the_text(self):
        self.assertTrue(image._configuration_matches('小米手环11NFC版黑色', ROW, TITLE))
        self.assertTrue(regions.texts_match('领国家补贴', '领国家朴贴后约¥296.65'))   # 0.5.101 JD cart
        self.assertTrue(regions.texts_match('购买预计可得', '购买预计可得33积分'))
        self.assertEqual(compare_query({'query': '小米手环', 'cart': {'spec': '小米手环11NFC版黑色'}}),
                         '小米手环11NFC版黑色')

    def test_colour_size_digits_and_letters_never_bend(self):
        self.assertFalse(image._configuration_matches('小米手环11NFC版银色', ROW, TITLE))
        self.assertFalse(image._configuration_matches('小米手环10NFC版黑色', ROW, TITLE))
        self.assertFalse(image._configuration_matches('小米手环11NFD版黑色', ROW, TITLE))
        self.assertFalse(regions.texts_match('大号手环', '小号手坏'))
        self.assertFalse(regions.texts_match('已享优惠', '己享优惠'))

    def test_negation_unrelated_characters_and_too_many_swaps_fail(self):
        self.assertFalse(regions.texts_match('享国家补贴', '未亨国家补贴'))
        self.assertFalse(regions.texts_match('手环享券', '手坏亨券'))
        self.assertFalse(regions.texts_match('小米手环', '小米手表'))
        self.assertIsNone(regions.confusable_find('环', '坏'))

    def test_the_table_never_lists_a_critical_character(self):
        pairs = regions._CONFUSABLE_DATA['observed'] + regions._CONFUSABLE_DATA['glyph']
        self.assertTrue(all(len(p) == 2 and p[0] != p[1] for p in pairs))
        self.assertFalse([p for p in pairs if set(p) & regions.CRITICAL])
        self.assertIn('坏', regions.CONFUSABLE['环'])


if __name__ == '__main__':
    unittest.main()
