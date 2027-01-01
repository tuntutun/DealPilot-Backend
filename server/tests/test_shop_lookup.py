"""A missing target merchant permits a bounded observation on that detail page."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dealpilot_server import compare_observe  # noqa: E402


class ShopLookupTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(id=1, inline=True, sheet=True, visible=['店铺'], attempt=2, detailPicker=True,
                         entry='plain', toolbar=True, sought=False, choices=['FIND_SHOP', 'OPEN_ADD_PICKER', 'SKIP'])

    def entry(self, data, shop='', **changes):
        flags = dict(allow_plain=True, image_match=True, add_only=True)
        return compare_observe.entry(data, ('运动鞋', shop), '京东', **dict(flags, **changes))

    def test_select_shop_lookup_only_for_the_matched_product(self):
        data, prompt, schema = self.entry(self.data)
        self.assertIn('FIND_SHOP', prompt)
        self.assertIn('FIND_SHOP', schema['properties']['action']['enum'])
        seek = dict(action='FIND_SHOP', verdict='MATCH')
        self.assertEqual(seek, compare_observe.validate('sku_entry', data, seek))
        with self.assertRaises(ValueError):
            compare_observe.validate('sku_entry', data, dict(seek, verdict='UNKNOWN'))

    def test_reject_unrelated_or_unavailable_tools(self):
        for changes in (dict(shop='运动旗舰店'), dict(allow_plain=False), dict(image_match=False), dict(add_only=False)):
            with self.assertRaises(ValueError):
                self.entry(self.data, **changes)
        for changes in (dict(attempt=3), dict(entry='sheet'), dict(inline=False), dict(shopRead=True),
                        dict(sought=True), dict(detailPicker=False)):
            with self.assertRaises(ValueError):
                self.entry(dict(self.data, **changes))

    def test_last_view_does_not_allow_a_second_lookup(self):
        last = dict(self.data, attempt=3, shopRead=True, visible=['运动旗舰店'], choices=['OPEN_ADD_PICKER', 'SKIP'])
        data, prompt, schema = self.entry(last)
        self.assertIn('补查店铺', prompt)
        self.assertNotIn('FIND_SHOP', schema['properties']['action']['enum'])
        with self.assertRaises(ValueError):
            compare_observe.validate('sku_entry', data, dict(action='FIND_SHOP', verdict='MATCH'))
        with self.assertRaises(ValueError):
            self.entry(last, shop='运动旗舰店')
