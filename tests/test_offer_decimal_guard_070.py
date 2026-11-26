"""Money punctuation conflicts never become verified offers or public raw claims."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping  # Loads the packaged runtime and pinned algorithm.
from guided_offer_proof import read_offers
from guided_readings import HandoffReadings, offer_summary, project


REF = 'd' * 32
DIMENSIONS = {'width': 1280, 'height': 2772}
BOX = [40, 100, 900, 150]


def offer(text, **fields):
    return {'label': '淘金币抵扣', 'kind': 'COINS', 'source_text': text,
            'condition': text, 'evidence_ref': REF, 'evidence_bounds': BOX[:],
            'source_fragments': [text], 'coordinate_space': 'pixels', **fields}


def read(candidate, records, *, native=False):
    native_facts = {'offers': [{'text': candidate['source_text']}]} if native else {}
    return read_offers(native_facts, records, [] if native else [candidate],
                       REF, DIMENSIONS)[0]


class OfferDecimalGuardTests(unittest.TestCase):
    def assert_unverified(self, facts, text):
        self.assertFalse([row for row in facts['offers']
                          if row.get('verification') == 'image_verified'
                          and row.get('text') == text], facts)

    def test_decimal_and_integer_disagreement_is_rejected_in_both_directions(self):
        for observed, proposed in [('259.99', '25999'), ('25999', '259.99')]:
            for native in (False, True):
                with self.subTest(observed=observed, proposed=proposed, native=native):
                    text = '淘金币可抵' + proposed + '元'
                    candidate = offer(text)
                    facts = read(candidate, [{'text': '淘金币可抵' + observed + '元', 'bounds': BOX}],
                                 native=native)
                    self.assert_unverified(facts, text)

    def test_legitimate_integer_and_decimal_values_are_not_rescaled(self):
        for value, minor in [('25999', 2599900), ('259.99', 25999)]:
            with self.subTest(value=value):
                text = '淘金币可抵' + value + '元'
                facts = read(offer(text, amount_minor=minor), [{'text': text, 'bounds': BOX}])
                accepted = next(row for row in facts['offers'] if row.get('verification') == 'image_verified')
                self.assertEqual(accepted['text'], text)
                self.assertEqual(accepted['amount_minor'], minor)

    def test_decimal_threshold_conflict_cannot_use_whole_text_support(self):
        for observed, proposed in [('259.99', '25999'), ('25999', '259.99')]:
            with self.subTest(observed=observed, proposed=proposed):
                text = '满' + proposed + '元减5元优惠券'
                facts = read(offer(text, kind='SHOP_COUPON'),
                             [{'text': '满' + observed + '元减5元优惠券', 'bounds': BOX}])
                self.assert_unverified(facts, text)

    def test_direct_discount_1400_and_14_decimal_conflict_is_never_accepted(self):
        for observed, proposed in [('1400', '14.00'), ('14.00', '1400')]:
            for native in (False, True):
                with self.subTest(observed=observed, proposed=proposed, native=native):
                    text = '立减' + proposed + '元'
                    candidate = offer(text, label='立减优惠', kind='DIRECT_DISCOUNT')
                    facts = read(candidate, [{'text': '立减' + observed + '元', 'bounds': BOX}],
                                 native=native)
                    self.assert_unverified(facts, text)

    def test_structured_amount_and_threshold_cannot_override_supported_source(self):
        text = '满259.99元减5元优惠券'
        facts = read(offer(text, kind='SHOP_COUPON', amount_minor=50000, threshold_minor=2599900),
                     [{'text': text, 'bounds': BOX}])
        for row in facts['offers']:
            self.assertNotEqual(row.get('amount_minor'), 50000)
            self.assertNotEqual(row.get('threshold_minor'), 2599900)

    def test_an_adjacent_card_cannot_lend_its_decimal_to_the_selected_card(self):
        text = '淘金币可抵259.99元'
        records = [{'text': '淘金币可抵25999元', 'bounds': BOX},
                   {'text': '平台红包可抵259.99元', 'bounds': [40, 500, 900, 550]}]
        facts = read(offer(text, amount_minor=25999), records)
        self.assert_unverified(facts, text)

    def test_adjacent_card_fragments_cannot_manufacture_a_complete_coin_offer(self):
        text = '淘金币可抵259.99元'
        candidate = offer(text, source_fragments=['淘金币', '可抵259.99元'])
        records = [{'text': '淘金币', 'bounds': [40, 100, 200, 150]},
                   {'text': '平台红包可抵259.99元', 'bounds': [40, 500, 900, 550]}]
        self.assert_unverified(read(candidate, records), text)

    def test_failed_reread_retains_raw_diagnostics_but_not_the_wrong_public_amount(self):
        # These are the real conflicting sentences from the 79b4cab0 capture.
        # Model/OCR calls are simulated: no image recognition or device input occurs.
        raw = '淘金币海金币可抵25999元'
        candidate = offer('淘金币 淘金币可抵259.99元', amount_minor=25999)
        reading = {'section': 'offers', 'ref': REF, 'state': 'pending', 'reading_epoch': 'epoch',
                   'platform': 'TAOBAO_FAMILY', 'title': '示例商品', **DIMENSIONS,
                   'native': {'surface': {'bounds': [0, 80, 1280, 600]}, 'offers': []}}
        key = ('task', 'source', 'offers:' + REF, REF)
        guide = {'platform': 'TAOBAO_FAMILY', 'step': 'read_offers', 'reading_epoch': 'epoch',
                 'offer_evidence': [{'ref': REF, 'scope': 'detail'}]}
        task = {'status': 'RUNNING', 'context': {'guided': guide, 'runtime': {'side': 'SOURCE'},
                'guided_readings': {'source': {key[2]: copy.deepcopy(reading)}}}}
        with tempfile.TemporaryDirectory() as folder:
            runtime = Mock()
            runtime._stopping.is_set.return_value = False
            runtime._condition = threading.RLock()
            runtime._reading_jobs = {key}
            runtime.store.data_dir = Path(folder)
            runtime.store.get_task.return_value = task
            runtime.store.update_task.side_effect = lambda _, patch: task.update(patch)
            runtime._frame_words.return_value = [{'text': raw, 'bounds': BOX}]
            runtime.text_reader.read_crop.return_value = []
            runtime.engine.call.return_value = {'data': {
                'page': {'platform': 'TAOBAO_FAMILY', 'page_type': 'OFFER_PANEL', 'page_loaded': True},
                'discount': {'offers': [candidate], 'unknowns': []}}}
            HandoffReadings._read_saved(runtime, key, reading)
        saved = task['context']['guided_readings']['source'][key[2]]
        self.assertEqual(saved['state'], 'partial')
        self.assertIn(raw, json.dumps(saved['facts']['issues'], ensure_ascii=False))
        public = task['context']['guided']['purchase']['missing_information']
        self.assertTrue(public)
        self.assertTrue(any('淘金币' in row.get('source_text', '') for row in public))
        self.assertFalse(any('25999' in row.get('source_text', '') for row in public), public)
        self.assertNotIn('25999', task['context']['guided']['background_note'])

    def test_legacy_saved_gaps_are_projected_safely_without_destroying_raw_evidence(self):
        raw = '淘金币海金币可抵25999元'
        gap = {'field': 'offer_evidence', 'reason': 'reward_details_unconfirmed',
               'source_text': raw, 'evidence_ref': REF, 'blocks_cart_quote': False}
        reading = {'ref': REF, 'state': 'partial', 'facts': {
            'offers': [], 'issues': [{'text': raw, 'source': 'ocr', 'ref': REF}],
            'missing_information': [gap]}}
        guide = {'platform': 'TAOBAO_FAMILY', 'step': 'read_offers',
                 'offer_evidence': [{'ref': REF, 'scope': 'detail'}]}
        readings = {'offers:' + REF: reading}
        summary = offer_summary(readings, guide)
        self.assertEqual(reading['facts']['missing_information'][0]['source_text'], raw)
        self.assertNotIn('25999', summary['missing_information'][0]['source_text'])
        self.assertIn('淘金币', summary['missing_information'][0]['source_text'])
        context = {'guided': guide, 'runtime': {'side': 'SOURCE'},
                   'guided_readings': {'source': readings}}
        project(context, {}, {'context': context})
        public = guide['purchase']['missing_information']
        self.assertTrue(public)
        self.assertFalse(any('25999' in row.get('source_text', '') for row in public), public)
        self.assertEqual(reading['facts']['issues'][0]['text'], raw)


if __name__ == '__main__':
    unittest.main()
