"""Replay the real 0.89 role outputs without a model or phone operation."""
import copy
import json
from pathlib import Path
import unittest

import test_offer_interpretation as original
import offer_interpretation as output
import guided_readings


def fixture():
    return json.loads((Path(__file__).parent / 'fixtures/offer-editor-replay-089.json').read_text())


class EditorialReplayTests(unittest.TestCase):
    def test_real_taobao_combined_coupon_only_drops_the_combined_row(self):
        saved = fixture()['taobao']
        result = output.validate(saved['output'], saved['input'])
        self.assertEqual(result['presentation_version'], 2)
        self.assertEqual(result['baseline'], saved['input']['baseline'])
        self.assertEqual(result['identity'], saved['output']['identity'])
        self.assertEqual(len(result['rows']), len(saved['input']['sources']))
        self.assertEqual(len(result['rejected_rows']), 1)
        reward = next(row for row in result['rows'] if row['section'] == 'rewards')
        self.assertEqual(reward['editorial_status'], 'accepted')
        self.assertIn('515', reward['description'])
        self.assertNotIn('4651', json.dumps(result['rows'], ensure_ascii=False))

    def test_real_jd_day_missing_from_editor_sources_only_reverts_that_coupon(self):
        saved = fixture()['jd']
        result = output.validate(saved['output'], saved['input'])
        self.assertEqual(result['identity'], saved['output']['identity'])
        self.assertEqual(result['identity']['status'], 'mismatch')
        self.assertEqual(len(result['rejected_rows']), 1)
        self.assertNotIn('8天', json.dumps(result['rows'], ensure_ascii=False))
        self.assertEqual(len(result['rows']), len(saved['input']['sources']))
        beans = next(r for r in result['rows'] if r['title'] == '返京豆')
        self.assertEqual(beans['editorial_status'], 'accepted')
        self.assertIn('203', beans['description'])
        self.assertEqual(result['baseline'], saved['input']['baseline'])

    def test_bad_shape_unknown_source_duplicate_and_identity_are_isolated(self):
        saved = fixture()['jd']; answer = copy.deepcopy(saved['output'])
        answer['rows'] += [None, {'source_ids': ['not-observed']}, copy.deepcopy(answer['rows'][0])]
        answer['identity']['reason'] = '另一款999999元的商品保证到账'
        result = output.validate(answer, saved['input'])
        self.assertEqual(result['identity'], saved['input']['identity'])
        self.assertEqual(len(result['rows']), len(saved['input']['sources']))
        self.assertEqual(len({tuple(r['source_ids']) for r in result['rows']}), len(result['rows']))
        self.assertTrue(any(r['editorial_status'] == 'accepted' for r in result['rows']))

    def test_fallback_is_brief_and_preserves_full_evidence_only_in_sources(self):
        data = fixture()['jd']['input']; before = copy.deepcopy(data)
        result = output.fallback(data, 'fallback')
        self.assertEqual(data, before)
        self.assertEqual(result['sources'], data['sources'])
        self.assertEqual(result['presentation_version'], 2)
        self.assertEqual(result['membership'], '')
        beans = next(r for r in result['rows'] if '203' in r['title'])
        self.assertIn('最高', beans['title'])
        self.assertIn('不抵扣', beans['description'])
        self.assertLess(len(beans['description']), 40)
        for row in result['rows']:
            self.assertLessEqual(len(row['condition']), 160)
            self.assertNotIn('原文', row['description'])
        source = data['sources'][0]
        self.assertNotEqual(beans['description'], source['text'])

    def test_repeated_editor_wording_is_said_once(self):
        data = fixture()['jd']['input']; answer = copy.deepcopy(fixture()['jd']['output'])
        row = answer['rows'][0]
        row.update(title='旧换新补贴', description='旧换新补贴；30天内回收旧品', condition='30天内回收旧品')
        result = output.validate(answer, data)
        accepted = next(r for r in result['rows'] if r['source_ids'] == row['source_ids'])
        self.assertEqual(accepted['description'], '30天内回收旧品')
        self.assertEqual(accepted['condition'], '')

    def test_proven_price_summary_is_not_an_additional_coupon(self):
        offer = {'source_text': '领取国补购买立减¥532', 'label': '领取国补购买立减',
                 'verification': 'image_verified', 'relation': 'price_component_summary',
                 'is_additional_discount': False, 'evidence_ref': 'detail-frame'}
        report = {'platform': 'JD', 'purchase': {'offer_ledger': [offer]}}
        data = output.build(report)
        self.assertEqual(data['sources'], [])
        self.assertEqual(len(data['price_components']), 1)
        self.assertEqual(data['price_components'][0]['originals'], [offer['source_text']])
        # Matching a displayed total is not itself proof of a summary relation.
        del offer['relation']
        self.assertEqual(len(output.build(report)['sources']), 1)

    def test_proven_formula_components_are_not_extra_savings(self):
        offers = [{'source_text': f'{label}{amount}', 'label': label, 'amount_minor': amount * 100,
                   'verification': 'image_verified', 'relation': 'price_component',
                   'is_additional_discount': False, 'evidence_ref': 'same-detail'}
                  for label, amount in [('限时补贴', 32), ('支付优惠', 500)]]
        data = output.build({'platform': 'JD', 'purchase': {'offer_ledger': offers}})
        self.assertEqual(data['sources'], [])
        self.assertEqual(len(data['price_components']), 2)
        self.assertTrue(all(p['relation'] == 'price_component' for p in data['price_components']))
        self.assertIsNone(data['additional_savings_minor'])

    def test_later_exact_same_offer_can_carry_its_formula_proof_across_frames(self):
        first = {'text': '限时立减32', 'source_text': '限时立减32', 'amount_minor': 3200,
                 'verification': 'image_verified', 'product': '商品 A', 'scope': 'ITEM',
                 'applied_in': 'detail_display', 'evidence_ref': 'first'}
        proven = {**first, 'evidence_ref': 'second', 'relation': 'price_component',
                  'is_additional_discount': False, 'price_breakdown_evidence': {
                      'evidence_ref': 'second', 'equation': '=¥4599 - 支付优惠¥500 - 限时补贴¥32',
                      'bounds': [10, 100, 500, 140], 'display_price_minor': 406700,
                      'reduction_total_minor': 53200, 'component_amounts_minor': [50000, 3200]}}
        merged = output.group_observations([first, proven])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['relation'], 'price_component')
        self.assertEqual(merged[0]['evidence_refs'], ['first', 'second'])
        payload = output.build({'purchase': {'offer_ledger': [first, proven]}})
        self.assertEqual(payload['sources'], [])
        self.assertEqual(len(payload['price_components']), 1)
        for change in ({'product': '商品 B'}, {'product': None}, {'scope': 'SHOP'}, {'scope': 'UNKNOWN'},
                       {'applied_in': 'cart'}, {'source_text': '限时立减32元'},
                       {'price_breakdown_evidence': {}}, {'verification': 'image_observed'},
                       {'price_breakdown_evidence': {**proven['price_breakdown_evidence'], 'evidence_ref': 'unrelated'}}):
            with self.subTest(change=change):
                target = copy.deepcopy(first)
                output.merge_observation(target, {**proven, **change})
                self.assertNotIn('relation', target)
        target = copy.deepcopy(first)
        output.merge_observation(target, {**proven, 'source_text': '限时立减32元', 'application': 'applied'})
        self.assertNotIn('relation', target)  # status refinement cannot bypass relation proof


class SnapshotTests(unittest.TestCase):
    def test_finishing_jd_keeps_tab_evidence_identical_to_live_guide(self):
        import test_comparison_completion as completion
        harness = completion.ComparisonCompletionTests(); harness.setUp()
        try:
            context = harness.make_task()
            context['guided'].update(fixture()['jd_capture'])
            done = harness.finish(context)
            report = done['context']['platform_reports']['target']
            guide = done['context']['guided']
            self.assertEqual(report['offer_tab_coverage'], guide['offer_tab_coverage'])
            self.assertEqual(report['offer_tab_transitions'], guide['offer_tab_transitions'])
            self.assertEqual(report['purchase']['offer_capture'], guide['purchase']['offer_capture'])
            self.assertEqual(report['purchase']['offer_capture']['status'], 'partial')
            self.assertEqual(harness.bridge.operations, [])
        finally:
            harness.tearDown()

    def test_matching_old_report_repairs_coverage_without_copying_to_new_cart(self):
        captured = fixture()['jd_capture']
        for ref, repair in [('same', True), ('different', False)]:
            guide = {**copy.deepcopy(captured), 'cart_frame_ref': 'same'}
            report = {'platform': 'JD', 'cart_frame_ref': ref, 'offer_evidence': copy.deepcopy(guide['offer_evidence'])}
            context = {'runtime': {'side': 'TARGET'}, 'guided': guide,
                       'platform_reports': {'target': report}, 'guided_readings': {'target': {}}}
            guided_readings.project(context, {}, {'context': context})
            self.assertEqual('offer_tab_coverage' in report, repair)
            self.assertEqual(report['purchase']['offer_capture']['status'], 'partial' if repair else 'unverified')


if __name__ == '__main__':
    unittest.main()
