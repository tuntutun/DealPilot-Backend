"""A 满减 line on an unticked cart row is not the ticked item's offer (0.6.0 JD run)."""
import json
from pathlib import Path
import unittest

import test_guided_shopping  # noqa: F401  (puts the kernel on sys.path)
import guided_cart_promotions as promotions
import guided_pages as pages

SAMPLE = json.loads((Path(__file__).parent / 'fixtures/jd-cart-0600/ocr.json').read_text())
FRAME = {'observation_id': 'jd', 'width': SAMPLE['width'], 'height': SAMPLE['height'], 'targets': []}
TICKED_ROW = [0, 470, 1080, 1180]      # 小佩宠物无线饮水机MAX2
UNTICKED_ROW = [0, 1290, 1080, 1810]   # 小米手环11, shows "可享满500减50"


class PromotionAttributionTests(unittest.TestCase):
    def found(self):
        return promotions.read(FRAME, SAMPLE['records'], 'jd')

    def test_list_promotion_needs_a_selected_row(self):
        self.assertIn('满500减50', self.found()['promotions'][0]['text'])
        for boxes in ([], [None], [TICKED_ROW]):
            kept = promotions.attribute(self.found(), boxes)
            self.assertEqual(kept['promotions'], [])
            self.assertIn('满500减50', kept['unattributed_promotions'][0]['text'])

    def test_promotion_inside_selected_row_is_kept(self):
        kept = promotions.attribute(self.found(), [UNTICKED_ROW])
        self.assertEqual(len(kept['promotions']), 1)

    def test_footer_discount_is_basket_level(self):
        kept = promotions.attribute(self.found(), [])
        self.assertEqual(kept['discount_total_minor'], 8291)
        note = pages.threshold_note({'threshold_promotions': kept})
        self.assertNotIn('500', note)
        self.assertIn('82.91', note)


if __name__ == '__main__':
    unittest.main()
