"""The interpreter may merge repeated observations of one offer, never different offers (0.6.0)."""
import unittest

import test_guided_shopping  # noqa: F401
import offer_interpretation as interpretation


def source(key, text, section='applied'):
    return {'id': key, 'section': section, 'text': text, 'title': text[:10], 'evidence_refs': ['f-' + key],
            'originals': [text], 'summary_observations': []}


DATA = {'identity': {'status': 'unknown', 'reason': '待核'}, 'detail_product': None, 'cart_items': [],
        'sources': [source('a', '官方立减；-¥110'),
                    source('b', '官方立减110元；¥110；有效期至2026.12.25 23:59；无使用门槛'),
                    source('c', '店铺满减；-¥5'),
                    source('d', '会员券满69元减5元小计￥599.00，减¥5.00')]}


def row(ids, title):
    return {'source_ids': ids, 'title': title, 'description': '', 'condition': ''}


class OfferMergeTests(unittest.TestCase):
    def test_repeated_observations_become_one_row_and_are_not_restored(self):
        answer = {'identity': DATA['identity'], 'rows': [row(['a', 'b'], '官方立减110元'), row(['c', 'd'], '店铺满减5元')]}
        result = interpretation.validate(answer, DATA)
        self.assertEqual([r['source_ids'] for r in result['rows']], [['a', 'b'], ['c', 'd']])
        self.assertEqual(result['fallback_source_ids'], [])
        self.assertEqual(result['editorial_status'], 'complete')
        self.assertEqual(result['rows'][0]['evidence_refs'], ['f-a', 'f-b'])

    def test_different_amounts_are_never_merged(self):
        answer = {'identity': DATA['identity'], 'rows': [row(['a', 'c'], '官方立减')]}
        result = interpretation.validate(answer, DATA)
        self.assertEqual(result['rejected_rows'][0]['reason'], 'sources with different amounts cannot be merged')
        self.assertEqual(sorted(result['fallback_source_ids']), ['a', 'b', 'c', 'd'])

    def test_merged_row_numbers_stay_grounded(self):
        answer = {'identity': DATA['identity'], 'rows': [row(['a', 'b'], '官方立减120元')]}
        result = interpretation.validate(answer, DATA)
        self.assertEqual(result['rejected_rows'][0]['reason'], 'ungrounded or oversized output')


if __name__ == '__main__':
    unittest.main()
