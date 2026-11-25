import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'), str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_pages as pages
import guided_cart_promotions as promotions
from guided_offer_proof import read_offers, detail_subsidies
from guided_readings import offer_summary


def node(i, text, y, parent='row', x=40, clickable=False):
    return {'id': i, 'text': text, 'parent_id': parent, 'bounds': [x, y, x+300, y+40],
            'center': [x+150, y+20], 'clickable': clickable}


def word(text, x, y, w=None):
    return {'text': text, 'bounds': [x, y, x + (w or 28*len(text)), y + 36]}


class StandaloneSubsidyTests(unittest.TestCase):
    detail = {'height': 2340, 'width': 1080, 'targets': [
        node('title', '【国补立减】Xiaomi 18 Pro小米18 Pro手机新品上市', 900, parent='head'),
        node('price', '国补后¥4249', 980, parent='head'),
        node('cap', '国家补贴', 1200, parent='aid'),
        node('rate', '15%', 1200, parent='aid', x=400),
        node('limit', '最高补500元', 1200, parent='aid', x=520),
        node('claim', '立即领取', 1200, parent='aid', x=900, clickable=True),
        node('coupon', '店铺券满300减20', 1300, parent='coupon')]}

    def test_separate_subsidy_row_on_product_page_is_read_with_its_claim_and_cap(self):
        rows = pages.standalone_subsidies(self.detail)
        self.assertEqual([r['text'] for r in rows], ['国家补贴，15%，最高补500元，立即领取'])
        self.assertEqual(rows[0]['state'], '可领取')

    def test_titles_and_subsidised_prices_are_not_subsidy_rows(self):
        self.assertFalse(pages.subsidy_claim('【国补立减】Xiaomi 18 Pro小米18 Pro手机新品上市'))
        self.assertFalse(pages.subsidy_claim('国补后¥4249'))
        self.assertTrue(pages.subsidy_claim('国家补贴 立即领取'))
        self.assertTrue(pages.subsidy_claim('政府补贴减50元'))

    def test_pixel_supported_subsidy_becomes_conditional_offer(self):
        words = [word('国家补贴', 40, 1200), word('15%', 400, 1200), word('最高补500元', 520, 1200),
                 word('立即领取', 900, 1200)]
        facts = detail_subsidies(pages.standalone_subsidies(self.detail), words, 'detail-frame')
        self.assertEqual(len(facts['offers']), 1)
        offer = facts['offers'][0]
        self.assertEqual((offer['kind'], offer['verification'], offer['application'], offer['percent_off']),
                         ('SUBSIDY', 'image_verified', 'conditional', 15))
        self.assertEqual(offer['source_surface'], 'product_detail')
        self.assertEqual(facts['issues'], [])

    def test_occluded_native_subsidy_is_not_a_fact_and_ocr_only_row_stays_visible_as_gap(self):
        hidden = detail_subsidies(pages.standalone_subsidies(self.detail), [word('店铺券满300减20', 40, 1300)], 'f')
        self.assertEqual(hidden['offers'], [])
        self.assertTrue(hidden['issues'])
        ocr_only = detail_subsidies([], [word('国家补贴', 40, 1200), word('去领取', 300, 1200)], 'f')
        self.assertEqual(ocr_only['offers'], [])
        self.assertEqual([i['text'] for i in ocr_only['issues']], ['国家补贴去领取'])

    def test_claim_only_subsidy_inside_offer_drawer_is_no_longer_dropped(self):
        facts, _ = read_offers({'offers': [{'text': '国家补贴，立即领取'}]},
                               [word('国家补贴', 40, 600), word('立即领取', 200, 600)], [], 'panel')
        self.assertEqual([o['text'] for o in facts['offers']], ['国家补贴，立即领取'])
        self.assertEqual(facts['offers'][0]['application'], 'conditional')

    def test_detail_subsidy_reaches_the_offer_summary_without_an_opened_drawer(self):
        offer = {'text': '国家补贴，15%，立即领取', 'kind': 'SUBSIDY', 'state': 'CLAIMABLE',
                 'verification': 'image_verified', 'application': 'conditional'}
        readings = {'detail': {'ref': 'detail-frame', 'state': 'read', 'observed_at': 't',
                               'facts': {'title': 'x', 'subsidy_offers': [offer],
                                         'subsidy_issues': [{'text': '以旧换新补贴 去领取', 'reason': 'needs_independent_confirmation',
                                                             'ref': 'detail-frame'}]}}}
        summary = offer_summary(readings, {})
        self.assertEqual(summary['offers'][0]['text'], offer['text'])
        self.assertEqual(summary['offers'][0]['evidence_refs'], ['detail-frame'])
        self.assertIn('国补待核：以旧换新补贴 去领取', summary['note'])
        self.assertEqual(summary['missing_information'][-1]['field'], 'subsidy_offer')
        self.assertFalse(summary['missing_information'][-1]['blocks_cart_quote'])

    def test_detail_subsidy_is_not_duplicated_when_the_drawer_shows_it_too(self):
        offer = {'text': '国家补贴，立即领取', 'state': 'CLAIMABLE', 'verification': 'image_verified'}
        readings = {'detail': {'ref': 'd', 'facts': {'subsidy_offers': [offer]}},
                    'offers': {'ref': 'p', 'state': 'read', 'facts': {'offers': [offer]}}}
        self.assertEqual(len(offer_summary(readings, {'offer_evidence': [{'ref': 'p'}]})['offers']), 1)


class LiveRun0553SubsidyTests(unittest.TestCase):
    """Taobao 小米18 Pro detail page captured by 0.5.53 on 2026-11-25."""
    detail = {'height': 2340, 'width': 1080, 'targets': [
        node('price', '国补后约￥5499优惠前￥5999起', 1220, parent='head'),
        node('enjoyed', '已享受:', 1270, parent='enjoy', x=40),
        node('saved', '领国家补贴省500', 1270, parent='enjoy', x=180),
        node('aid', '领取国家补贴15%', 1480, parent='aid'),
        node('claim', '立即领取', 1480, parent='aid', x=800, clickable=True)]}
    words = [word('国补后约¥5499|优惠前¥5999起', 40, 1220), word('已享受:领国家补贴省500>', 40, 1270),
             word('领取国家补贴15%', 40, 1480), word('立即领取', 800, 1480)]

    def test_enjoyed_subsidy_saving_row_is_recorded(self):
        texts = [r['text'] for r in pages.standalone_subsidies(self.detail)]
        self.assertIn('领国家补贴省500', texts)
        facts = detail_subsidies(pages.standalone_subsidies(self.detail), self.words, 'f')
        saved = next(o for o in facts['offers'] if o['text'] == '领国家补贴省500')
        self.assertEqual((saved['amount_minor'], saved['application']), (50000, 'conditional'))

    def test_claim_button_on_the_same_row_is_not_a_second_pending_subsidy(self):
        facts = detail_subsidies(pages.standalone_subsidies(self.detail), self.words, 'f')
        self.assertTrue(any(o['text'].startswith('领取国家补贴15%') for o in facts['offers']))
        self.assertEqual(facts['issues'], [])
        # The 0.5.53 tree exposed the caption without its button as a separate row.
        alone = detail_subsidies([{'text': '领取国家补贴15%', 'state': '可领取'}], self.words, 'f')
        self.assertEqual([o['text'] for o in alone['offers']], ['领取国家补贴15%'])
        # Only the other, tree-less subsidy row stays pending; the 15% row is not repeated.
        self.assertEqual([i['text'] for i in alone['issues']], ['已享受:领国家补贴省500>'])


class CartThresholdTests(unittest.TestCase):
    frame = {'height': 2340, 'width': 1080, 'targets': [{'text': '店铺满减 每满300减30 已减30'}]}
    words = [word('小米旗舰店', 40, 400), word('店铺满减', 40, 460), word('每满300减30', 200, 460), word('已减30', 420, 460),
             word('跨店满减', 40, 900), word('满500减50', 200, 900), word('还差30元可减50', 380, 900),
             word('满99包邮', 40, 1000), word('凑单', 900, 900, 60),
             word('合计:', 300, 2050), word('¥470', 400, 2050), word('共减¥30', 560, 2050), word('结算(2)', 860, 2050)]

    def test_cart_threshold_rules_status_and_footer_discount_are_structured(self):
        found = promotions.read(self.frame, self.words, 'cart-frame')
        met, unmet = found['promotions']
        self.assertEqual(met['kind'], 'STORE_THRESHOLD')
        self.assertEqual(met['rule'], {'every': True, 'reduction_minor': 3000, 'threshold_minor': 30000, 'threshold_items': None})
        self.assertEqual((met['status'], met['applied_minor'], met['verification']), ('applied', 3000, 'image_and_tree'))
        self.assertEqual(unmet['kind'], 'CROSS_STORE_THRESHOLD')
        self.assertEqual(unmet['status'], 'gap')
        self.assertEqual(unmet['gap'], {'gap_minor': 3000, 'gap_items': None, 'saving_minor': 5000})
        self.assertEqual(unmet['verification'], 'image_only')
        self.assertEqual(found['discount_total_minor'], 3000)
        self.assertEqual(found['discount_summary'][0]['evidence_ref'], 'cart-frame')
        self.assertFalse(any('包邮' in p['text'] for p in found['promotions']))

    def test_item_count_thresholds_and_conflicting_footer_figures(self):
        found = promotions.read({'height': 2000, 'targets': []},
                                [word('满2件减10', 40, 500), word('已优惠¥20', 40, 1700), word('共减¥25', 600, 1800)], 'f')
        self.assertEqual(found['promotions'][0]['rule']['threshold_items'], 2)
        self.assertIsNone(found['promotions'][0]['rule']['threshold_minor'])
        self.assertIsNone(found['discount_total_minor'])
        self.assertEqual(len(found['discount_summary']), 2)

    def test_cart_note_explains_reductions_without_changing_the_total(self):
        facts = {'quote_scope': 'user_selected_cart', 'selected_count': 2, 'basket_total_minor': 47000,
                 'threshold_promotions': promotions.read(self.frame, self.words, 'cart-frame')}
        note = pages.cart_note(facts)
        self.assertIn('购物车合计 470 元', note)
        self.assertIn('店铺满减每满300减30已减30（已满足）', note)
        self.assertIn('（未满足）', note)
        self.assertIn('底部显示共优惠 30 元', note)
        self.assertNotIn('满减', pages.cart_headline(facts))


if __name__ == '__main__':
    unittest.main()
