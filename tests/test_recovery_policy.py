"""Replay failure shapes with no device actions or external model calls."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'kernel/DealPilot-Backend'), str(ROOT / 'kernel/DealPilot-Algorithm'),
                str(ROOT / 'app/src/main/python')]
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from retry_policy import RetryLedger, RetryLimit, action_scope, ledger_for
from runtime import Runtime
from dealpilot_algorithm.recovery import route_supplement, submitted_product_link
from dealpilot_algorithm.workflow import AlgorithmWorkflow
from dealpilot_algorithm.fused_workflow import FusedWorkflow
import test_mobile_chain_review_2 as chain
from test_mobile_chain_review_2 import bare_runtime


class RecoveryBudgetTests(unittest.TestCase):
    def test_android_host_bootstraps_before_kernel_paths_are_available(self):
        import subprocess
        script = "import importlib.util; s=importlib.util.spec_from_file_location('mobile_boot', %r); m=importlib.util.module_from_spec(s); s.loader.exec_module(m)" % str(ROOT / 'app/src/main/python/mobile_host.py')
        subprocess.run([sys.executable, '-I', '-c', script], check=True, capture_output=True)

    def test_model_limit_hands_control_back_for_text_and_image_supplements(self):
        from agents import EngineError
        from store import Store
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'data', Path(directory) / 'library')
            self.addCleanup(store.close)
            task = store.create_task({'text': '商品'})
            store.update_task(task['id'], {'context': {'runtime': {'stage': 'cart', 'side': 'SOURCE'}}})
            runtime = bare_runtime(store=store)
            runtime._check, runtime._role_states = Mock(), {}
            runtime._human = Mock(side_effect=RuntimeError('human handoff'))
            error = EngineError('wrapped limit'); error.__cause__ = RetryLimit('limit')
            runtime.engine.call.side_effect = error
            with self.assertRaisesRegex(RuntimeError, 'human handoff'):
                runtime._call('page_info', task['id'], 0, {'subtask': 'CART_FACTS'})
            self.assertIn('2 次重试上限', runtime._human.call_args.args[4])

    def test_capture_adapter_does_not_multiply_native_retry_budget(self):
        from mobile_host import _device_type
        import adb
        from event_device import targets_for_state
        bridge = Mock()
        bridge.request.return_value = json.dumps({'ok': False, 'error': 'screenshot_unavailable', 'capture_attempts': 3})
        with tempfile.TemporaryDirectory() as directory:
            device = _device_type(adb, targets_for_state)(directory, bridge)
            self.assertFalse(device._observe_native(Path(directory) / 'screen.png')['ok'])
            self.assertEqual(bridge.request.call_count, 1)

    def test_failed_goal_is_limited_across_restarts_continue_coordinates_and_popup_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'source_platform': 'JD',
                       'source_selected_candidate': {'id': 'selected'}}
            for x in (894, 900, 910):
                ledger = RetryLedger(directory)
                ticket = ledger.reserve('task', action_scope(context, {'type': 'tap',
                    'native_intent': 'OPEN_SELECTED_CANDIDATE', 'x': x, 'y': 1985}))
                self.assertEqual(ticket['attempt'], (894, 900, 910).index(x) + 1)
            with self.assertRaises(RetryLimit):
                RetryLedger(directory).reserve('task', action_scope(context,
                    {'type': 'tap', 'native_intent': 'OPEN_SELECTED_CANDIDATE', 'x': 1, 'y': 1}))
            for stage in ('side_start', 'cart', 'detail_offer'):
                context['runtime']['stage'] = stage
                ledger.reserve('popup', action_scope(context, {'type': 'tap', 'native_intent': 'CLOSE_AD'}))
            with self.assertRaises(RetryLimit):
                ledger.reserve('popup', action_scope(context, {'type': 'tap', 'native_intent': 'CLOSE_AD'}))

    def test_receipt_does_not_reset_budget_only_verified_progress_does(self):
        ledger = RetryLedger()
        first = ledger.reserve('t', {'goal': 'open'})
        second = ledger.reserve('t', {'goal': 'open'})
        ledger.confirm('t', first)  # Stale confirmation cannot accept the current attempt.
        third = ledger.reserve('t', {'goal': 'open'})
        with self.assertRaises(RetryLimit):
            ledger.reserve('t', {'goal': 'open'})
        ledger.confirm('t', third)
        self.assertEqual(ledger.reserve('t', {'goal': 'open'})['attempt'], 1)

    def test_alternating_intents_cannot_bypass_same_navigation_failure(self):
        ledger = RetryLedger()
        ctx = {'runtime': {'side': 'SOURCE', 'stage': 'side_start'}, 'source_platform': 'JD'}
        for intent in ('OPEN_SEARCH', 'TYPE_SEARCH', 'OPEN_HOME'):
            ledger.reserve('t', action_scope(ctx, {'type': 'tap', 'native_intent': intent}))
        with self.assertRaises(RetryLimit):
            ledger.reserve('t', action_scope(ctx, {'type': 'tap', 'native_intent': 'SUBMIT_SEARCH'}))

    def test_fourth_action_is_stopped_before_phone_or_target_capture(self):
        runtime = bare_runtime()
        runtime._check = Mock()
        runtime._human = Mock(side_effect=RuntimeError('handoff'))
        runtime._refresh_before_send = Mock(return_value=({'observation_id': 'fresh'}, {}, {}, {}))
        context = {'runtime': {'side': 'SOURCE', 'stage': 'side_start'}, 'source_platform': 'JD'}
        action = {'type': 'open_app', 'platform': 'JD'}
        for _ in range(3):
            runtime._execute('t', context, 0, action, {}, 'open JD')
        with self.assertRaisesRegex(RuntimeError, 'handoff'):
            runtime._execute('t', context, 0, action, {}, 'open JD')
        self.assertEqual(runtime._refresh_before_send.call_count, 3)
        runtime.device.execute.assert_not_called()
        self.assertNotIn('_retry_ticket', Runtime._proposal({**action, '_retry_ticket': {'key': 'private'}}, {}))

    def test_reusing_a_prepared_action_cannot_reuse_its_attempt_reservation(self):
        runtime = bare_runtime()
        runtime._check = Mock()
        runtime._human = Mock(side_effect=RuntimeError('handoff'))
        runtime._refresh_before_send = Mock(return_value=({'observation_id': 'fresh'}, {}, {}, {}))
        ctx = {'runtime': {'side': 'SOURCE', 'stage': 'side_start'}, 'source_platform': 'JD'}
        action = {'type': 'open_app', 'platform': 'JD'}
        action['_retry_ticket'] = runtime._reserve_action_attempt('t', ctx, 0, action)
        for _ in range(3): runtime._execute('t', ctx, 0, action, {}, 'open')
        with self.assertRaisesRegex(RuntimeError, 'handoff'): runtime._execute('t', ctx, 0, action, {}, 'open')
        self.assertEqual(runtime._refresh_before_send.call_count, 3)


class SupplementRoutingTests(unittest.TestCase):
    def flow(self):
        flow = FusedWorkflow()
        flow.execution_profile = 'pc_fused_v1'
        flow._check, flow._record_page, flow._local_operation = Mock(), Mock(), Mock()
        flow._capture = Mock(return_value={'observation_id': 'live', 'width': 100, 'height': 200})
        flow._fast_page = Mock(return_value={'platform': 'JD', 'page_type': 'HOME', 'page_loaded': True})
        return flow

    def test_navigation_receives_understood_goal_without_local_override(self):
        flow = self.flow()
        ctx = {'runtime': {'side': 'SOURCE', 'stage': 'open_candidate', 'serial': 'phone'}, 'source_platform': 'JD',
               'user_guidance': {'side': 'SOURCE', 'stage': 'open_candidate', 'next_goal': '核对当前商品，再打开详情'}}
        flow._call = Mock(return_value={'data': {'page': {'platform': 'JD', 'page_type': 'PRODUCT_DETAIL',
                              'page_loaded': True}, 'goal_reached': True, 'requires_user': False}})
        flow._drive('t', ctx, 0, 'Open selected product', stop_at_page='PRODUCT_DETAIL')
        self.assertIn('核对当前商品', flow._call.call_args.args[3]['goal'])
        flow._local_operation.assert_not_called()

    def test_exact_link_is_opened_even_when_unrelated_detail_is_visible(self):
        flow = self.flow()
        flow._fast_page.return_value = {'platform': 'JD', 'page_type': 'PRODUCT_DETAIL', 'page_loaded': True}
        frame = flow._capture.return_value
        ctx = {'runtime': {'side': 'SOURCE', 'stage': 'side_start', 'serial': 'phone'}, 'source_platform': 'JD'}
        flow._rebind_fused_action = Mock(return_value=frame)
        def execute(*args, **kwargs):
            ctx['runtime']['sent_action_sequence'] = 1
            return {'observation_id': 'linked-detail'}
        flow._execute = Mock(side_effect=execute)
        flow._drive('t', ctx, 0, 'Open link', {'exact_submitted_url': 'https://item.jd.com/123.html'},
                    stop_at_page='PRODUCT_DETAIL')
        self.assertEqual(flow._execute.call_args.args[3]['url'], 'https://item.jd.com/123.html')
        self.assertEqual(flow._execute.call_count, 1)
    def test_handoff_continue_with_note_queues_read_only_interpretation(self):
        from store import Store
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'data', Path(directory) / 'library')
            self.addCleanup(store.close)
            bridge = Mock()
            bridge.request.side_effect = lambda method, payload: json.dumps({'ok': True,
                'state': {'packageName': 'com.jingdong.app.mall'}})
            runtime = bare_runtime(bridge=bridge, store=store)
            task = store.create_task({'text': '手机', 'quantity': 1})
            store.update_task(task['id'], {'status': 'HUMAN_WAIT', 'platform': 'JD', 'context': {
                'runtime': {'stage': 'open_candidate', 'side': 'SOURCE'}, 'source_platform': 'JD'},
                'manual_request': {'type': 'platform_verification', 'title': '打开商品被拦截'}})
            updated = runtime.control(task['id'], {'action': 'continue', 'note': '我已经手动打开了商品详情'})
            self.assertEqual(updated['context']['runtime']['stage'], 'review_supplement')
            self.assertEqual(updated['context']['pending_user_supplement']['original_stage'], 'open_candidate')
            runtime.device.execute.assert_not_called()

    def test_upload_api_saves_valid_image_and_passes_only_artifact_metadata(self):
        from server import _Handler, RequestError
        from store import Store
        import base64
        import io
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'data', Path(directory) / 'library')
            self.addCleanup(store.close)
            task = store.create_task({'text': '手机', 'quantity': 1})
            store.update_task(task['id'], {'status': 'HUMAN_WAIT', 'manual_request': {'type': 'platform_verification'}})
            png = io.BytesIO(); Image.new('RGB', (10, 10), 'white').save(png, format='PNG')
            handler = _Handler.__new__(_Handler)
            handler.server = Mock(store=store, runtime=Mock())
            handler._json = Mock()
            upload = {'name': '../../reference.png', 'type': 'image/png', 'data': base64.b64encode(png.getvalue()).decode()}
            handler._body = Mock(return_value={'action': 'continue', 'images': [upload]})
            handler._post_control(task['id'])
            images = handler.server.runtime.control.call_args.args[1]['images']
            self.assertEqual(images[0]['name'], 'reference.png')
            self.assertEqual(Path(images[0]['path']).read_bytes(), png.getvalue())
            self.assertNotIn('data', images[0])
            handler._body = Mock(return_value={'action': 'continue', 'images': [upload] * 8})
            with self.assertRaises(RequestError): handler._post_control(task['id'])

    def test_uploaded_detail_alone_cannot_advance_actual_home_page(self):
        interpretation = {'decision': 'CONTINUE_CURRENT', 'selected_product_supported': True}
        home = {'platform': 'JD', 'page_type': 'HOME', 'page_loaded': True}
        self.assertEqual(route_supplement('open_candidate', interpretation, home, 'JD'), 'open_candidate')
        live_detail = {**home, 'page_type': 'PRODUCT_DETAIL'}
        self.assertEqual(route_supplement('open_candidate', interpretation, live_detail, 'JD'), 'detail_offer')
        self.assertIsNone(route_supplement('open_candidate', {**interpretation, 'selected_product_supported': False}, live_detail, 'JD'))
        panel = {**home, 'page_type': 'OFFER_PANEL', 'overlays': [{'type': 'PANEL', 'blocking': True}]}
        self.assertEqual(route_supplement('detail_offer', interpretation, panel, 'JD'), 'detail_offer')

    def test_login_wrong_platform_and_model_request_to_change_item_stay_manual(self):
        for page in [{'platform': 'JD', 'page_type': 'VERIFICATION', 'page_loaded': True},
                     {'platform': 'TAOBAO_FAMILY', 'page_type': 'PRODUCT_DETAIL', 'page_loaded': True}]:
            self.assertIsNone(route_supplement('open_candidate', {'decision': 'CONTINUE_CURRENT'}, page, 'JD'))
        self.assertIsNone(route_supplement('cart', {'decision': 'REINTERPRET_DEMAND'}, {}, 'JD'))

    def test_interpretation_uses_live_frame_and_marks_uploaded_reference_without_reset(self):
        runtime = Runtime.__new__(Runtime)
        runtime.store, runtime._save, runtime._read_detail = Mock(), Mock(), Mock()
        live = {'observation_id': 'current-phone', 'screenshot_path': '/tmp/current.png'}
        runtime._capture = Mock(return_value=live)
        runtime._fast_page = Mock(return_value={'platform': 'JD', 'page_type': 'PRODUCT_DETAIL', 'page_loaded': True})
        runtime._call = Mock(return_value={'status': 'SUCCESS', 'conflicts': [], 'data': {
            'decision': 'CONTINUE_CURRENT', 'selected_product_supported': True, 'understanding': '已手动打开所选商品',
            'next_goal': '读取当前详情和优惠', 'requirements': ['512GB'], 'question': None}})
        context = {'runtime': {'stage': 'review_supplement', 'side': 'SOURCE', 'serial': 'phone'},
                   'source_platform': 'JD', 'source_selected_candidate': {'id': 'selected'},
                   'pending_user_supplement': {'id': 's1', 'note': '已经打开了', 'original_stage': 'open_candidate',
                       'images': [{'path': '/tmp/reference.png', 'name': 'reference.png'}]}}
        ledger = ledger_for(runtime)
        for _ in range(3): ledger.reserve('t', {'goal': 'failed click'})
        runtime._review_supplement('t', context, 0)
        self.assertEqual(context['runtime']['stage'], 'detail_offer')
        runtime._read_detail.assert_called_once()
        images = runtime._call.call_args.args[4]
        self.assertEqual(images[0]['observation_id'], 'current-phone')
        self.assertEqual(images[1]['provenance'], 'USER_REFERENCE_NOT_LIVE_SCREEN')
        with self.assertRaises(RetryLimit): ledger.reserve('t', {'goal': 'failed click'})

    def test_product_link_skips_demand_and_keeps_exact_share_url(self):
        task_input = {'url': 'https://e.tb.cn/h.example?tk=token HU071', 'text': '', 'quantity': 1}
        flow = AlgorithmWorkflow()
        flow.store, flow._save, flow._call = Mock(), Mock(), Mock()
        flow.store.get_task.return_value = {'input': task_input}
        context = {'runtime': {'stage': 'demand', 'side': 'SOURCE'}}
        flow._demand('t', context, 0)
        flow._call.assert_not_called()
        self.assertEqual(context['source_link'], 'https://e.tb.cn/h.example?tk=token')
        self.assertEqual(context['runtime']['stage'], 'side_start')
        self.assertEqual(submitted_product_link({'text': '看这个 https://item.jd.com/123.html'}),
                         ('https://item.jd.com/123.html', 'JD'))
        self.assertIsNone(submitted_product_link({'url': 'https://jd.com.attacker.test/item/123'}))


class SharedModelBudgetTests(unittest.TestCase):
    setUp = chain.TransportRetryTests.setUp
    tearDown = chain.TransportRetryTests.tearDown
    call = chain.TransportRetryTests.call

    def test_valid_but_unconfirmed_reviews_still_exhaust_budget(self):
        from agents import EngineError
        answer = copy.deepcopy(self.answer)
        answer['data']['target_identity_supported'] = False
        self.replies = [{'ok': True, 'content': json.dumps(answer)} for _ in range(3)]
        for _ in range(3): self.call()
        with self.assertRaises(EngineError): self.call()
        self.assertEqual(len(self.requests), 3)
        self.store.update_task(self.task['id'], {'context': {'user_guidance': {'supplement_id': 'new-user-evidence'}}})
        self.replies = [{'ok': True, 'content': json.dumps(self.answer)}]
        self.assertEqual(self.call()['status'], 'SUCCESS')
    def test_transport_then_format_then_transport_cannot_make_fourth_request_even_after_resume(self):
        from agents import EngineError
        self.replies = [{'ok': False, 'error': 'X', 'message': 'timeout'},
                        {'ok': True, 'content': '{}'},
                        {'ok': False, 'error': 'X', 'message': 'timeout'},
                        {'ok': True, 'content': json.dumps(self.answer)}]
        with self.assertRaises(EngineError): self.call()
        self.assertEqual(len(self.requests), 3)
        self.engine.__dict__.pop('_retry_ledger', None)  # Simulate process restart.
        with self.assertRaises(EngineError): self.call()
        self.assertEqual(len(self.requests), 3)


if __name__ == '__main__':
    unittest.main()
