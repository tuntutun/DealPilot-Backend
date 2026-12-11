"""0.6.0 offer scan: measured end of scrolling, and one text read for all screens."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

import test_guided_shopping  # noqa: F401
import guided_offer_surface as viewer
import offer_batch


def page(path, offset, ticker=0):
    """A tall list of numbered rows shown from `offset`, plus an animated corner."""
    image = Image.new('RGB', (540, 1170), 'white')
    draw = ImageDraw.Draw(image)
    for row in range(60):
        y = 200 + row * 70 - offset
        if 200 <= y <= 1050:
            draw.rectangle((40, y, 40 + (row * 37) % 400 + 60, y + 30), fill=(30 + row * 3 % 200, 60, 90))
    draw.text((480, 210), str(ticker), fill='black')  # countdown-like change
    image.save(path)
    return {'screenshot_path': str(path), 'width': 540, 'height': 1170}


class ContentShiftTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def frame(self, name, offset, ticker=0):
        return page(Path(self.dir.name) / name, offset, ticker)

    def test_moved_content_is_measured(self):
        shift = viewer.content_shift(self.frame('a.png', 0), self.frame('b.png', 280), [0, 200, 540, 1050], 560)
        self.assertAlmostEqual(shift['shift_px'], 280, delta=8)
        self.assertFalse(viewer.scroll_stalled(shift, 560))

    def test_bounce_with_changing_countdown_is_the_end(self):
        # The pixel hash differs every time (ticker), the content does not move.
        shift = viewer.content_shift(self.frame('a.png', 900, 1), self.frame('b.png', 904, 2), [0, 200, 540, 1050], 560)
        self.assertLessEqual(abs(shift['shift_px']), 8)
        self.assertTrue(viewer.scroll_stalled(shift, 560))

    def test_replaced_viewer_is_not_a_measurement(self):
        other = Path(self.dir.name) / 'other.png'
        Image.new('RGB', (540, 1170), (10, 10, 10)).save(other)
        frame = {'screenshot_path': str(other), 'width': 540, 'height': 1170}
        self.assertIsNone(viewer.content_shift(self.frame('a.png', 0), frame, [0, 200, 540, 1050], 560))
        self.assertFalse(viewer.scroll_stalled(None, 560))


class OfferBatchTests(unittest.TestCase):
    FRAMES = [('one', [{'text': '官方立减', 'bounds': [40, 400, 200, 440]}, {'text': '-¥110', 'bounds': [900, 400, 1000, 440]}]),
              ('two', [{'text': '官方立减', 'bounds': [40, 100, 200, 140]}, {'text': '-¥110', 'bounds': [900, 100, 1000, 140]},
                       {'text': '店铺满减 -¥5', 'bounds': [40, 300, 400, 340]}])]

    def test_numbered_lines_and_per_screen_rows(self):
        request, index = offer_batch.build_input('TAOBAO_FAMILY', '饮水机', self.FRAMES)
        self.assertEqual([line['id'] for line in request['frames'][1]['lines']], ['F2-L1', 'F2-L2', 'F2-L3'])
        answer = {'offers': [{'line_ids': ['F1-L1', 'F1-L2', 'F2-L1', 'F2-L2', 'F9-L1'], 'source_text': '官方立减 -¥110',
                              'amount_minor': 11000},
                             {'line_ids': ['F2-L3'], 'source_text': '改写过的文字', 'amount_minor': 500}]}
        rows = offer_batch.split(answer, index)
        self.assertEqual(len(rows['one']), 1)
        self.assertEqual(len(rows['two']), 2)
        first = rows['one'][0]
        self.assertEqual(first['evidence_ref'], 'one')
        self.assertEqual(first['source_fragments'], ['官方立减', '-¥110'])
        self.assertEqual(first['evidence_bounds'], [40, 400, 1000, 440])
        self.assertEqual(first['line_ids'], ['F1-L1', 'F1-L2'])
        # Wording the cited lines do not contain is replaced by the lines themselves.
        self.assertEqual(rows['two'][1]['source_text'], '店铺满减 -¥5')

    def test_schema_requires_cited_lines(self):
        schema = offer_batch._schema()
        item = schema['properties']['offers']['items']
        self.assertIn('line_ids', item['required'])
        self.assertNotIn('evidence_ref', item['properties'])


if __name__ == '__main__':
    unittest.main()
