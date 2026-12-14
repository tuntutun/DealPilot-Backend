import base64
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

SERVER = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SERVER), str(SERVER.parent / 'app/src/main/python')]
from quick_shopping import catalog, dispatch
from dealpilot_server.quick_vision import read_frame


class QuickShoppingTests(unittest.TestCase):
    def test_no_client_routes_even_with_a_valid_session(self):
        runtime = Mock()
        runtime.status.return_value = {}
        bridge = Mock()
        bridge.request.return_value = '{"ok":true,"protocol":1}'
        with patch.dict(os.environ, DEALPILOT_COUPON_CATALOG=''):
            status, _ = dispatch(bridge, runtime, {'action': 'claim', 'routes': {'jd-shop': {'url': 'https://elsewhere.invalid'}}})
        self.assertEqual(status, 200)
        method, payload = bridge.request.call_args.args
        self.assertEqual(method, 'quick_shopping')
        self.assertNotIn('elsewhere', payload)
        self.assertEqual(json.loads(payload)['routes']['jd-shop']['entry'], '领券中心')
        self.assertEqual(dispatch(bridge, runtime, {'action': 'compare', 'site': 'mt'})[0], 400)
        self.assertEqual(dispatch(bridge, runtime, {'action': 'select', 'ids': ['not-a-campaign']})[0], 400)
        self.assertEqual(dispatch(bridge, runtime, {'action': 'execute'})[0], 400)
        runtime.status.return_value = {'active_task_id': 't1'}
        self.assertEqual(dispatch(bridge, runtime, {'action': 'claim'})[0], 409)
        self.assertEqual(bridge.request.call_count, 1)
        bridge.request.return_value = '{"ok":true}'
        self.assertEqual(dispatch(bridge, runtime, {'action': 'status'})[0], 503)

    def test_catalog_is_reloaded_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'catalog.json'
            with patch.dict(os.environ, DEALPILOT_COUPON_CATALOG=str(path)):
                def write(url, action='一键领取'):
                    path.write_text(json.dumps({'jd-shop': {'page': '领券中心', 'action': action, 'url': url}}))
                write('https://m.jd.com/event')
                self.assertEqual(set(catalog()), {'jd-shop'})
                for url in ['https://jd.com@elsewhere.invalid/', 'https://jd.com.example.net/', 'http://jd.com/',
                            'intent://jd.com/', 'https://m.jd.com:123/a', 'https://jd.com\\@fake.com']:
                    write(url)
                    with self.assertRaises(ValueError):
                        catalog()
                write('https://m.jd.com', '开通会员')
                with self.assertRaises(ValueError):
                    catalog()
                path.write_text('{}')
                self.assertEqual(catalog(), {})

    def read(self, answer, **extra):
        picture = BytesIO()
        Image.new('RGB', (30, 50)).save(picture, 'JPEG')
        ark = Mock()
        ark.answer.return_value = {'ok': True, 'content': json.dumps(answer)}
        with tempfile.TemporaryDirectory() as folder:
            result = read_frame(ark, folder, {'jpeg': base64.b64encode(picture.getvalue()).decode(), **extra})
            self.assertEqual(list(Path(folder).iterdir()), [])
        return result

    def test_price_is_an_exact_cart_total_never_discount_arithmetic(self):
        read = lambda amount, match: self.read({'matched': match, 'amount': amount, 'promotion': '满300减30'},
                                                kind='cart', target='同一型号规格')
        self.assertEqual(read('339.01', True), {'ok': True, 'minor': 33901, 'promotion': '满300减30'})
        for amount in ('0', '0.00', '88.888', '-33', '¥199', '1e6', '1,000', True, None):
            self.assertFalse(read(amount, True)['ok'])
        self.assertFalse(read('199', False)['ok'])
        self.assertFalse(read('199', 'true')['ok'])

    def test_model_can_only_confirm_the_one_allowed_fallback(self):
        valid = {'kind': 'coupon', 'candidates': ['一键全领'], 'page': '领券中心'}
        self.assertTrue(self.read({'label': '一键全领'}, **valid)['ok'])
        self.assertFalse(self.read({'label': '支付'}, **valid)['ok'])
        with self.assertRaises(ValueError):
            self.read({}, kind='coupon', candidates=['一键全领', '一键领取'])
        self.assertFalse(self.read({'target': ''}, kind='product')['ok'])
        self.assertTrue(self.read({'target': '品牌和已核对规格'}, kind='product')['ok'])
        with self.assertRaises(ValueError):
            self.read({}, kind='cart', target='')
