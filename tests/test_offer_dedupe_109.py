"""0.5.109: the same offer read in another field order, and repeated cart 满减 tags, show once."""
import unittest

import test_cart_amount_drawer_060  # noqa: F401  (repository imports)
from offer_interpretation import group_observations, same_offer
from guided_pages import threshold_note


def offer(text, ref):
    return {'text': text, 'evidence_ref': ref, 'product': '小佩无线智能饮水机MAX2', 'applied_in': 'detail_display'}


class OfferDedupe109Tests(unittest.TestCase):
    def test_reordered_fields_of_one_card_are_one_offer(self):
        a = offer('已享优惠；会员店铺优惠券（限领1张)；¥5；入会；入会后可享；满69可用', 'f1')
        b = offer('¥5；会员店铺优惠券（限领1张)；入会；入会后可享；满69可用', 'f2')
        self.assertTrue(same_offer(a, b))
        rows = group_observations([a, b])
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]['source_variants']), {a['text'], b['text']})

    def test_different_values_stay_separate(self):
        for other in ('¥5；会员店铺优惠券（限领2张)；入会；入会后可享；满69可用',
                      '¥10；会员店铺优惠券（限领1张)；入会；入会后可享；满69可用',
                      '¥5；会员店铺优惠券（限领1张)；不可叠加；满69可用'):
            self.assertFalse(same_offer(offer('¥5；会员店铺优惠券（限领1张)；入会；入会后可享；满69可用', 'f1'),
                                        offer(other, 'f2')), other)

    def test_cart_threshold_tags_are_listed_once_per_rule(self):
        facts = {'threshold_promotions': {'discount_total_minor': 7090, 'promotions': [
            {'text': '可享满500减50>6期免息 7天价保', 'status': 'listed'},
            {'text': '可享满500减50 >7天价保', 'status': 'listed'},
            {'text': '%满500减50|还差151可减50', 'status': 'gap'},
            {'text': '满300减30', 'status': 'applied'}]}}
        note = threshold_note(facts)
        self.assertEqual(note.count('满500减50'), 2, note)  # listed once + the unmet gap once
        self.assertIn('满300减30（已满足）', note)
        self.assertNotIn('%', note)
        self.assertIn('底部显示共优惠 70.9 元', note)


if __name__ == '__main__':
    unittest.main()
