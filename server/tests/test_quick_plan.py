import base64
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

from PIL import Image

SERVER = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SERVER), str(SERVER.parent / 'app/src/main/python')]
from dealpilot_server.quick_vision import read_frame
from dealpilot_server.quick_plan import validate
from quick_shopping import dispatch


class QuickPlanTests(unittest.TestCase):
    def setUp(self):
        picture = BytesIO()
        Image.new('RGB', (200, 300)).save(picture, 'JPEG')
        self.image = base64.b64encode(picture.getvalue()).decode()
        self.ark = Mock()

    def read(self, kind, answer, **extra):
        self.ark.answer.return_value = {'ok': True, 'content': json.dumps(answer)}
        with tempfile.TemporaryDirectory() as folder:
            data = read_frame(self.ark, folder, {'kind': kind, 'site': 'jd', 'jpeg': self.image, **extra})
            self.assertEqual(list(Path(folder).iterdir()), [])
        self.assertTrue(data['requestId'].startswith('quick-'))
        return data

    def test_product_identity_from_sku_includes_search_and_target(self):
        item = self.read('identify', {'action': 'identified', 'page': 'sku', 'target': '运动鞋 X501 紫 42 一双',
                                      'query': '运动鞋  X501', 'choice': 5}, controls=[[0, '42', 100, 88]])
        self.assertEqual((item['query'], item['choice']), ('运动鞋 X501', -1))
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(request['role'], 'quick_identify')
        self.assertTrue(request['direct_image_result'])
        self.assertEqual(request['input']['controls'][0][1], '42')
        self.assertEqual(len(request['images']), 1)
        self.assertEqual(self.read('identify', {'action': 'manual', 'reason': '未选尺码'})['reason'], '未选尺码')
        self.assertEqual(self.read('identify', {'action': 'identified', 'page': 'sku'})['error'], 'incomplete')

    def test_referenced_sku_is_second_and_choice_limited_to_live_controls(self):
        action = {'action': 'variant', 'page': 'sku', 'choice': 0, 'matched': True, 'x': 42, 'url': 'other'}
        result = self.read('shop', action, controls=[[0, '42', 20, 80]], target='鞋 42', reference=self.image)
        self.assertEqual(result['choice'], 0)
        self.assertFalse({'x', 'url'} & result.keys())
        request = self.ark.answer.call_args.args[0]
        self.assertEqual([Path(x).name for x in request['images']], ['now.jpg', 'source.jpg'])
        self.assertEqual(validate('campaign', action, 1)['error'], 'action')
        self.assertEqual(validate('shop', action, 0)['error'], 'control')
        for value in (True, -1, 99, 0.1, '0', None):
            self.assertEqual(validate('shop', dict(action, choice=value), 1)['error'], 'control')
        with self.assertRaises(ValueError):
            self.read('shop', action, controls=[[7, '任意坐标', 2, 3]])

    def test_cart_isolated_and_minor_units_strict(self):
        quote = dict(action='quote', page='cart', matched=True, selected=True, isolated=True, amount='423.5',
                     promotion='满2件打折')
        data = validate('shop', quote, 0)
        self.assertEqual((data['minor'], data['promotion']), (42350, '满2件打折'))
        for patch in [dict(page='detail'), dict(matched=False), dict(selected=False), dict(isolated='true'),
                      dict(isolated=1), dict(amount=23), dict(amount='0.00'), dict(amount='¥88'),
                      dict(amount='23.456'), dict(amount='1e3')]:
            self.assertFalse(validate('shop', dict(quote, **patch), 0)['ok'])
        for action in ('add', 'mark', 'confirm_add'):
            self.assertFalse(validate('shop', dict(quote, choice=0, matched=False, action=action), 1)['ok'])

    def test_invalid_or_failed_model_is_not_incomplete_sku(self):
        with tempfile.TemporaryDirectory() as folder:
            for response, expected in [({'ok': False, 'error': 'TIMEOUT'}, 'timeout'),
                                       ({'ok': False}, 'model'), ({'ok': True, 'content': 'invalid'}, 'format')]:
                self.ark.answer.return_value = response
                data = read_frame(self.ark, folder, {'kind': 'identify', 'jpeg': self.image})
                self.assertEqual(data['error'], expected)
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_visit_only_uses_shopping_site_not_supplied_url(self):
        bridge, runtime = Mock(), Mock()
        bridge.request.return_value = '{"ok":true,"protocol":1}'
        runtime.status.return_value = {}
        for site in ('mt', 'file', 'invalid'):
            self.assertEqual(dispatch(bridge, runtime, {'action': 'visit', 'site': site})[0], 400)
        self.assertEqual(dispatch(bridge, runtime, {'action': 'visit', 'site': 'tb', 'url': 'custom://bad'})[0], 200)
        self.assertNotIn('custom://bad', bridge.request.call_args.args[1])
        runtime.status.return_value = {'queued_task_ids': ['1']}
        self.assertEqual(dispatch(bridge, runtime, {'action': 'visit', 'site': 'tb'})[0], 409)
