"""A model box that encloses the one exact OCR label binds to that label (0.6.0 JD "全部优惠(2)")."""
import json
import unittest
from pathlib import Path

import test_guided_shopping  # noqa: F401
import guided_offer_semantic as semantic
from guided_offer_semantic import anchored, binds

POPUP = Path(__file__).parent / 'fixtures/jd-offer-popup-0601'

W, H = 1080, 2340
OCR = [434, 1215, 648, 1248]


class AnchorTests(unittest.TestCase):
    def test_real_jd_box_encloses_the_label(self):
        for model in ([424, 1209, 651, 1266], [421, 1198, 672, 1264]):   # 0.6.0 and 0.6.1 runs
            self.assertFalse(binds(model, OCR, W, H))
            self.assertTrue(anchored(model, OCR, W, H))

    def test_sideways_oversized_or_crowded_boxes_do_not_bind(self):
        self.assertFalse(anchored([424, 1215, 600, 1248], OCR, W, H))   # cuts the label
        self.assertFalse(anchored([300, 1100, 800, 1400], OCR, W, H))   # far larger than the label
        other = [{'text': '可再享优惠', 'bounds': [440, 1255, 600, 1262]}]
        self.assertFalse(anchored([421, 1198, 672, 1264], OCR, W, H, other))

    def test_real_popup_proposal_taps_the_ocr_label(self):
        # 0.6.1 JD: the model quoted a multi-line card as context and no single
        # OCR line matched it, so "全部优惠(2)" was never tapped.
        answer = json.loads((POPUP / 'answer.json').read_text())['answer']
        records = json.loads((POPUP / 'ocr.json').read_text())['records']
        ref = answer['data']['frame_ref']
        frame = {'observation_id': ref, 'width': W, 'height': H}
        data = semantic.normalize(answer, frame)
        observation = {'observation_id': ref, 'targets': [], 'width': W, 'height': H}
        action = semantic.local_action(data, observation, frame, records, 'a' * 32)
        self.assertEqual(action['target_text'], '全部优惠(2)')
        self.assertEqual(action['readonly_offer']['bounds'], OCR)
        self.assertEqual((action['x'], action['y']), (541, 1231))

    def test_context_must_be_spelled_by_local_lines(self):
        local = [{'text': '¥417.1到手价', 'bounds': [1, 1, 2, 2]}, {'text': '购买立减￥71.9', 'bounds': [1, 3, 2, 4]}]
        self.assertTrue(semantic.context_records('¥417.1到手价 购买立减¥71.9', local))
        self.assertFalse(semantic.context_records('¥417.1到手价 购买立减¥71.9 满500减50 店铺券 红包抵12', local[:1]))


if __name__ == '__main__':
    unittest.main()
