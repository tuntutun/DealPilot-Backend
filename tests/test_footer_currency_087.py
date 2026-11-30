"""Replay current JD footer evidence without repairing amount digits or punctuation."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping
import guided_user_cart as cart
import guided_pages as pages
from dealpilot_algorithm.purchase import purchase_report

CASES = json.loads((Path(__file__).parent / 'fixtures/jd-footer-currency-087.json').read_text())['cases']


class FooterCurrencyTests(unittest.TestCase):
    def setUp(self):
        self.case = copy.deepcopy(CASES[0])
        self.frame = {'observation_id': self.case['ref'], 'width': 1280, 'height': 2772,
                      'package': 'com.jingdong.app.mall', 'targets': [], 'screenshot_path': 'saved-cart.png'}

    def recover(self, records=None, crop=None, model=None, facts=None):
        facts = {'selected_count': 1} if facts is None else facts
        reader = Mock(return_value=crop or [])
        cart.recover_footer_total(facts, model or self.case['model'],
                                  self.case['records'] if records is None else records, self.frame, reader)
        return facts, reader

    def amount(self, text, **fields):
        return {'text': text, 'bounds': [672, 2574, 903, 2632], **fields}

    def records(self, text):
        return [self.amount(text)] + [r for r in self.case['records'] if '结算' in r['text']]

    def test_both_actual_failed_reads_reach_a_verified_basket_quote(self):
        for case in CASES:
            with self.subTest(event=case['event_id']):
                frame = {**self.frame, 'observation_id': case['ref']}
                runtime = Mock()
                runtime._frame_words.return_value = case['records']
                runtime.text_reader.read_crop.return_value = case['crop_records']
                runtime.engine.call.return_value = {'evidence_refs': [case['ref']], 'data': {
                    'page': {'page_type': 'CART', 'platform': 'JD'}, 'cart': case['model']}}
                with patch.object(cart, 'visible_image_rows', return_value=[]), \
                        patch.object(cart, 'reading_fingerprint', return_value=case['ref']):
                    facts = cart.read(runtime, 'task', {'platform': 'JD', 'user_cart_ack': 'confirmed'},
                                      frame, lambda: True, model=False)
                self.assertEqual(facts['basket_total_minor'], 699800)
                self.assertIsNone(facts['target_total_minor'])
                self.assertEqual(pages.missing_cart(facts), [])
                self.assertEqual(facts['selected_count'], 1)
                self.assertFalse(facts['item_details_complete'])
                evidence = facts['total_evidence'][0]
                self.assertEqual(evidence['source_frame_ref'], case['ref'])
                self.assertEqual(evidence['normalized_text'], '6998.00')
                self.assertIn(evidence['text'], ('y6998.00', 'x6998.00'))
                self.assertEqual(facts['footer_diagnostic']['reason'], 'supported')
                self.assertEqual(runtime.text_reader.read_crop.call_count, case['event_id'] == 382357)
                report = purchase_report({'platform': 'JD', 'cart': facts, 'cart_frame_ref': case['ref']},
                                         quote_verified=True)
                self.assertEqual(report['baseline']['amount_minor'], 699800)
                runtime.device.tap.assert_not_called()

    def test_prefix_variants_keep_original_evidence_and_only_explicit_decimals(self):
        for prefix in ('y', 'Y', 'v', 'V', 'x', 'X'):
            with self.subTest(prefix=prefix):
                facts, reader = self.recover(self.records(prefix + '6,998.00'))
                self.assertEqual(facts['cart_total_minor'], 699800)
                self.assertEqual(facts['total_evidence'][0]['text'], prefix + '6,998.00')
                self.assertEqual(facts['total_evidence'][0]['normalized_text'], '6,998.00')
                reader.assert_not_called()

    def test_unknown_prefix_or_changed_digits_and_decimal_do_not_get_repaired(self):
        for text in ('y6998.o0', 'y699800', 'y6998', 'y6998.0O', 'y6998,00', 'y6998..00',
                     '6998o00', 'z6998.00', '共减y6998.00', 'y6998.00起', 'y6998.01', 'y699.80'):
            with self.subTest(text=text):
                facts, _ = self.recover(self.records(text))
                self.assertNotIn('cart_total_minor', facts)

    def test_row_price_discount_line_and_other_capture_cannot_verify_the_total(self):
        checkout = [r for r in self.case['records'] if '结算' in r['text']]
        for row in (self.amount('y6998.00', bounds=[672, 1400, 903, 1458]),
                    self.amount('y6998.00', bounds=[583, 2656, 908, 2690]),
                    self.amount('y6998.00', source_frame_ref='previous-cart')):
            with self.subTest(row=row):
                facts, _ = self.recover(checkout + [row], crop=[row])
                self.assertNotIn('cart_total_minor', facts)

    def test_ocr_amount_conflict_and_count_conflict_cannot_follow_model(self):
        facts, _ = self.recover(self.records('y6997.00'), crop=[self.amount('x6998.00')])
        self.assertNotIn('cart_total_minor', facts)
        self.assertEqual(facts['footer_diagnostic']['reason'], 'footer_amount_conflict')
        for fields in ({'selected_count': 2}, {'selected_count': 1, 'footer_conflicts': ['cart_total_minor']},
                       {'selected_count': 0}):
            facts, reader = self.recover(self.records('y6998.00'), facts=fields)
            self.assertNotIn('cart_total_minor', facts)
            reader.assert_not_called()

    def test_without_unique_checkout_geometry_amount_stays_unverified(self):
        for records in ([self.amount('y6998.00')], self.records('y6998.00') + [
                {'text': '去结算(1)', 'bounds': [1000, 2450, 1200, 2510]}]):
            facts, reader = self.recover(records)
            self.assertNotIn('cart_total_minor', facts)
            self.assertEqual(facts['footer_diagnostic']['reason'], 'checkout_geometry_unconfirmed')
            reader.assert_not_called()


if __name__ == '__main__':
    unittest.main()
