"""Android adapter behavior with synthetic screenshots; no live phone or API."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
from ark_search_fixture import search_response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Algorithm'))
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
import os
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from PIL import Image
import adb
from event_device import targets_for_state
from mobile_host import _device_type, _rpc, start, stop, self_check, MobileModelEngine, _research_response, _map_search_refs


class FakeAndroid:
    def __init__(self):
        self.dispatched = []
        self.reject = False
        self.accessibility = True
        self.accessibility_setup = {'registered': True, 'enabled': True}
        self.foreground_changed = False
        self.state = {'protocol': 1, 'observerEpoch': 'fixture', 'windowId': 7,
                      'packageName': 'com.taobao.taobao', 'width': 400, 'height': 800,
                      'screenReady': True, 'nativeTaskOwnsDevice': False, 'stateVersion': 1,
                      'stable': True, 'targets': [], 'windows': []}

    def request(self, method, payload):
        data = json.loads(payload)
        if method == 'info':
            return json.dumps({'ok': True, 'configured': False, 'model': 'doubao-fixture',
                               'accessibility': self.accessibility, 'accessibility_setup': self.accessibility_setup})
        if method == 'observe':
            Image.new('RGB', (400, 800), 'white').save(data['path'])
            return json.dumps({'ok': True, 'consistent': True, 'state': self.state})
        if method == 'state':
            state = copy.deepcopy(self.state)
            if self.foreground_changed:
                state['windowId'] = 8
            return json.dumps({'ok': True, 'state': state})
        if method == 'execute':
            self.dispatched.append(data)
            return json.dumps({'ok': not self.reject, 'sent': not self.reject,
                               'system_accepted': not self.reject, 'effect_verified': False,
                               'error': 'target_changed' if self.reject else None})
        if method in ('owner', 'cancel', 'restore_shop'):
            return '{"ok":true}'
        raise AssertionError('Unexpected bridge method: ' + method)


class DeviceAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.bridge = FakeAndroid()
        self.device = _device_type(adb, targets_for_state)(self.temp.name, self.bridge)
        self.device.set_owner('android-local', 'AGENT', 'task')
        self.observation = self.device.observe('task', 'android-local')

    def tearDown(self):
        self.temp.cleanup()

    def tap(self, **changes):
        return {'type': 'tap', 'x': 100, 'y': 100, 'target_text': '搜索', 'request_id': 'one', **changes}

    def test_dispatch_receipt_never_counts_as_verified_effect(self):
        result = self.device.execute('task', 'android-local', self.tap(), self.observation)
        self.assertTrue(result['system_accepted'])
        self.assertFalse(result['effect_verified'])
        self.assertEqual(len(self.bridge.dispatched), 1)

    def test_same_observation_cannot_dispatch_twice(self):
        self.device.execute('task', 'android-local', self.tap(), self.observation)
        result = self.device.execute('task', 'android-local', self.tap(request_id='two'), self.observation)
        self.assertEqual(result['error'], 'observation_consumed')
        self.assertEqual(len(self.bridge.dispatched), 1)

    def test_human_ownership_blocks_input_before_android_call(self):
        self.device.set_owner('android-local', 'HUMAN', 'task')
        result = self.device.execute('task', 'android-local', self.tap(), self.observation)
        self.assertEqual(result['error'], 'manual_owner')
        self.assertEqual(self.bridge.dispatched, [])

    def test_checkout_and_addition_remain_prohibited_by_the_pc_gate(self):
        for label in ('去结算', '提交订单', '加入购物车', '领取优惠券'):
            with self.subTest(label=label):
                result = self.device.execute('task', 'android-local', self.tap(target_text=label), self.observation)
                self.assertEqual(result['error'], 'prohibited_commerce_action')
        self.assertEqual(self.bridge.dispatched, [])

    def test_changed_foreground_does_not_dispatch(self):
        self.bridge.foreground_changed = True
        result = self.device.execute('task', 'android-local', self.tap(), self.observation)
        self.assertEqual(result['error'], 'page_state_changed')
        self.assertEqual(self.bridge.dispatched, [])

    def test_android_rejection_preserves_the_not_sent_receipt(self):
        self.bridge.reject = True
        result = self.device.execute('task', 'android-local', self.tap(), self.observation)
        self.assertFalse(result['sent'])
        self.assertEqual(result['status'], 'rejected')
        self.assertEqual(result['error'], 'target_changed')

    def test_no_desktop_transport_exists_in_the_android_port(self):
        with self.assertRaisesRegex(adb.ADBError, 'never ADB'):
            self.device._command('android-local', [], 'test', [])

    def test_missing_permission_explains_the_phone_setting_instead_of_usb(self):
        from runtime import Runtime
        import threading
        self.bridge.accessibility = False
        self.bridge.accessibility_setup['enabled'] = False
        runtime = object.__new__(Runtime)
        runtime.device = self.device
        runtime._probe_lock = threading.Lock()
        runtime._condition = threading.Condition()
        runtime._device_status = {}
        status = runtime._probe_devices()
        self.assertFalse(status['available'])
        self.assertIn('屏幕辅助未开启', status['error'])
        self.assertIn('已下载的应用', status['error'])
        self.assertNotIn('USB', status['error'])

    def test_enabled_but_unbound_service_is_distinct_from_missing_permission(self):
        self.bridge.accessibility = False
        with self.assertRaisesRegex(adb.ADBError, '已开启但服务尚未连接'):
            self.device.devices()

    def test_capture_uses_real_image_dimensions_and_native_evidence(self):
        with Image.open(self.observation['screenshot_path']) as image:
            self.assertEqual(image.size, (400, 800))
        self.assertFalse(self.observation['desktop_required'])
        self.assertEqual(self.observation['native_state']['windowId'], 7)
        request = self.bridge.request
        changes = {'content_changes': {'changed_count': 1, 'content_compatible': True}}
        def diagnosed(method, payload):
            answer = json.loads(request(method, payload))
            if method == 'observe':
                answer['capture_diagnostics'] = changes
            return json.dumps(answer)
        self.bridge.request = diagnosed
        captured = self.device.observe('task', 'android-local')
        self.assertEqual(captured['capture_diagnostics'], changes)



class WorkbenchTests(unittest.TestCase):
    def test_same_pc_workbench_is_loopback_only_and_requires_the_app_session(self):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        with tempfile.TemporaryDirectory() as directory:
            try:
                info = json.loads(start(str(ROOT / 'kernel'), directory, FakeAndroid(), 'fixture-session'))
                with self.assertRaises(HTTPError) as rejected:
                    urlopen(info['url'] + '/api/deployment')
                self.assertEqual(rejected.exception.code, 403)
                request = Request(info['url'] + '/api/deployment', headers={'Cookie': 'dp_mobile_session=fixture-session'})
                with urlopen(request) as response:
                    actual = json.load(response)
                manifest = json.loads((ROOT / 'kernel/manifest.json').read_text())
                # Deployment reports the mobile component commits actually built,
                # and keeps the PC kernel provenance separately.
                self.assertEqual(actual['algorithm_commit'], manifest['component_commits']['algorithm'])
                self.assertEqual(actual['frontend_commit'], manifest['component_commits']['frontend'])
                self.assertEqual(actual['backend_commit'], manifest['commits']['DealPilot-Backend'])
                self.assertEqual(actual['kernel_source_commits'], manifest['commits'])
                self.assertFalse(actual['desktop_required'])
                self.assertTrue(json.loads(self_check())['ok'])
            finally:
                stop()


class DeploymentInfoTests(unittest.TestCase):
    def test_built_commits_are_reported_and_pc_provenance_kept_separately(self):
        from mobile_host import deployment_info
        manifest = {'kernel_id': 'k', 'local_patches': ['p'],
                    'commits': {'DealPilot-Backend': 'pcb', 'DealPilot-Algorithm': 'pca', 'DealPilot-Frontend': 'pcf'},
                    'component_commits': {'algorithm': 'mobile-a', 'frontend': 'mobile-f'}}
        info = deployment_info(manifest, 'doubao', {'backend_commit': 'mobile-b', 'version_name': '0.5.20'})
        self.assertEqual((info['backend_commit'], info['algorithm_commit'], info['frontend_commit']),
                         ('mobile-b', 'mobile-a', 'mobile-f'))
        self.assertEqual(info['kernel_source_commits']['DealPilot-Backend'], 'pcb')
        self.assertEqual(info['kernel_local_patches'], ['p'])


class ModelAdapterTests(unittest.TestCase):
    def setUp(self):
        from store import Store
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'data', Path(self.temp.name) / 'library')
        self.task = self.store.create_task({'text': 'synthetic cart review', 'quantity': 1})
        self.responses = []
        self.transport_timings = []
        self.requests = []
        self.research_responses = []
        parent = self

        class DoubaoFixture(FakeAndroid):
            def request(self, method, payload):
                if method == 'model':
                    data = json.loads(payload)
                    parent.requests.append(data)
                    if data.get('response_mode') == 'collect':
                        if data.get('web_search'):
                            return json.dumps({'ok': True, 'research_response': parent.research_responses.pop(0)})
                        return json.dumps({'ok': True, 'content': '当前原图：目标商品已勾选，件数1，底部合计清晰。'})
                    reply = {'ok': True, 'content': json.dumps(parent.responses.pop(0)),
                             'timings': parent.transport_timings.pop(0) if parent.transport_timings else {}}
                    if data.get('web_search'):
                        # One Ark call: the answer and its search receipt travel together.
                        reply['research_response'] = parent.research_responses.pop(0)
                    return json.dumps(reply)
                return super().request(method, payload)

        manifest = json.loads((ROOT / 'kernel/manifest.json').read_text())
        self.engine = MobileModelEngine(self.store, ROOT / 'kernel/DealPilot-Algorithm', manifest, DoubaoFixture())
        self.answer = {'status': 'SUCCESS', 'summary': 'synthetic verified cart', 'missing_fields': [], 'conflicts': [],
            'evidence_refs': ['original-frame'], 'data': {'verdict': 'SUPPORTED', 'blocking': False,
            'target_identity_supported': True, 'configuration_supported': True, 'quantity_supported': True,
            'total_supported': True, 'selected_target_only': True, 'conditional_price': False,
            'conditions': [], 'issues': [], 'candidate_issues': []}}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_offer_interpreter_is_one_separate_doubao_request_without_search_or_navigation(self):
        from offer_interpretation import build
        data = build({'platform':'JD','purchase':{'baseline':{}}})
        data['fingerprint'] = 'fixture'
        self.responses.append({'identity':{'status':'unknown','reason':'未读到商品'},'rows':[]})
        result = self.engine.call('offer_interpreter', self.task['id'], data)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request['role'], 'offer_interpreter')
        self.assertFalse(request['web_search'])
        self.assertTrue(request['direct_image_result'])
        self.assertEqual(request['response_mode'], 'structure')
        self.assertEqual(result['data']['rows'], [])

    def test_cart_reviewer_gets_original_png_and_produces_pc_compatible_replay_records(self):
        from replay_role import prepare_replay
        directory = self.store.data_dir / 'tasks' / self.task['id']
        directory.mkdir(parents=True)
        image = directory / 'original.png'
        Image.new('RGB', (100, 100), 'white').save(image)
        original = image.read_bytes()
        self.responses = [self.answer]
        answer = self.engine.call('evidence_reviewer', self.task['id'],
            {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']}, images=[str(image)])
        self.assertEqual(answer, self.answer)
        self.assertEqual(self.requests[0]['images'], [str(image)])
        self.assertEqual(image.read_bytes(), original)
        event = next(e for e in self.store.events(self.task['id']) if e['kind'] == 'ROLE_END')
        self.assertEqual(event['status'], 'SUCCESS')
        self.assertEqual(event['data']['output'], answer)
        payload, images = prepare_replay(self.store, self.task['id'], event['data']['request_id'])
        self.assertEqual(images, [str(image)])
        self.assertEqual(payload['input']['input_refs'], ['original-frame'])

    def test_invalid_model_output_cannot_pass_as_a_cart_review(self):
        from agents import EngineError
        self.responses = [{'status': 'SUCCESS'}] * 3
        with self.assertRaises(EngineError):
            self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote', 'input_refs': []})
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn('repair', self.requests[-1])
        self.assertIn('validation_failure', self.requests[-1]['input'])
        self.assertEqual(self.store.events(self.task['id'])[-1]['status'], 'FAILED')

    def test_unknown_evidence_cannot_become_supported_even_with_success_status(self):
        from agents import EngineError
        invented = copy.deepcopy(self.answer)
        invented['evidence_refs'] = ['frame-not-provided']
        self.responses = [invented] * 3
        with self.assertRaises(EngineError):
            self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']})

    def test_declared_current_frame_alias_avoids_a_second_visual_request(self):
        answer = copy.deepcopy(self.answer)
        answer['evidence_refs'] = ['[ref_1]']
        self.responses = [answer]
        result = self.engine.call('evidence_reviewer', self.task['id'],
                                 {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame'],
                                  'selected_candidate': {'observation_id': 'old-list-frame'}})
        self.assertEqual(result['evidence_refs'], ['original-frame'])
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request['input']['evidence_inputs'], [{'ref': 'original-frame', 'alias': '[ref_1]'}])
        self.assertEqual(request['schema']['properties']['evidence_refs']['items']['enum'], ['original-frame'])
        self.assertNotIn('enum', request['schema']['properties']['summary'])

    def test_historical_frame_is_rejected_and_repair_names_only_current_evidence(self):
        answer = copy.deepcopy(self.answer)
        answer['evidence_refs'] = ['old-list-frame']
        self.responses = [answer, self.answer]
        self.engine.call('evidence_reviewer', self.task['id'],
                         {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']})
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[1]['schema']['properties']['evidence_refs']['items']['enum'], ['original-frame'])
        self.assertIn('output_to_repair', self.requests[1]['input'])
        self.assertNotIn('repair', self.requests[1])
        retry = next(e for e in self.store.events(self.task['id']) if e['kind'] == 'ROLE_SCHEMA_RETRY')
        self.assertIn('reason', retry['data'])

    def test_pause_cancels_request_without_marking_the_model_unreachable(self):
        from agents import EngineError
        calls = [False, False, True]
        with self.assertRaises(EngineError):
            self.engine.call('evidence_reviewer', self.task['id'],
                             {'subtask': 'verify_cart_quote', 'input_refs': []},
                             cancelled=lambda: calls.pop(0) if calls else True)
        event = self.store.events(self.task['id'])[-1]
        self.assertEqual(event['status'], 'CANCELLED')
        self.assertIsNone(self.engine._last_error)

    def test_explicit_recovery_keeps_failed_pre_cart_choice_and_original_snapshot(self):
        from experiments import digest
        self.engine._pins.revision = 'compatible-old-core'
        saved = self.engine.pin(self.task['id'])
        saved['host_sha256'] = 'previous-host'
        saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
        self.engine._pins.path(self.task['id']).write_text(json.dumps(saved))
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'},
                   'source_selected_candidate': {'id': 'chosen-card'}}
        self.store.update_task(self.task['id'], {'status': 'ERROR', 'context': context})
        with self.assertRaises(RuntimeError):
            self.engine.continue_demand_handoff(self.task['id'])
        self.engine._recovery_commits = {'compatible-old-core'}
        current = self.engine.continue_demand_handoff(self.task['id'])
        self.assertEqual(current['host_sha256'], self.engine._pins.host_hash)
        self.assertEqual(self.store.get_task(self.task['id'])['context'], context)
        history = self.engine._pins.path(self.task['id']).parent / 'experiment-history'
        self.assertEqual(json.loads(next(history.glob('*.json')).read_text()), saved)
        self.assertEqual(self.store.get_task(self.task['id'])['status'], 'ERROR')

    def test_recovery_cannot_cross_cart_or_model_boundary(self):
        from experiments import digest
        self.engine._pins.revision = 'compatible-old-core'
        saved = self.engine.pin(self.task['id'])
        saved['host_sha256'] = 'previous-host'
        saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
        self.engine._pins.path(self.task['id']).write_text(json.dumps(saved))
        self.engine._recovery_commits = {'compatible-old-core'}
        for runtime, extra in (({'side': 'SOURCE', 'stage': 'cart'}, {}),
                               ({'side': 'TARGET', 'stage': 'detail_offer'}, {}),
                               ({'side': 'SOURCE', 'stage': 'detail_offer'}, {'source_quote': {'total_minor': 1}})):
            self.store.update_task(self.task['id'], {'status': 'ERROR', 'context': {'runtime': runtime, **extra}})
            with self.assertRaises(RuntimeError):
                self.engine.continue_demand_handoff(self.task['id'])

    def test_compatible_verified_source_resumes_at_strategy_without_restarting_jd(self):
        from experiments import digest
        self.engine._pins.revision = 'verified-previous-core'
        saved = self.engine.pin(self.task['id'])
        saved['host_sha256'] = 'previous-host'
        saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
        self.engine._pins.path(self.task['id']).write_text(json.dumps(saved))
        self.engine._verified_source_recovery = {'verified-previous-core'}
        quote = {'id': 'verified', 'quantity': 1, 'expected_quantity': 1, 'quantity_verified': True,
                 'total_minor': 899900, 'selection_isolated': True, 'evidence': self.answer['data']}
        context = {'runtime': {'stage': 'side_start', 'side': 'TARGET'}, 'source_platform': 'TAOBAO_FAMILY',
                   'source_quote': quote, 'source_selection': {'product_title': 'retained actual choice'}}
        self.store.update_task(self.task['id'], {'status': 'PAUSED', 'context': context,
                                                'manual_request': {'type': 'platform_verification'}})
        self.engine.continue_demand_handoff(self.task['id'])
        task = self.store.get_task(self.task['id'])
        self.assertEqual(task['context']['runtime'], {'stage': 'platform_review', 'side': 'SOURCE'})
        self.assertEqual(task['context']['source_quote'], quote)
        self.assertIsNone(task['manual_request'])
        self.assertEqual(task['status'], 'PAUSED')
        self.assertEqual(self.requests, [])

    def test_compatible_target_offer_fix_preserves_selection_and_requires_fresh_capture(self):
        from experiments import digest
        self.engine._pins.revision = 'verified-previous-core'
        saved = self.engine.pin(self.task['id'])
        saved['host_sha256'] = 'previous-host'
        saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
        self.engine._pins.path(self.task['id']).write_text(json.dumps(saved))
        self.engine._verified_source_recovery = {'verified-previous-core'}
        quote = {'id': 'verified', 'quantity': 1, 'expected_quantity': 1, 'quantity_verified': True,
                 'total_minor': 899900, 'selection_isolated': True, 'evidence': self.answer['data']}
        context = {'runtime': {'stage': 'detail_offer', 'side': 'TARGET'}, 'source_quote': quote,
                   'target_selected_candidate': {'id': 'selected'}, 'page_info_cache': {'old': 'misclassified'},
                   'recognitions': {'old': {'page_type': 'PRODUCT_DETAIL'}},
                   'target_detail_offer_progress': {'stage': 'ENTRY_READ', 'candidate_id': 'selected'}}
        self.store.update_task(self.task['id'], {'status': 'PAUSED', 'context': context,
            'manual_request': {'type': 'platform_verification', 'title': '优惠面板尚未打开'}})
        self.engine.continue_demand_handoff(self.task['id'])
        task = self.store.get_task(self.task['id']); restored = task['context']
        self.assertEqual(restored['runtime'], context['runtime'])
        self.assertEqual(restored['source_quote'], quote)
        self.assertEqual(restored['target_selected_candidate'], {'id': 'selected'})
        self.assertTrue(restored['target_detail_offer_progress']['resume_requires_capture'])
        self.assertNotIn('page_info_cache', restored)
        self.assertNotIn('recognitions', restored)
        self.assertIsNone(task['manual_request'])
        self.assertEqual(self.requests, [])

    def test_schema_repair_keeps_both_request_timings_without_logging_extra_transport_fields(self):
        self.responses = [{'status': 'SUCCESS'}, self.answer]
        self.transport_timings = [{'http_wait_headers_ms': 10, 'Authorization': 'private-fixture-token'},
                                  {'http_wait_headers_ms': 20, 'request_bytes': 200}]
        self.engine.call('evidence_reviewer', self.task['id'],
                         {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']})
        event = next(e for e in self.store.events(self.task['id']) if e['kind'] == 'ROLE_END')
        timings = event['data']['transport_timings']
        self.assertEqual([t['attempt'] for t in timings], [1, 2])
        self.assertEqual([t['http_wait_headers_ms'] for t in timings], [10, 20])
        self.assertNotIn('private-fixture-token', json.dumps(event))
        budgets = [request['request_budget_ms'] for request in self.requests]
        self.assertLessEqual(budgets[0], 45000)
        self.assertLessEqual(budgets[1], budgets[0])

    def test_web_sources_come_from_transport_not_model_citations_and_other_roles_remain_offline(self):
        url = 'https://consumer.huawei.com/cn/phones/mate-80/'
        answer = {'status': 'SUCCESS', 'summary': '联网商品选项', 'evidence_refs': [url],
            'missing_fields': [], 'conflicts': [], 'data': {
                'product_goal': '华为最新手机', 'source_platform': 'UNKNOWN', 'product_options': [
                    {'name': 'Mate80', 'category': '手机', 'attributes': [{'key': '配置', 'value': '16GB+1TB'}],
                     'search_query': '华为Mate80 16GB 1TB',
                     'reason': '官方在售型号', 'evidence_refs': [url], 'unknowns': []}],
                'unknowns': [], 'clarification_question': None}}
        self.research_responses = [search_response(json.dumps(answer), url, 'Huawei Mate80')]
        typed = json.loads(json.dumps(answer))
        typed['evidence_refs'] = [url, 'https://invented.example/model']  # not cited: dropped
        self.responses = [typed]
        actual = self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True, 'input_refs': []})
        self.assertEqual(actual, answer)
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.requests[0]['web_search'])
        self.assertEqual(self.requests[0]['response_mode'], 'structure')
        self.assertEqual(self.engine.research_sources(self.task['id']), [{'url': url, 'title': 'Huawei Mate80', 'index': 1}])
        self.responses = [self.answer]
        self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']})
        self.assertFalse(self.requests[-1]['web_search'])

    def test_research_format_repair_preserves_sources_without_second_search(self):
        url = 'https://example.com/official-product'
        answer = {'status': 'PARTIAL', 'summary': '方向待核实', 'evidence_refs': [url],
                  'missing_fields': [], 'conflicts': [], 'data': {'product_goal': '笔记本',
                  'source_platform': 'UNKNOWN', 'product_options': [], 'unknowns': [],
                  'clarification_question': None}}
        self.research_responses = [search_response('{"proposed_goals":[]}', url, '官方')]
        self.responses = [{'proposed_goals': []}, answer]
        result = self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(result, answer)
        self.assertEqual([r['web_search'] for r in self.requests], [True, False])
        self.assertEqual(self.requests[1]['input']['verified_search_sources'][0]['url'], url)
        self.assertIn('output_to_repair', self.requests[1]['input'])
        self.assertEqual(self.requests[1]['schema']['properties']['evidence_refs']['items']['enum'], [url])

    def test_invalid_output_is_classified_separately_from_transport_failure(self):
        self.responses = [{}, {}, {}]
        with self.assertRaises(RuntimeError) as caught:
            self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote'})
        self.assertEqual(caught.exception.error_kind, 'output_contract')
        self.assertEqual(self.engine.status()['status'], 'MODEL_OUTPUT_INVALID')

    def test_repair_transport_failure_does_not_reclassify_research_as_network_unavailable(self):
        from unittest.mock import patch
        response = {'content': '{}', 'research_response': search_response('{}')}
        with patch('mobile_host._rpc', side_effect=[response, RuntimeError('HTTP 503'), RuntimeError('HTTP 503')]):
            with self.assertRaises(RuntimeError) as caught:
                self.engine.call('demand', self.task['id'], {'subtask': 'propose_purchase_goals', 'web_search': True})
        self.assertEqual(caught.exception.error_kind, 'output_contract')

    def test_missing_or_incomplete_search_cannot_be_promoted_to_actual_sources(self):
        text = '{"evidence_refs":["https://invented.example/model"]}'
        response = search_response(text)
        response['output'][1]['content'][0]['annotations'] = []
        with self.assertRaisesRegex(RuntimeError, '引用来源'):
            _research_response(response)
        response = search_response(text)
        response['status'] = 'incomplete'
        with self.assertRaisesRegex(RuntimeError, '未完成'):
            _research_response(response)
        response = search_response(text)
        response['output'] = response['output'][1:]
        with self.assertRaisesRegex(RuntimeError, 'web_search'):
            _research_response(response)

    def test_citation_numbers_map_only_to_actual_provider_sources(self):
        actual = 'https://actual.example/product'
        answer = {'evidence_refs': ['[ref_2]'], 'data': {'product_options': [
            {'evidence_refs': ['[2]', '[ref_99]', 'https://invented.example/fake']} ]}}
        result = _map_search_refs(answer, [{'url': actual, 'title': 'actual source', 'index': 2}])
        self.assertEqual(result['evidence_refs'], [actual])
        self.assertEqual(result['data']['product_options'][0]['evidence_refs'],
                         [actual, '[ref_99]', 'https://invented.example/fake'])
        _, sources = _research_response(search_response('{}', actual, 'source'))
        self.assertEqual(sources[0]['index'], 1)

    def test_ark_annotations_are_deduplicated_without_promoting_unsafe_or_plain_text_urls(self):
        response = search_response('已核实 https://invented.example/fake')
        annotations = response['output'][1]['content'][0]['annotations']
        annotations += [dict(annotations[0]),
                        {'type': 'url_citation', 'url': 'javascript:alert(1)'},
                        {'type': 'url_citation', 'url': 'https://user:secret@example.com'},
                        {'type': 'unknown', 'url': 'https://invented.example/fake'}]
        _, sources = _research_response(response)
        self.assertEqual(sources, [{'url': 'https://official.example/current-series', 'title': '官方系列', 'index': 1}])
        response['output'].append({'type': 'web_search_call', 'status': 'in_progress'})
        with self.assertRaisesRegex(RuntimeError, 'web_search'):
            _research_response(response)
