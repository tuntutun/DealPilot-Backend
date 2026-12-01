"""Keep a locally evidenced applied badge despite non-numeric OCR glyph errors."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
               str(ROOT / 'kernel/DealPilot-Algorithm')]
from guided_offer_proof import read_offers
from guided_offer_regions import texts_match


class OfferStatusOcrTests(unittest.TestCase):
    def setUp(self):
        # A compact replay of the 2026-12-01 saved Taobao card, including the
        # badge's actual geometry. The other card has no applied badge.
        self.records = [
            {'text': '已亨优惠', 'bounds': [1097, 1743, 1224, 1778]},
            {'text': '立减优惠', 'bounds': [385, 1783, 556, 1824]},
            {'text': '¥500', 'bounds': [133, 1785, 284, 1844]},
            {'text': '有效期至2026.12.16 23:59', 'bounds': [384, 1854, 809, 1889]},
            {'text': '无使用门槛', 'bounds': [120, 1857, 302, 1892]},
            {'text': '立减优惠', 'bounds': [384, 1190, 554, 1234]},
            {'text': '¥500', 'bounds': [134, 1193, 281, 1254]},
            {'text': '无使用门槛 有效期至2026.12.16 23:59', 'bounds': [103, 1263, 809, 1304]},
        ]
        self.row = {
            'label': '立减优惠（已享优惠）', 'kind': 'DIRECT_DISCOUNT',
            'amount_minor': 50000, 'threshold_minor': 0, 'scope': 'UNKNOWN',
            'state': 'AUTO_APPLIED', 'applied': 'APPLIED',
            'source_text': '¥500 立减优惠 无使用门槛 有效期至2026.12.16 23:59 已享优惠',
            'source_fragments': ['¥500', '立减优惠', '无使用门槛', '有效期至2026.12.16 23:59', '已享优惠'],
            'evidence_ref': 'frame', 'evidence_bounds': [32, 628, 966, 693],
            'coordinate_space': 'normalized_1000',
        }

    def read(self, row=None, records=None):
        return read_offers({}, self.records if records is None else records,
                           [self.row if row is None else row], 'frame',
                           {'width': 1280, 'height': 2772})[0]['offers']

    def test_saved_applied_badge_survives_local_glyph_variant(self):
        offers = self.read()
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0]['amount_minor'], 50000)
        self.assertEqual(offers[0]['application'], 'applied')
        self.assertIn('已享优惠', offers[0]['source_text'])
        self.assertEqual(offers[0]['evidence_ref'], 'frame')

    def test_other_card_is_not_marked_applied_from_page_badge(self):
        row = copy.deepcopy(self.row)
        row['source_fragments'].remove('已享优惠')
        row['source_text'] = row['source_text'].replace(' 已享优惠', '')
        row['evidence_bounds'] = [32, 418, 966, 482]
        self.assertEqual(self.read(row)[0]['application'], 'observed')

    def test_glyph_fix_cannot_change_negative_status_or_amount(self):
        for text in ('未享优惠', '未亨优惠', '不可享优惠'):
            self.assertFalse(texts_match('已享优惠', text))
        self.assertFalse(texts_match('立减优惠500元', '立滅优惠50.0元'))
        self.assertFalse(texts_match('满5000元减500元', '满500元减500元'))
        self.assertTrue(texts_match('店铺优惠', '店鋪优惠'))
        self.assertTrue(texts_match('无使用门槛', '无便用门槛'))

    def test_wrong_frame_badge_cannot_support_current_card(self):
        records = copy.deepcopy(self.records)
        records[0]['source_frame_ref'] = 'other-frame'
        self.assertFalse(any(o['application'] == 'applied' for o in self.read(records=records)))


if __name__ == '__main__':
    unittest.main()
