"""Synthetic replay of a manually opened drawer over an unchanged detail tree."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app/src/main/python'), str(ROOT/'kernel/DealPilot-Backend'),
               str(ROOT/'kernel/DealPilot-Algorithm')]
import guided_pages as pages
from guided_offer_scan import OfferScan


class ManualOfferHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        image = Image.new('RGB', (1000, 1600), '#555555')
        ImageDraw.Draw(image).rectangle((0, 300, 999, 1599), fill='white')
        path = Path(self.temp.name)/'synthetic-offers.png'
        image.save(path)
        labels = ['示例商品', '店铺', '客服', '加入购物车']
        nodes = [{'id':str(i), 'text':label, 'bounds':[50+i*210,1500,200+i*210,1550],
                  'center':[125+i*210,1525], 'clickable':True, 'class':'android.view.View'}
                 for i,label in enumerate(labels)]
        self.frame = {'package':'com.taobao.taobao', 'observation_id':'synthetic-frame',
                      'width':1000, 'height':1600, 'targets':nodes,
                      'native_state':{'packageName':'com.taobao.taobao', 'screenReady':True},
                      'screenshot_path':str(path), 'screenshot_url':'/synthetic/offers.png'}
        self.words = [
            {'text':'X', 'bounds':[920,330,950,360]},
            {'text':'商品价格', 'bounds':[430,410,560,440]},
            {'text':'当前券后价已计入您的红包等权益', 'bounds':[50,490,850,520]},
            {'text':'更多优惠', 'bounds':[50,600,200,630]},
            {'text':'天猫积分购买预计可得100积分', 'bounds':[50,700,550,730]},
            {'text':'以上优惠为系统预估值', 'bounds':[50,1360,500,1390]},
            {'text':'加入购物车', 'bounds':[650,1500,830,1550]},
        ]
        self.runtime = Mock()
        self.runtime._frame_words.return_value = self.words
        self.runtime._guide_read.side_effect = AssertionError('Unexpected device observation')
        self.runtime._guide_action.side_effect = lambda *args, **kw: False if args[4].get('native_intent') == 'SCROLL_OFFER_CONTENT' else (_ for _ in ()).throw(AssertionError('Unexpected device input'))
        self.context = {'guided':{'query':'示例商品', 'step':'picture_offers', 'command_id':'a'*32}}

    def test_saved_drawer_enters_offer_reading_without_another_tap_or_model(self):
        self.assertEqual(pages.page(self.frame), 'PRODUCT_DETAIL')
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        scan.run(self.frame, self.frame)
        result = self.context['guided']['offer_scan_result']
        self.assertEqual(result, {'opened':True, 'frames':1, 'needs_manual_recovery':False, 'entry_result':None})
        evidence = self.context['guided']['offer_evidence']
        self.assertEqual([entry['ref'] for entry in evidence], ['synthetic-frame'])
        reading = self.runtime._queue_reading.call_args
        self.assertEqual(reading.args[3], 'offers')
        self.assertEqual(reading.args[5]['surface']['source'], 'saved_image')
        self.assertEqual(self.runtime._guide_action.call_args.args[4]['native_intent'], 'SCROLL_OFFER_CONTENT')
        self.assertEqual(self.context['guided']['offer_coverage'], 'partial')
        self.runtime._guide_read.assert_not_called()
        self.runtime.engine.call.assert_not_called()

    def test_offer_words_without_a_bound_modal_are_not_saved_as_confirmed_viewer(self):
        self.runtime._frame_words.return_value = [r for r in self.words if r['text'] != 'X']
        scan = OfferScan(self.runtime, 'task', self.context, 1)
        scan.semantic_flow = Mock(side_effect=lambda observation, *a, **k: observation)
        scan.run(self.frame, self.frame)
        self.assertTrue(scan.needs_manual_recovery)
        self.assertEqual(self.context['guided']['offer_scan_result']['frames'], 0)
        scan.semantic_flow.assert_called_once()
        self.runtime._queue_reading.assert_not_called()
        self.runtime._guide_action.assert_not_called()


if __name__ == '__main__':
    unittest.main()
