"""Replay JD's three ¥6449.o0 failures with bounded fractional OCR normalization."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping
import guided_user_cart as cart
import guided_pages as pages
from dealpilot_algorithm.purchase import purchase_report

CASES = json.loads((Path(__file__).parent / 'fixtures/jd-footer-fraction-089.json').read_text())['cases']


class FooterFractionTests(unittest.TestCase):
    def setUp(self):
        self.case = copy.deepcopy(CASES[0])
        self.frame = {'observation_id': self.case['ref'], 'width': 1280, 'height': 2772,
                      'package': 'com.jingdong.app.mall', 'targets': [], 'screenshot_path': 'saved-cart.png'}
        self.checkout = [r for r in self.case['records'] if '结算' in r['text']]

    def row(self, text, **fields):
        return {'text': text, 'bounds': [674, 2573, 905, 2638], **fields}

    def recover(self, text, expected=644900, **fields):
        facts = {'selected_count': 1}
        cart.recover_footer_total(facts, {'selected_count': 1, 'total_minor': expected},
            self.checkout + [self.row(text, **fields)], self.frame, Mock(return_value=[]))
        return facts

    def test_three_actual_reads_complete_cart_quote_with_original_evidence(self):
        for case in CASES:
            with self.subTest(event=case['event_id']):
                runtime = Mock()
                runtime._frame_words.return_value = case['records']
                runtime.text_reader.read_crop.return_value = case['crop_records']
                runtime.engine.call.return_value = {'evidence_refs': [case['ref']], 'data': {
                    'page': {'page_type': 'CART', 'platform': 'JD'}, 'cart': case['model']}}
                frame = {**self.frame, 'observation_id': case['ref']}
                with patch.object(cart, 'visible_image_rows', return_value=[]), \
                        patch.object(cart, 'reading_fingerprint', return_value=case['ref']):
                    facts = cart.read(runtime, 'task', {'platform': 'JD', 'user_cart_ack': 'confirmed'},
                                      frame, lambda: True, model=False)
                self.assertEqual(facts['basket_total_minor'], 644900)
                self.assertEqual(pages.missing_cart(facts), [])
                self.assertEqual(facts['footer_diagnostic']['reason'], 'supported')
                evidence = facts['total_evidence'][0]
                self.assertEqual(evidence['text'], '¥6449.o0')
                self.assertEqual(evidence['normalized_text'], '6449.00')
                self.assertEqual(evidence['source_frame_ref'], case['ref'])
                self.assertEqual(evidence['normalization'], 'fractional_o_to_zero')
                self.assertTrue(evidence['crop_ref'])
                self.assertEqual(runtime.text_reader.read_crop.call_count, 1)
                report = purchase_report({'platform': 'JD', 'cart': facts, 'cart_frame_ref': case['ref']}, quote_verified=True)
                self.assertEqual(report['baseline']['amount_minor'], 644900)
                self.assertIsNone(facts['target_total_minor'])
                runtime.device.tap.assert_not_called()

    def test_single_zero_confusion_preserves_other_fraction_digits(self):
        for text, amount, normalized in [('¥6449.o0', 644900, '6449.00'),
                ('￥6449.0O', 644900, '6449.00'), ('¥12.O9', 1209, '12.09'),
                ('¥2,438.5o', 243850, '2,438.50')]:
            with self.subTest(text=text):
                facts = self.recover(text, amount)
                self.assertEqual(facts['cart_total_minor'], amount)
                self.assertEqual(facts['total_evidence'][0]['normalized_text'], normalized)

    def test_ambiguous_prefix_integer_or_decimal_never_gets_guessed(self):
        for text in ('y6449.o0', 'x6449.O0', '6449.o0', '¥6449.oo', '¥6449.OO',
                     '¥6449,o0', '¥6449o00', '¥6449..o0', '¥644o.00', '¥6449.o',
                     '共减¥6449.o0', 'PLUS预计再省¥6449.o0', '¥6449.o0起', '¥6449.l0'):
            with self.subTest(text=text):
                self.assertNotIn('cart_total_minor', self.recover(text))

    def test_different_model_amount_or_stale_other_row_stays_unverified(self):
        self.assertNotIn('cart_total_minor', self.recover('¥6449.o0', 644990))
        for fields in ({'bounds': [674, 1400, 905, 1465]},
                       {'bounds': [674, 2656, 905, 2690]}, {'source_frame_ref': 'previous'}):
            self.assertNotIn('cart_total_minor', self.recover('¥6449.o0', **fields))

    def test_conflicting_explicit_amount_is_not_overridden_by_normalized_crop(self):
        facts = {'selected_count': 1}
        cart.recover_footer_total(facts, self.case['model'], self.checkout+[self.row('¥6449.90')],
            self.frame, Mock(return_value=[self.row('¥6449.o0')]))
        self.assertNotIn('cart_total_minor', facts)
        self.assertEqual(facts['footer_diagnostic']['reason'], 'footer_amount_conflict')


if __name__ == '__main__':
    unittest.main()
