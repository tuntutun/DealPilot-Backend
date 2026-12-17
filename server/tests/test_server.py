"""Server split: gateway + worker + remote bridge, with a fake phone and a fake Ark.

The fake phone does what the Android app's RemotePhoneLink does: it long-polls
the gateway with its device token, puts request paths under its own data
directory, runs the request, and posts the reply (with the screenshot for
observe/guided_picture).
"""

import base64
import hashlib
import http.client
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
REPO = SERVER.parent
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(REPO / 'app/src/main/python'))

from PIL import Image  # noqa: E402

from dealpilot_server import ark as ark_module  # noqa: E402
from dealpilot_server.ark import ArkClient, ModelError  # noqa: E402
from dealpilot_server.config import Config  # noqa: E402
from dealpilot_server.gateway import Gateway, make_handler  # noqa: E402
from dealpilot_server.remote_bridge import PhoneChannel, RemoteBridge  # noqa: E402

TOKEN = 'dpd_test_device_token_0123456789'


# ---------------------------------------------------------------- fake Ark
class FakeArk(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    mode = 'ok'
    seen = []
    gate = None

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        FakeArk.seen.append({'auth': self.headers.get('Authorization'), 'body': body})
        if FakeArk.gate:
            entered, release = FakeArk.gate
            entered.set()
            release.wait(6)
        if FakeArk.mode == 'slow':
            time.sleep(2)
        if FakeArk.mode == '429':
            status, payload = 429, {'error': {'code': 'RateLimit', 'message': 'slow down'}}
        elif FakeArk.mode == '500':
            status, payload = 500, {'error': {'code': 'Internal', 'message': 'boom'}}
        else:
            text = '{"code":37}' if 'text' in body else '图片里是 37'
            status, payload = 200, {'status': 'completed', 'usage': {'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7},
                                    'output': [{'type': 'message', 'role': 'assistant',
                                                'content': [{'type': 'output_text', 'text': text}]}]}
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass  # the client cancelled


def serve(handler):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------- fake phone
class FakePhone:
    """Android side: native answers plus the RemotePhoneLink loop."""

    def __init__(self, root, port):
        self.root, self.port = Path(root), port
        self.root.mkdir(parents=True, exist_ok=True)
        self.calls = []
        self.state = {'protocol': 1, 'observerEpoch': 'fixture', 'windowId': 7, 'packageName': 'com.taobao.taobao',
                      'width': 400, 'height': 800, 'screenReady': True, 'nativeTaskOwnsDevice': False,
                      'stateVersion': 1, 'stable': True, 'targets': [], 'windows': []}
        self.running = True
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def native(self, method, data):
        self.calls.append((method, data))
        if method == 'phone_info':
            return {'ok': True, 'device_model': 'Fixture', 'accessibility': True,
                    'accessibility_setup': {'registered': True, 'enabled': True, 'connected': True}}
        if method in ('observe', 'guided_picture'):
            Image.new('RGB', (400, 800), 'white').save(data['path'])
            return {'ok': True, 'consistent': True, 'state': self.state}
        if method in ('state', 'guided_state'):
            return {'ok': True, 'state': self.state}
        if method in ('ocr', 'cart_offer_ocr'):
            with Image.open(data['path']) as image:
                return {'ok': True, 'records': [{'text': '合计 ¥1.00', 'bounds': [0, 0, 10, 10]}],
                        'width': image.width, 'height': image.height}
        if method == 'execute':
            return {'ok': True, 'sent': True, 'system_accepted': True, 'effect_verified': False}
        return {'ok': True}

    def post(self, path, payload, timeout=40):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        try:
            connection.request('POST', path, body=json.dumps(payload), headers={
                'Authorization': 'Bearer ' + TOKEN, 'Content-Type': 'application/json'})
            response = connection.getresponse()
            return response.status, json.loads(response.read() or b'{}')
        finally:
            connection.close()

    def loop(self):
        while self.running:
            try:
                status, answer = self.post('/v1/device/poll', {'wait': 1})
            except OSError:
                time.sleep(0.1)
                continue
            for item in answer.get('requests', []):
                data = dict(item['payload'])
                local = None
                if 'path' in data:
                    relative = Path(data['path'])
                    assert not relative.is_absolute() and '..' not in relative.parts
                    local = self.root / relative
                    local.parent.mkdir(parents=True, exist_ok=True)
                    data['path'] = str(local)
                    if item.get('image_b64'):
                        local.write_bytes(base64.b64decode(item['image_b64']))
                result = self.native(item['method'], data)
                reply = {'id': item['id'], 'result': json.dumps(result)}
                if item['method'] in ('observe', 'guided_picture') and result.get('ok') and local and local.is_file():
                    reply['png_b64'] = base64.b64encode(local.read_bytes()).decode()
                self.post('/v1/device/reply', reply)

    def call(self, fn, *args):
        status, answer = self.post('/v1/device/call', {'fn': fn, 'args': list(args)}, timeout=120)
        return status, answer


class ServerTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='dp-server-'))
        cls.ark_server = serve(FakeArk)
        config_dir = cls.tmp / 'etc'
        config_dir.mkdir()
        (config_dir / 'server.json').write_text(json.dumps({
            'data_dir': str(cls.tmp / 'devices'), 'log_dir': str(cls.tmp / 'log'),
            'ark_base': 'http://127.0.0.1:%d/api/v3' % cls.ark_server.server_port,
            'public_origin': 'https://relay.example:8443'}))
        (config_dir / 'ark.key').write_text('ark-test-key-123456\n')
        (config_dir / 'devices.json').write_text(json.dumps({'devices': {
            'phone-a': {'sha256': hashlib.sha256(TOKEN.encode()).hexdigest(), 'enabled': True},
            'phone-off': {'sha256': hashlib.sha256(b'disabled-token').hexdigest(), 'enabled': False}}}))
        os.environ['DEALPILOT_CONFIG_DIR'] = str(config_dir)
        cls.config = Config(config_dir)
        cls.gateway = Gateway(cls.config)
        cls.http = serve(make_handler(cls.gateway))
        cls.phone = FakePhone(cls.tmp / 'phone/mobile-data', cls.http.server_port)
        cls.phone.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.phone.running = False
        cls.gateway.shutdown()
        cls.http.shutdown()
        cls.ark_server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)


class GatewayTests(ServerTestBase):
    def request(self, method, path, headers=None, body=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.http.server_port, timeout=60)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def test_full_session(self):
        status, started = self.phone.call('start', {'version_name': '0.6.0-server', 'backend_commit': 'apk'})
        self.assertEqual(status, 200, started)
        self.assertTrue(started['ok'])
        deployment = started['deployment']
        self.assertEqual(deployment['app_version'], '0.6.0-server')
        self.assertEqual(deployment['model'], 'doubao-seed-2-1-lite-260915')
        # The kernel asked the phone for its accessibility state while starting.
        self.assertIn('phone_info', [m for m, _ in self.phone.calls])

        status, state = self.phone.call('status')
        self.assertEqual(status, 200)
        self.assertTrue(state['ready'])

        # The workbench is served through the gateway with the device token as cookie.
        cookie = {'Cookie': 'dp_mobile_session=' + TOKEN}
        status, body, _ = self.request('GET', '/', cookie)
        self.assertEqual(status, 200)
        self.assertIn(b'<html', body.lower())
        status, body, _ = self.request('GET', '/api/deployment', cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)['model'], 'doubao-seed-2-1-lite-260915')
        # Model status comes from the server: the key is configured there.
        status, body, _ = self.request('GET', '/api/status', cookie)
        self.assertEqual(status, 200, body)

        # A legacy client cannot opt into the new capability by sending a command name.
        status, refusal = self.phone.call('start_compare', {'protocol': 1})
        self.assertEqual((status, refusal['error']), (200, 'upgrade'))
        tag = dict(task='a'*32, revision=0, protocol=2)
        status, admission = self.phone.call('start_compare', dict(tag, source='tb', target='jd',
                                                               installed=True, enabled=True))
        self.assertEqual((status, admission['task']), (200, tag['task']))
        self.assertTrue(self.phone.call('compare_control', dict(tag, action='stop', revision=1))[1]['ok'])

        # Writes must come from the public origin.
        status, _, _ = self.request('POST', '/api/tasks', dict(cookie, Origin='https://evil.example',
                                    **{'Content-Type': 'application/json'}), b'{}')
        self.assertEqual(status, 403)

        # No token, wrong token, disabled token.
        self.assertEqual(self.request('GET', '/')[0], 401)
        self.assertEqual(self.request('GET', '/', {'Cookie': 'dp_mobile_session=nope'})[0], 401)
        self.assertEqual(self.request('POST', '/v1/device/call', {'Authorization': 'Bearer disabled-token'}, b'{}')[0], 401)
        self.assertEqual(self.request('GET', '/healthz')[0], 200)

    def test_vision_does_not_block_heartbeat_through_gateway_and_worker(self):
        self.assertTrue(self.phone.call('start', {})[1]['ok'])
        tag = dict(task='b'*32, instance='c'*32, revision=0, protocol=2)
        admission = dict(tag, source='tb', target='jd', mode='cartReplay',
                         installed=True, enabled=True, add='off', check=False)
        self.assertTrue(self.phone.call('start_compare', admission)[1]['ok'])
        image = io.BytesIO()
        Image.new('RGB', (80, 100)).save(image, format='JPEG')
        crops = [base64.b64encode(image.getvalue()).decode()] * 2
        row = dict(mode='cartSku', title='X201', shop='商场', rowSpec='黑色', qty=1)
        vision = dict(tag, stage='selection', context=row, crops=crops)
        entered, release = threading.Event(), threading.Event()
        FakeArk.mode, FakeArk.gate = 'ok', (entered, release)
        with ThreadPoolExecutor(1) as pool:
            request = pool.submit(self.phone.call, 'compare_vision', vision)
            try:
                self.assertTrue(entered.wait(4))
                heartbeat = dict(tag, action='heartbeat', checkpoint=dict(step='CART_SOURCE', seq=1))
                status, reply = self.phone.post('/v1/device/call', dict(fn='compare_control', args=[heartbeat]), timeout=3)
                self.assertEqual((200, True, 1), (status, reply['authorizationValid'], reply['calls']))
                self.assertFalse(request.done())
                self.assertEqual('CART_SOURCE', self.phone.call('compare_status', tag)[1]['step'])
            finally:
                FakeArk.gate = None
                release.set()
            self.assertEqual(200, request.result()[0])
        self.assertTrue(self.phone.call('compare_control', dict(tag, action='stop', revision=1))[1]['ok'])

    def test_self_check_runs_on_server(self):
        self.phone.call('start', {})
        status, report = self.phone.call('self_check')
        self.assertEqual(status, 200)
        self.assertTrue(report['ok'])
        self.assertFalse(report['desktop_required'])

    def test_model_check_uses_server_key(self):
        FakeArk.mode, FakeArk.seen[:] = 'ok', []
        status, report = self.phone.call('check_model')
        self.assertEqual(status, 200)
        self.assertTrue(report['ok'], report)
        self.assertTrue(all(s['auth'] == 'Bearer ark-test-key-123456' for s in FakeArk.seen))
        first = FakeArk.seen[0]['body']
        self.assertEqual(first['input'][0]['content'][1]['type'], 'input_image')
        self.assertNotIn('text', first)                 # collect: no schema
        self.assertIn('text', FakeArk.seen[1]['body'])  # structure: strict schema


class BridgeTests(unittest.TestCase):
    """RemoteBridge against a scripted phone, without HTTP."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='dp-bridge-'))
        self.server_root = self.tmp / 'server'
        self.phone_root = self.tmp / 'phone'
        self.server_root.mkdir()
        self.channel = PhoneChannel()
        self.channel.last_poll = time.monotonic()
        self.ark = ArkClient(lambda: 'k-123456789', 'm', 'http://127.0.0.1:1/api/v3')
        self.bridge = RemoteBridge(self.channel, self.ark, self.server_root)
        self.seen = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def answer(self, handler, count=1):
        def run():
            done = 0
            while done < count:
                for item in self.channel.poll(2):
                    self.seen.append(item)
                    self.channel.reply(item['id'], handler(item))
                    done += 1
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_screenshot_comes_back_to_the_server_path(self):
        png = self.tmp / 'x.png'
        Image.new('RGB', (4, 4), 'red').save(png)
        encoded = base64.b64encode(png.read_bytes()).decode()
        self.answer(lambda item: {'result': json.dumps({'ok': True, 'state': {}}), 'png_b64': encoded})
        target = self.server_root / 'tasks/t1/screen-abc.png'
        result = json.loads(self.bridge.request('observe', json.dumps({'path': str(target)})))
        self.assertTrue(result['ok'])
        self.assertEqual(self.seen[0]['payload']['path'], 'tasks/t1/screen-abc.png')
        self.assertEqual(target.read_bytes(), png.read_bytes())
        # The phone already has this screenshot: OCR does not send it back.
        self.answer(lambda item: {'result': json.dumps({'ok': True, 'records': []})})
        self.bridge.request('ocr', json.dumps({'path': str(target)}))
        self.assertNotIn('image_b64', self.seen[1])

    def test_each_phone_round_trip_is_timed(self):
        records = []
        self.bridge.logger = records.append
        png = base64.b64encode(b'x' * 30).decode()
        def slow(item):
            time.sleep(.05)
            return {'result': json.dumps({'ok': True, 'capture_diagnostics': {'stages_ms': {'screenshot': 12}}}),
                    'png_b64': png}
        self.answer(slow)
        target = self.server_root / 'tasks/t1/screen-timed.png'
        self.bridge.request('guided_picture', json.dumps({'path': str(target), 'task_id': 't1'}))
        record = records[0]
        self.assertEqual((record['method'], record['outcome'], record['task_id']), ('guided_picture', 'ok', 't1'))
        self.assertGreaterEqual(record['phone_ms'], 40)
        self.assertGreaterEqual(record['total_ms'], record['phone_ms'])
        self.assertEqual(record['upload_bytes'], len(png))
        self.assertEqual(record['stages_ms'], {'screenshot': 12})

    def test_every_path_reaches_the_phone_relative(self):
        # guided_state names the screenshot path but takes no picture (incident 2026-12-11:
        # the absolute server path reached the phone and was refused).
        self.answer(lambda item: {'result': json.dumps({'ok': True, 'state': {}})})
        target = self.server_root / 'tasks/t1/screen-def.png'
        result = json.loads(self.bridge.request('guided_state', json.dumps({'platform': 'TAOBAO', 'path': str(target)})))
        self.assertTrue(result['ok'])
        self.assertEqual(self.seen[0]['payload']['path'], 'tasks/t1/screen-def.png')
        self.assertNotIn('image_b64', self.seen[0])
        self.assertFalse(target.exists())

    def test_server_made_crop_is_sent_for_ocr(self):
        crop = self.server_root / 'tasks/t1/crop-1.png'
        crop.parent.mkdir(parents=True)
        Image.new('RGB', (4, 4), 'blue').save(crop)
        self.answer(lambda item: {'result': json.dumps({'ok': True, 'records': []})})
        self.bridge.request('ocr', json.dumps({'path': str(crop)}))
        self.assertEqual(base64.b64decode(self.seen[0]['image_b64']), crop.read_bytes())

    def test_paths_outside_the_device_directory_are_refused(self):
        with self.assertRaises(ValueError):
            self.bridge.request('observe', json.dumps({'path': str(self.tmp / 'elsewhere.png')}))

    def test_offline_phone_fails_fast_and_marks_nothing_sent(self):
        self.channel.last_poll = time.monotonic() - 3600
        started = time.monotonic()
        result = json.loads(self.bridge.request('execute', json.dumps({'action': 'tap'})))
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual((result['ok'], result['sent'], result['error']), (False, False, 'MOBILE_DISCONNECTED'))

    def test_unanswered_action_is_uncertain_not_rejected(self):
        from dealpilot_server import remote_bridge
        old = dict(remote_bridge.TIMEOUT_S)
        remote_bridge.TIMEOUT_S['execute'] = 0.5
        try:
            def take():
                self.seen.extend(self.channel.poll(2))  # delivered, never answered
            threading.Thread(target=take, daemon=True).start()
            result = json.loads(self.bridge.request('execute', json.dumps({'action': 'tap'})))
        finally:
            remote_bridge.TIMEOUT_S.update(old)
        self.assertEqual(result['error'], 'MOBILE_TIMEOUT')
        self.assertNotIn('sent', result)

    def test_model_and_cancel_never_reach_the_phone(self):
        self.bridge.request('cancel', json.dumps({'task_id': 't'}))
        answer = json.loads(self.bridge.request('model', json.dumps({
            'task_id': 't', 'request_id': 'r', 'instructions': 'x', 'input': {}, 'schema': {}})))
        self.assertFalse(answer['ok'])  # nothing listens on port 1
        self.assertEqual(self.seen, [])

    def test_info_merges_phone_state_with_server_model(self):
        self.answer(lambda item: {'result': json.dumps({'ok': True, 'accessibility': True, 'device_model': 'P'})})
        info = json.loads(self.bridge.request('info', '{}'))
        self.assertEqual((info['accessibility'], info['model'], info['configured']), (True, 'm', True))
        self.assertTrue(info['research']['configured'])
        json.loads(self.bridge.request('info', '{}'))  # cached: no second phone call
        self.assertEqual(len(self.seen), 1)


class ArkPortTests(unittest.TestCase):
    """The Python port must build the same bodies as DoubaoRequests.kt."""

    def request(self, **extra):
        base = {'instructions': '核对当前商品与本次选择的关系', 'input': {'goal': '查看详情'},
                'schema': {'type': 'object', 'properties': {'footer_bounds': {'type': 'array', 'items': {'type': 'integer'}}},
                           'required': ['footer_bounds'], 'additionalProperties': False}}
        base.update(extra)
        return base

    def test_contract_only_in_strict_parameter(self):
        request = self.request()
        body = ark_module.body('doubao-seed-2-1-lite-260915', request, [ark_module.text_part(request)])
        fmt = body['text']['format']
        self.assertEqual((fmt['type'], fmt['strict'], fmt['schema']), ('json_schema', True, request['schema']))
        messages = body['instructions'] + json.dumps(body['input'], ensure_ascii=False)
        for term in ('footer_bounds', 'required', 'additionalProperties', 'json_schema'):
            self.assertNotIn(term, messages)
        self.assertEqual((body['stream'], body['store'], body['max_output_tokens']), (False, False, 8192))

    def test_runtime_contract_stays_in_input(self):
        request = self.request()
        request['input']['runtime_contract'] = {'retry': {'max_attempts': 3}}
        for mode in ('collect', 'structure'):
            body = ark_module.body('m', dict(request, response_mode=mode), [ark_module.text_part(request)])
            self.assertEqual(body['instructions'], request['instructions'])
            self.assertIn('max_attempts', json.dumps(body['input']))

    def test_collect_with_image_has_no_schema(self):
        request = self.request(response_mode='collect', images=['x.png'])
        content = [ark_module.text_part(request), {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA'}}]
        body = ark_module.body('m', request, content)
        self.assertNotIn('text', body)
        self.assertEqual(body['input'][0]['content'][1], {'type': 'input_image', 'image_url': 'data:image/png;base64,AA'})
        self.assertEqual(body['max_output_tokens'], 4096)

    def test_search_tool(self):
        request = self.request(response_mode='collect', web_search=True)
        body = ark_module.body('m', request, [ark_module.text_part(request)])
        self.assertEqual(body['tools'], [{'type': 'web_search', 'max_keyword': 2, 'limit': 3}])
        self.assertEqual((body['max_tool_calls'], body['max_output_tokens']), (2, 1200))

    def test_strict_output_refuses_images(self):
        with self.assertRaises(ModelError):
            ark_module.body('m', self.request(images=['x.png']), [])

    def test_brief_search_term_allows_small_budget(self):
        request = self.request(subtask='search_term', max_output_tokens=32)
        self.assertEqual(ark_module.body('m', request, [ark_module.text_part(request)])['max_output_tokens'], 32)
        request = self.request(max_output_tokens=32)
        self.assertEqual(ark_module.body('m', request, [ark_module.text_part(request)])['max_output_tokens'], 8192)

    def test_result_rules(self):
        with self.assertRaisesRegex(ModelError, '未完成'):
            ark_module.result({'status': 'incomplete'})
        with self.assertRaisesRegex(ModelError, '拒绝'):
            ark_module.result({'status': 'completed', 'output': [{'type': 'message', 'role': 'assistant',
                                                                   'content': [{'type': 'refusal'}]}]})
        with self.assertRaisesRegex(ModelError, '未返回'):
            ark_module.result({'status': 'completed', 'output': []})


class ArkTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = serve(FakeArk)
        cls.tmp = Path(tempfile.mkdtemp(prefix='dp-ark-'))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def client(self, key='k-123456789'):
        return ArkClient(lambda: key, 'doubao-seed-2-1-lite-260915',
                         'http://127.0.0.1:%d/api/v3' % self.server.server_port, allowed_image_root=self.tmp)

    def call(self, client, **extra):
        request = {'task_id': 't', 'request_id': extra.pop('request_id', 'r'), 'instructions': 'x', 'input': {},
                   'schema': {'type': 'object'}}
        request.update(extra)
        return client.answer(request)

    def setUp(self):
        FakeArk.mode, FakeArk.seen[:] = 'ok', []

    def test_success_shape_matches_the_kotlin_bridge(self):
        answer = self.call(self.client())
        self.assertTrue(answer['ok'])
        self.assertEqual(answer['content'], '{"code":37}')
        self.assertEqual((answer['provider'], answer['response_mode']), ('doubao', 'structure'))
        self.assertEqual(answer['usage']['total_tokens'], 7)
        for key in ('prepare_ms', 'http_wait_headers_ms', 'transport_total_ms', 'request_bytes', 'image_bytes'):
            self.assertIn(key, answer['timings'])

    def test_error_messages_keep_the_kernel_retry_contract(self):
        sys.path.insert(0, str(REPO / 'app/src/main/python'))
        from mobile_host import TRANSIENT_TRANSPORT, CANCELLED_REQUEST
        FakeArk.mode = '429'
        answer = self.call(self.client())
        self.assertEqual(answer['message'], '豆包 HTTP 429：请求频率或额度限制，进度已保留')
        self.assertTrue(TRANSIENT_TRANSPORT.search(answer['message']))
        FakeArk.mode = '500'
        self.assertTrue(TRANSIENT_TRANSPORT.search(self.call(self.client())['message']))
        FakeArk.mode = 'slow'
        answer = self.call(self.client(), request_budget_ms=500)
        self.assertTrue(TRANSIENT_TRANSPORT.search(answer['message']), answer)
        # Cancelling a task interrupts its call.
        client = self.client()
        threading.Timer(0.3, lambda: client.cancel('t')).start()
        answer = self.call(client)
        self.assertTrue(CANCELLED_REQUEST.search(answer['message']), answer)

    def test_missing_key_is_a_configuration_error(self):
        answer = self.call(self.client(key=''), web_search=True, response_mode='collect')
        self.assertEqual((answer['ok'], answer['error_kind']), (False, 'research_configuration'))

    def test_images_must_come_from_device_evidence(self):
        outside = Path(tempfile.mkdtemp()) / 'x.png'
        Image.new('RGB', (4, 4)).save(outside)
        answer = self.call(self.client(), response_mode='collect', images=[str(outside)])
        self.assertIn('截图必须来自本机任务证据', answer['message'])
        inside = self.tmp / 'ok.png'
        Image.new('RGB', (4, 4)).save(inside)
        self.assertTrue(self.call(self.client(), response_mode='collect', images=[str(inside)])['ok'])
        self.assertTrue(FakeArk.seen[-1]['body']['input'][0]['content'][1]['image_url'].startswith('data:image/png;base64,'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
