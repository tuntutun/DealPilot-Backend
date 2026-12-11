"""JD's 2026-12 cart footer has no "合计" label: "¥406.09 [领券结算(1)]" (0.6.0 run).

The quote is read from OCR beside the checkout button, so the phone is handed
back without a 21.7 s model read; item rows are left for the background.
"""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_guided_shopping  # noqa: F401
import guided_pages as pages
import guided_user_cart as cart

SAMPLE = json.loads((Path(__file__).parent / 'fixtures/jd-cart-0600/ocr.json').read_text())


def frame():
    return {'observation_id': 'jd', 'width': SAMPLE['width'], 'height': SAMPLE['height'],
            'package': 'com.jingdong.app.mall', 'targets': [], 'screenshot_path': 'unused.png'}


class JdFooterTests(unittest.TestCase):
    def test_amount_beside_checkout_is_the_total(self):
        facts = cart.footer_facts(SAMPLE['records'], SAMPLE['height'])
        self.assertEqual(facts['cart_total_minor'], 40609)
        self.assertEqual(facts['selected_count'], 1)
        self.assertEqual(facts['total_evidence'][0]['basis'], 'amount_beside_checkout')

    def test_discount_caption_and_integer_amount_never_qualify(self):
        records = [r for r in SAMPLE['records'] if r['text'] != '¥406.09']
        self.assertIsNone(cart.footer_facts(records, SAMPLE['height'])['cart_total_minor'])
        integer = [{**r, 'text': '¥40609'} if r['text'] == '¥406.09' else r for r in SAMPLE['records']]
        self.assertIsNone(cart.footer_facts(integer, SAMPLE['height'])['cart_total_minor'])

    def test_main_path_quote_needs_no_model(self):
        runtime = Mock()
        runtime._frame_words.return_value = SAMPLE['records']
        runtime.text_reader.read_crop.return_value = []
        with patch.object(cart, 'reading_fingerprint', return_value='frame'), \
                patch.object(pages, 'cart_rows', return_value=[]):
            facts = cart.read(runtime, 'task', {'platform': 'JD', 'user_cart_ack': 'ack'}, frame(),
                              lambda: True, model=False)
        runtime.engine.call.assert_not_called()
        self.assertEqual(facts['basket_total_minor'], 40609)
        self.assertTrue(facts['item_details_pending'])
        self.assertEqual(pages.missing_cart(facts), [])


if __name__ == '__main__':
    unittest.main()


class JdSelectedRowTests(unittest.TestCase):
    """The ticked JD row was not found, so the run recorded no selection (B3)."""

    def test_red_tick_and_two_line_title_bind_the_selected_row(self):
        from guided_cart_isolation import visible_image_rows
        import guided_cart_footer as footer
        from guided_offer_regions import valid_records
        model = json.loads((Path(__file__).parent / 'fixtures/jd-cart-0600/model-cart.json').read_text())
        current = {**frame(), 'screenshot_path': str(Path(__file__).parent / 'fixtures/jd-cart-0600/gutter.png')}
        words = footer.split_amount_caption(valid_records(SAMPLE['records']), SAMPLE['height'])
        rows = visible_image_rows(model, words, current, lambda *a, **k: [], partial_details=True)
        selected = [r for r in rows if r['selected'] is True]
        self.assertEqual(len(selected), 1)
        self.assertIn('小佩', selected[0]['title'])
        self.assertEqual(selected[0]['spec'], '锂电款')
        self.assertTrue(all('小米' in r['title'] for r in rows if r['selected'] is False))


class FooterPriceSelectionTests(unittest.TestCase):
    def rows(self):
        return [{'title': '小佩', 'selected': None, 'row_bounds': [0, 552, 1080, 1028]},
                {'title': '小米', 'selected': False, 'row_bounds': [0, 1342, 1080, 1820]}]

    def test_one_row_priced_at_the_total_is_the_ticked_row(self):
        rows = self.rows()
        cart.footer_price_selection(rows, SAMPLE['records'], {'cart_total_minor': 40609, 'selected_count': 1})
        self.assertEqual([r['title'] for r in rows if r['selected']], ['小佩'])
        self.assertEqual(rows[0]['selection_basis'], 'footer_total_match')

    def test_no_binding_without_single_selection_or_matching_price(self):
        for facts in ({'cart_total_minor': 40609, 'selected_count': 2},
                      {'cart_total_minor': 12345, 'selected_count': 1},
                      {'cart_total_minor': None, 'selected_count': 1}):
            rows = self.rows()
            cart.footer_price_selection(rows, SAMPLE['records'], facts)
            self.assertEqual([r['title'] for r in rows], ['小米'])

    def test_price_never_overrides_an_unticked_pixel_state(self):
        rows = [{**self.rows()[0], 'selected': False}]
        cart.footer_price_selection(rows, SAMPLE['records'], {'cart_total_minor': 40609, 'selected_count': 1})
        self.assertFalse(rows[0]['selected'])
