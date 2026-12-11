"""A model box that encloses the one exact OCR label binds to that label (0.6.0 JD "全部优惠(2)")."""
import unittest

import test_guided_shopping  # noqa: F401
from guided_offer_semantic import anchored, binds

W, H = 1080, 2340
OCR = [434, 1215, 648, 1248]


class AnchorTests(unittest.TestCase):
    def test_real_jd_box_encloses_the_label(self):
        model = [424, 1209, 651, 1266]
        self.assertFalse(binds(model, OCR, W, H))
        self.assertTrue(anchored(model, OCR, W, H))

    def test_sideways_or_oversized_boxes_do_not_bind(self):
        self.assertFalse(anchored([424, 1215, 600, 1248], OCR, W, H))   # cuts the label
        self.assertFalse(anchored([300, 1100, 800, 1400], OCR, W, H))   # mostly other content


if __name__ == '__main__':
    unittest.main()
