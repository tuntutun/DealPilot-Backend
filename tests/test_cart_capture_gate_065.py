"""The native-approved fresh cart image survives a harmless Python fingerprint change."""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import test_guided_shopping as fixtures
from PIL import Image
import adb
from event_device import targets_for_state
from guided_shopping import GuidedShopping, picture_key
from mobile_host import _device_type
from runtime import _Interrupted
import guided_user_cart as user_cart
import guided_pages as pages

FIXTURE = Path(__file__).parent / 'fixtures/cart-jd-063'
WORDS = json.loads((FIXTURE / 'evidence.json').read_text())['one']['records']


class ApprovedBridge:
    def __init__(self):
        self.state = {'observerEpoch': 'boot', 'windowId': 2544, 'packageName': fixtures.JD,
            'width': 1280, 'height': 2772, 'screenReady': True, 'targets': [
                fixtures.node('all', '全选', 2620), fixtures.node('pay', '去结算(1)', 2620),
                fixtures.node('notice', '店铺提示', 1300)], 'windows': []}
        self.response = {'ok': True, 'consistent': True, 'window_consistent': True, 'layout_stable': True,
            'capture_diagnostics': {'content_changes': {'selection_changed': False, 'price_changed': False,
                'critical_changed': False, 'content_compatible': True, 'changed_count': 1}}}
        self.last_request = None

    def request(self, method, payload):
        data = json.loads(payload)
        if method == 'owner': return '{"ok":true}'
        assert method in {'guided_picture', 'guided_state', 'observe'}, method
        self.last_request = (method, data)
        state = copy.deepcopy(self.state)
        if method in {'guided_picture', 'observe'}:
            shutil.copyfile(FIXTURE / 'one-rows.png', data['path'])
            # The native gate already allowed this change. No amount/selection changed.
            state['targets'][-1]['text'] = '店铺提示已更新'
            state['cartPageEvidence'] = 'cart_footer'
        return json.dumps({**self.response, 'state': state})


class CaptureRuntime(GuidedShopping):
    def __init__(self, directory):
        self.bridge = ApprovedBridge()
        self.device = _device_type(adb, targets_for_state)(directory, self.bridge)
        self.device.set_owner('android-local', 'AGENT', 'task')
        self.context = {'guided': {'platform': 'JD', 'step': 'read_cart', 'command_id': 'handoff',
            'cart_selection_owner': 'user', 'user_cart_ack': 'confirmed', 'automatic_cart': False},
            'runtime': {'serial': 'android-local'}}
        self.store = Mock(); self.store.data_dir = Path(directory)
        self._save = Mock(); self._check = Mock(); self._pause = Mock()
        self._frame_words = Mock(return_value=copy.deepcopy(WORDS))
        self.before = self._guide_read('task', self.context, 1)

    def run(self, mutate=None, section='cart'):
        original = self.device.observe
        def observe(*args, **kwargs):
            frame = original(*args, **kwargs)
            if kwargs.get('picture') and mutate: mutate(frame)
            return frame
        self.device.observe = observe
        return self._handoff_frame('task', self.context, 1, self.before, section)

    def handoff_data(self):
        return next(call.kwargs['data'] for call in self.store.event.call_args_list
                    if call.args[1] == 'GUIDED_HANDOFF_FRAME')


class CartCaptureGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def runtime(self):
        return CaptureRuntime(self.temp.name)

    def test_native_receipt_is_bound_to_entire_expected_and_current_frame(self):
        r = self.runtime()
        current, frame = r.run()
        self.assertIs(current, frame)
        self.assertNotEqual(picture_key(r.before), picture_key(frame))
        self.assertNotEqual(r.before['observation_id'], frame['observation_id'])
        self.assertEqual(frame['guided_capture_receipt'], user_cart.native_capture_receipt(
            'task', 'JD', r.before['native_state'], frame['observation_id']))
        self.assertTrue(Path(frame['screenshot_path']).is_file())
        r._frame_words.assert_called_once_with(frame)
        self.assertEqual(r.handoff_data()['capture_diagnostics']['post_capture_guard']['status'], 'accepted')
        self.assertEqual(r.handoff_data()['capture_diagnostics']['content_changes']['changed_count'], 1)
        self.assertNotIn('cart_facts', frame)

    def test_adapter_never_stamps_unapproved_or_non_picture_responses(self):
        for mutation in ({'ok': False}, {'consistent': False}, {'window_consistent': False}, {'layout_stable': False}):
            with self.subTest(mutation=mutation):
                r = self.runtime(); r.bridge.response.update(mutation)
                frame = r.device.observe('task', 'android-local', guided='JD', picture=True,
                    expected=r.before['native_state'])
                self.assertNotIn('guided_capture_receipt', frame)
        r = self.runtime()
        self.assertNotIn('guided_capture_receipt', r.before)
        self.assertNotIn('guided_capture_receipt', r.device.observe('task', 'android-local'))
        self.assertNotIn('guided_capture_receipt', r.device.observe('task', 'android-local', guided='JD', picture=True))

    def test_native_compatible_caption_change_is_not_rejected_by_raw_critical_diagnostic(self):
        r = self.runtime()
        r.before['targets'][-1]['text'] = '距限时补贴失效仅剩00:15:43'
        r.before['native_state']['targets'][-1]['text'] = '距限时补贴失效仅剩00:15:43'
        def compatible_caption(frame):
            frame['targets'][-1]['text'] = '距限时补贴失效仅剩00:15:42'
            frame['native_state']['targets'][-1]['text'] = '距限时补贴失效仅剩00:15:42'
            frame['capture_diagnostics']['content_changes']['critical_changed'] = True
        _, frame = r.run(compatible_caption)
        self.assertIsNotNone(frame)
        self.assertTrue(r.handoff_data()['capture_diagnostics']['content_changes']['critical_changed'])

    def test_receipt_surface_and_content_mutations_stay_rejected_with_native_diagnostics(self):
        def stale_expected(frame):
            expected = copy.deepcopy(self.active_runtime.before['native_state'])
            expected['targets'][0]['checked'] = True
            frame['guided_capture_receipt'] = user_cart.native_capture_receipt(
                'task', 'JD', expected, frame['observation_id'])
        mutations = {
            'missing receipt': lambda f: f.pop('guided_capture_receipt'),
            'other task': lambda f: f['guided_capture_receipt'].update(task_id='other'),
            'other expected': lambda f: f['guided_capture_receipt'].update(expected_digest='other'),
            'same surface other selection snapshot': stale_expected,
            'other frame': lambda f: f['guided_capture_receipt'].update(frame_ref='other'),
            'old frame': lambda f: f.update(observation_id='not-the-receipt-frame'),
            'epoch': lambda f: f['native_state'].update(observerEpoch='new-boot'),
            'window': lambda f: f['native_state'].update(windowId=99),
            'package': lambda f: f['native_state'].update(packageName=fixtures.TB),
            'dimensions': lambda f: f['native_state'].update(width=1281),
            'input denied': lambda f: f.update(input_allowed=False),
            'unstable': lambda f: f['capture_consistency'].update(status='layout_moving'),
            'layout moving': lambda f: f['capture_consistency'].update(layout_stable=False),
            'selection': lambda f: f['capture_diagnostics']['content_changes'].update(selection_changed=True),
            'price': lambda f: f['capture_diagnostics']['content_changes'].update(price_changed=True),
            'incompatible': lambda f: f['capture_diagnostics']['content_changes'].update(content_compatible=False),
            'unknown consistency': lambda f: f['capture_diagnostics']['content_changes'].pop('price_changed'),
            'non cart': lambda f: (f.update(targets=[]), f['native_state'].pop('cartPageEvidence')),
        }
        for name, mutation in mutations.items():
            with self.subTest(name=name):
                r = self.runtime(); self.active_runtime = r
                _, frame = r.run(mutation)
                self.assertIsNone(frame)
                data = r.handoff_data()
                self.assertIsNone(data['frame_ref'])
                self.assertEqual(data['capture_diagnostics']['post_capture_guard']['status'], 'rejected')
                self.assertIn('content_changes', data['capture_diagnostics'])
                self.assertTrue(all(ref is None for ref in r.context['guided']['pictures'].values()))

    def test_legacy_selection_and_uninvited_cart_paths_remain_strict(self):
        for changes in ({'cart_selection_owner': 'agent'}, {'automatic_cart': True},
                        {'user_cart_ack': None, 'command_id': None},
                        {'user_cart_ack': None, 'step': 'detail'}):
            with self.subTest(changes=changes):
                r = self.runtime(); r.context['guided'].update(changes)
                self.assertIsNone(r.run()[1]); r._frame_words.assert_not_called()
        r = self.runtime()
        self.assertIsNone(r.run(section='selection')[1])

    def test_first_cart_capture_does_not_bypass_user_selection_confirmation(self):
        r = self.runtime(); r.context['guided'].pop('user_cart_ack')
        r.context['guided']['step'] = 'open_cart'
        r._read_user_cart = Mock()
        r._guide_wait = Mock(side_effect=_Interrupted)
        with self.assertRaises(_Interrupted):
            r._guide_cart('task', r.context, 1, r.before)
        r._read_user_cart.assert_not_called()
        self.assertEqual(r._guide_wait.call_args.args[3], 'cart_select')
        self.assertTrue(r.context['guided']['cart_capture_binding']['frame_ref'])

    def test_confirmed_opaque_cart_still_requires_current_image(self):
        r = self.runtime()
        r.context['guided']['cart_capture_binding'] = user_cart.capture_binding(r.before)
        def opaque(frame):
            frame['targets'] = []; frame['native_state'].pop('cartPageEvidence')
        current, frame = r.run(opaque)
        self.assertIs(current, frame); self.assertIsNotNone(frame)
        self.assertEqual(pages.page(frame), 'CART')
        self.assertTrue(frame['verified_cart_photo'])
        r = self.runtime(); r._frame_words.return_value = []
        self.assertIsNone(r.run()[1])
        self.assertEqual(r.handoff_data()['capture_diagnostics']['post_capture_guard']['reason'],
                         'current_cart_image_unconfirmed')

    def test_saved_png_dimensions_and_protected_image_are_independent_guards(self):
        r = self.runtime()
        def wrong_image(frame): Image.new('RGB', (200, 100)).save(frame['screenshot_path'])
        self.assertIsNone(r.run(wrong_image)[1])
        self.assertEqual(r.handoff_data()['capture_diagnostics']['post_capture_guard']['reason'],
                         'cart_image_dimensions_changed')
        r = self.runtime()
        r._frame_words.return_value = WORDS + [{'text': '请完成安全验证', 'bounds': [100, 300, 700, 350]}]
        self.assertIsNone(r.run()[1])

    def test_cancellation_during_current_image_validation_never_accepts_a_frame(self):
        r = self.runtime()
        def cancelled(frame):
            r._check.side_effect = _Interrupted
            return WORDS
        r._frame_words.side_effect = cancelled
        with self.assertRaises(_Interrupted): r.run()
        self.assertTrue(all(ref is None for ref in r.context['guided']['pictures'].values()))
        self.assertFalse(any(call.args[1] == 'GUIDED_HANDOFF_FRAME' for call in r.store.event.call_args_list))


if __name__ == '__main__': unittest.main()
