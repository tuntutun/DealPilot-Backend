"""0.5.102 real run (task dc8718d7): Taobao cart spec OCR read 环 as 坏."""
import unittest

import test_guided_shopping  # noqa: F401  (Android shims)
import guided_cart_image as image
from guided_shopping import compare_query

TITLE = '超级立减 小米手环11智能手环运动'
# OCR records of the selected row, cart frame 45d8aaea.
ROW = [{'text': '超级立减小米手环11智能手环运动 x1', 'bounds': [404, 433, 995, 467]},
       {'text': '小米手坏11NFC版黑色>', 'bounds': [405, 495, 767, 527]},
       {'text': '店铺优惠后¥349 ¥499>', 'bounds': [405, 613, 796, 649]}]


class CartSpecOcrTests(unittest.TestCase):
    def test_the_chosen_spec_is_proved_despite_the_glyph_error(self):
        self.assertTrue(image._configuration_matches('小米手环11NFC版黑色', ROW, TITLE))

    def test_a_different_colour_or_model_still_does_not_match(self):
        self.assertFalse(image._configuration_matches('小米手环11NFC版银色', ROW, TITLE))
        self.assertFalse(image._configuration_matches('小米手环10NFC版黑色', ROW, TITLE))

    def test_the_other_platform_then_searches_the_chosen_spec(self):
        self.assertEqual(compare_query({'query': '小米手环', 'cart': {'spec': '小米手环11NFC版黑色'}}),
                         '小米手环11NFC版黑色')


if __name__ == '__main__':
    unittest.main()
