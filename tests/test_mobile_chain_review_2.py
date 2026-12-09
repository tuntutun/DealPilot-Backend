"""0.5.22 adapter fixes from the second chain review; synthetic, no phone or API."""
import json
from datetime import datetime
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Algorithm'))
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from runtime import Runtime, _Interrupted
from store import Store
import mobile_host
from mobile_host import mobile_runtime_type, MobileModelEngine


class Handoff(Exception):
    pass


def bare_runtime(bridge=None, store=None):
    cls = mobile_runtime_type(Runtime, bridge or mock.Mock())
    runtime = cls.__new__(cls)
    runtime.store = store or mock.Mock()
    runtime.execution_profile = 'pc_fused_v1'
    runtime.text_reader = mock.Mock()
    runtime.text_reader.read.return_value = {}
    runtime._condition = threading.Condition(threading.RLock())
    runtime._flags, runtime._queue, runtime._archiving = {}, [], set()
    runtime._active_task_id = None
    runtime._device_status = {'serial': None}
    runtime.engine = mock.Mock()
    runtime.device = mock.Mock()
    return runtime


class RejectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.runtime = bare_runtime()
        self.runtime._capture = mock.Mock(return_value={'observation_id': 'fresh'})
        self.runtime._check = mock.Mock()

        def human(task_id, context, generation, kind, title, *rest):
            raise Handoff(title)
        self.runtime._human = human
        self.context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer', 'serial': 's'}}

    def handle(self, error, sent=False):
        return self.runtime._handle_unconfirmed_action(
            't', self.context, 0, {'type': 'tap'}, {'observation_id': 'o', 'native_state': {'protocol': 1}}, 'g', None,
            {'request_id': 'r'}, {}, {'ok': False, 'sent': sent, 'error': error}, True, True, True)

    def test_phone_side_refusals_that_sent_nothing_reobserve_instead_of_handing_off(self):
        for code in ('observation_foreground_unverified', 'input_target_changed', 'screen_not_ready'):
            self.assertEqual(self.handle(code)['observation_id'], 'fresh')
        self.assertEqual(self.context['latest_observation']['observation_id'], 'fresh')

    def test_locked_screen_that_stays_locked_asks_to_unlock(self):
        self.runtime._capture.side_effect = RuntimeError('screen_not_ready')
        with self.assertRaisesRegex(Handoff, '亮屏'):
            self.handle('screen_not_ready')

    def test_obscured_point_names_phone_windows_not_the_pc_shortcut(self):
        with self.assertRaisesRegex(Handoff, '有窗口挡住'):
            self.handle('input_point_obscured')

    def test_possibly_sent_or_prohibited_actions_still_go_to_the_user(self):
        with self.assertRaises(Handoff):
            self.handle('gesture_not_confirmed', sent=True)
        with self.assertRaises(Handoff):
            self.handle('prohibited_commerce_action')

    def test_released_phone_control_pauses_the_task(self):
        with mock.patch.object(Runtime, 'control') as control:
            with self.assertRaises(_Interrupted):
                self.handle('manual_owner')
        control.assert_called_once()
        self.assertEqual(control.call_args[0][2], {'action': 'pause'})


class RestoreShopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'tasks', Path(self.temp.name) / 'lib')
        self.calls = []
        self.foreground = 'com.dealpilot.mobile'
        parent = self

        class Bridge:
            def request(self, method, payload):
                parent.calls.append((method, json.loads(payload)))
                if method == 'restore_shop':
                    parent.foreground = 'com.jingdong.app.mall'
                if method == 'state':
                    return json.dumps({'ok': True, 'state': {'packageName': parent.foreground}})
                return json.dumps({'ok': True, 'launched': None})
        self.runtime = bare_runtime(Bridge(), self.store)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def paused(self, stage, platform):
        task = self.store.create_task({'text': '耳机'})
        self.store.update_task(task['id'], {'status': 'PAUSED', 'platform': platform,
                                            'context': {'runtime': {'stage': stage, 'side': 'SOURCE'}}})
        return task['id']

    def test_demand_stage_resume_does_not_open_a_default_shop(self):
        result = self.runtime.control(self.paused('demand', 'AUTO'), {'action': 'resume'})
        self.assertEqual(result['status'], 'QUEUED')
        self.assertNotIn('restore_shop', [m for m, _ in self.calls])

    def test_shop_stage_resume_still_returns_to_the_chosen_platform(self):
        with mock.patch('mobile_host.time.sleep'):
            self.runtime.control(self.paused('collect_candidates', 'JD'), {'action': 'resume'})
        self.assertIn(('restore_shop', {'platform': 'JD'}), self.calls)

    def test_resume_does_not_relaunch_a_shop_already_in_foreground(self):
        self.foreground = 'com.jingdong.app.mall'
        self.runtime.control(self.paused('collect_candidates', 'JD'), {'action': 'resume'})
        self.assertNotIn('restore_shop', [method for method, _ in self.calls])


def page_observation(oid, texts=(), task='t'):
    return {'observation_id': oid, 'task_id': task, 'package': 'com.taobao.taobao', 'width': 1000, 'height': 2000,
            'targets': [{'text': t} for t in texts], 'screenshot_path': '/tmp/x.png', 'input_allowed': True,
            'native_state': {'observerEpoch': 'e'}}


class ClaimFailureScopeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = bare_runtime()
        self.runtime._save = mock.Mock()
        self.page = {}
        self.runtime._fast_page = mock.Mock(side_effect=lambda o: self.page)
        self.context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'source_selected_candidate': {'id': 'c'}}

    def test_validity_note_on_an_offer_panel_is_not_a_claim_failure(self):
        obs = page_observation('o1', ['店铺优惠券 满300减30', '领取后7天内有效，过期作废'])
        self.assertIsNone(self.runtime._promotion_failure(obs))

    def test_recognized_failure_popup_still_counts(self):
        self.page = {'promotion_failed': True}
        obs = page_observation('o1', ['红包已领完', '知道了'])
        self.assertIsNotNone(self.runtime._promotion_failure(obs))

    def test_after_our_claim_a_failure_counts_but_a_success_with_expiry_does_not(self):
        self.runtime._claim_sent['t'] = {'identity': 'p', 'at_ms': time.time() * 1000 - 500}
        self.assertIsNotNone(self.runtime._promotion_failure(page_observation('o1', ['红包领取失败，请稍后再试'])))
        self.assertIsNone(self.runtime._promotion_failure(page_observation('o2', ['领取成功', '红包3天后过期'])))

    def test_an_entry_never_tried_is_not_excluded_for_the_whole_task(self):
        self.page = {'promotion_claim': {'label': '开心收下'}, 'promotion_identity': ['10元']}
        with mock.patch.object(Runtime, '_skip_promotion_claim'):
            self.runtime._skip_promotion_claim('t', self.context, 1, page_observation('o1'), '页面提示')
        self.assertEqual(self.context.get('skipped_promotion_identities', []), [])

    def test_a_claim_refused_before_sending_owns_no_later_feedback(self):
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer', 'sent_action_sequence': 3}}
        with mock.patch.object(Runtime, '_execute') as execute:
            with self.assertRaisesRegex(RuntimeError, '仅记录'):
                self.runtime._execute('t', context, 1, {'native_intent': 'CLAIM_PROMOTION', 'target_text': '收下'},
                                      page_observation('o1'), 'g')
            execute.assert_not_called()
        self.assertNotIn('t', self.runtime._claim_sent)

        self.assertEqual(context['runtime']['sent_action_sequence'], 3)


class TransportRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'data', Path(self.temp.name) / 'library')
        self.task = self.store.create_task({'text': 'x', 'quantity': 1})
        self.replies = []
        self.requests = []
        self.clock = [1000.0]
        self.model_seconds = 0.0
        parent = self

        class Bridge:
            def request(self, method, payload):
                if method == 'info':
                    return json.dumps({'ok': True, 'configured': True, 'model': 'doubao-fixture', 'accessibility': True})
                if method == 'model':
                    parent.requests.append(json.loads(payload))
                    parent.clock[0] += parent.model_seconds
                    return json.dumps(parent.replies.pop(0))
                return '{"ok":true}'
        manifest = json.loads((ROOT / 'kernel/manifest.json').read_text())
        self.engine = MobileModelEngine(self.store, ROOT / 'kernel/DealPilot-Algorithm', manifest, Bridge())
        self.answer = {'status': 'SUCCESS', 'summary': 'ok', 'missing_fields': [], 'conflicts': [], 'evidence_refs': [],
            'data': {'verdict': 'SUPPORTED', 'blocking': False, 'target_identity_supported': True,
                     'configuration_supported': True, 'quantity_supported': True, 'total_supported': True,
                     'selected_target_only': True, 'conditional_price': False, 'conditions': [], 'issues': [],
                     'candidate_issues': []}}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def call(self):
        with mock.patch('mobile_host.time.sleep'):
            return self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote', 'input_refs': []})

    def test_a_dropped_connection_is_retried_once(self):
        self.replies = [{'ok': False, 'error': 'MOBILE_ILLEGALARGUMENTEXCEPTION', 'message': '豆包 HTTP 503：busy；进度已保留'},
                        {'ok': True, 'content': json.dumps(self.answer)}]
        self.assertEqual(self.call()['status'], 'SUCCESS')
        self.assertEqual(len(self.requests), 2)
        kinds = [e['kind'] for e in self.store.events(self.task['id'])]
        self.assertIn('ROLE_TRANSPORT_RETRY', kinds)

    def test_a_timeout_gets_one_fresh_bounded_budget(self):
        self.replies = [{'ok': False, 'error': 'MOBILE_INTERRUPTEDIOEXCEPTION', 'message': 'timeout'},
                        {'ok': True, 'content': json.dumps(self.answer)}]
        self.model_seconds = 46.0  # the first request used up the whole role budget
        with mock.patch('mobile_host.time.monotonic', side_effect=lambda: self.clock[0]):
            self.call()
        self.assertLessEqual(self.requests[1]['request_budget_ms'], mobile_host.TRANSPORT_RETRY_FRESH_MS)

    def test_a_refused_key_or_a_second_failure_is_not_retried(self):
        from agents import EngineError
        self.replies = [{'ok': False, 'error': 'X', 'message': '豆包 HTTP 401：请检查 API Key'}]
        with self.assertRaises(EngineError):
            self.call()
        self.assertEqual(len(self.requests), 1)
        self.requests.clear()
        self.replies = [{'ok': False, 'error': 'X', 'message': 'timeout'}, {'ok': False, 'error': 'X', 'message': 'timeout'}]
        with self.assertRaises(EngineError):
            self.call()
        self.assertEqual(len(self.requests), 2)


class OverlayAndRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'tasks', Path(self.temp.name) / 'lib')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def stamp(self, task_id, iso):
        with self.store._lock, self.store._db:
            task = self.store.get_task(task_id)
            task['updated_at'] = iso
            self.store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (json.dumps(task), task_id))

    def test_a_recent_failure_is_shown_and_old_paused_tasks_are_not(self):
        old = self.store.create_task({'text': 'old'})
        self.store.update_task(old['id'], {'status': 'PAUSED'})
        self.stamp(old['id'], '2026-11-01T00:00:00.000Z')
        failed = self.store.create_task({'text': 'failed'})
        self.store.update_task(failed['id'], {'status': 'ERROR', 'error': 'x'})
        self.assertEqual(mobile_host._recent_task_id(self.store), failed['id'])
        done = self.store.create_task({'text': 'done'})
        self.store.update_task(done['id'], {'status': 'COMPLETED'})
        # Finishing the newest task ends this overlay session; an older error
        # must not resurrect a floating guide when the user returns to the shop.
        self.stamp(failed['id'], '2026-11-27T00:00:00.000Z')
        self.stamp(done['id'], '2026-11-27T00:01:00.000Z')
        now = datetime.fromisoformat('2026-11-27T00:02:00+00:00').timestamp()
        self.assertIsNone(mobile_host._recent_task_id(self.store, now))

    def test_only_screenshots_of_long_finished_tasks_are_removed(self):
        tasks = {}
        for name, status, stamp in (('old_done', 'COMPLETED', '2026-10-01T00:00:00.000Z'),
                                    ('old_paused', 'PAUSED', '2026-10-01T00:00:00.000Z'),
                                    ('new_done', 'COMPLETED', None)):
            task = self.store.create_task({'text': name})
            self.store.update_task(task['id'], {'status': status})
            if stamp:
                self.stamp(task['id'], stamp)
            directory = self.store.data_dir / 'tasks' / task['id']
            directory.mkdir(parents=True)
            (directory / 'screen-a.png').write_bytes(b'x')
            (directory / 'answer-a.json').write_text('{}')
            tasks[name] = directory
        self.assertEqual(mobile_host._prune_old_evidence(self.store), 1)
        self.assertFalse((tasks['old_done'] / 'screen-a.png').exists())
        self.assertTrue((tasks['old_done'] / 'answer-a.json').exists())
        self.assertTrue((tasks['old_paused'] / 'screen-a.png').exists())
        self.assertTrue((tasks['new_done'] / 'screen-a.png').exists())


if __name__ == '__main__':
    unittest.main()
