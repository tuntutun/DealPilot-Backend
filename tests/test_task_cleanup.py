"""Local deletion keeps conclusions, removes pixels, and cannot race task writers."""
import base64
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from store import Store
from runtime import Runtime
from server import _Handler, RequestError
import guided_preferences
import mobile_host


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = Store(root / 'data', root / 'library')
        self.task = self.store.create_task({'text': '同一规格比价'})
        self.task_id = self.task['id']
        self.directory = self.store.data_dir / 'tasks' / self.task_id
        self.directory.mkdir()
        self.image = self.directory / 'screen-one.png'
        self.image.write_bytes(b'original-pixels')
        self.other_image = self.directory / 'screen-two.png'
        self.other_image.write_bytes(b'other-pixels')
        self.derived = self.directory / 'transport-call-0.jpg'
        self.derived.write_bytes(b'derived-pixels')
        self.crop = self.directory / 'crop-one.png'
        self.crop.write_bytes(b'crop-pixels')
        self.url = '/artifacts/%s/%s' % (self.task_id, self.image.name)
        report = {'cart': {'basket_total_minor': 25999}, 'offers': [{'text': '积分抵259.99元',
                  'verification': 'image_verified', 'evidence_refs': ['one']}],
                  'crop_records': [{'source_frame_ref': 'one', 'crop_ref': 'one'}],
                  'offer_capture': {'tabs': [{'evidence_refs': ['one']}]},
                  'evidence': {'screenshot_path': str(self.image), 'screenshot_url': self.url}}
        self.store.update_task(self.task_id, {'status': 'COMPLETED', 'context': {
            'guided': {'step': 'result'}, 'platform_reports': {'source': report},
            'guided_readings': {'source': {'offers': {'ref': 'one', 'state': 'read'}}}},
            'result': {'platform_reports': {'source': copy.deepcopy(report)}}})
        self.store.event(self.task_id, 'SCREENSHOT', data={'screenshot_url': self.url})
        (self.directory / 'input-call.json').write_text(json.dumps({'images': [str(self.image)],
             'image_transforms': [{'source_path': str(self.image), 'derived_path': str(self.derived)}]}))
        (self.directory / 'prompt-call.txt').write_text('Read ' + str(self.image))
        self.runtime = Runtime.__new__(Runtime)
        self.runtime.store = self.store
        self.runtime.engine = mock.Mock()
        self.runtime._device_lock = threading.RLock()
        self.runtime._condition = threading.Condition(threading.RLock())
        self.runtime._archiving = set()
        self.runtime._flags = {}
        self.runtime._queue = []
        self.runtime._active_task_id = None
        self.runtime._running_task_id = None
        self.runtime._background_tasks = {}
        self.runtime._reading_jobs = set()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_single_delete_preserves_money_rules_refs_and_cleans_model_copies(self):
        shown = self.store.screenshots(self.task_id)
        self.assertEqual({i['name'] for i in shown['screenshots']}, {'screen-one.png', 'screen-two.png'})
        result = self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png'])
        self.assertFalse(self.image.exists())
        self.assertFalse(self.derived.exists())
        self.assertFalse(self.crop.exists())
        self.assertTrue(self.other_image.exists())
        task = result['task']
        report = task['result']['platform_reports']['source']
        self.assertEqual(report['cart']['basket_total_minor'], 25999)
        self.assertEqual(report['offers'][0]['verification'], 'image_verified')
        self.assertEqual(report['offer_capture']['tabs'][0]['evidence_refs'], ['one'])
        self.assertTrue(report['evidence']['evidence_deleted'])
        self.assertIsNone(report['evidence']['screenshot_url'])
        self.assertIn('screen-one.png', task['evidence_deleted']['names'])
        exported = json.dumps(self.store.events(self.task_id))
        self.assertNotIn(self.url, exported)
        self.assertNotIn(str(self.image), (self.directory / 'input-call.json').read_text())
        self.assertNotIn(str(self.image), (self.directory / 'prompt-call.txt').read_text())
        self.assertTrue(self.directory.exists())
        self.assertEqual(self.store.screenshots(self.task_id)['screenshots'][0]['name'], 'screen-two.png')

    def test_batch_all_and_repeat_are_durable(self):
        result = self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png', 'screen-two.png'])
        self.assertIn('screen-two.png', result['deleted_names'])
        self.assertEqual(self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png'])['deleted_names'], [])
        (self.directory / 'input-three.webp').write_bytes(b'uploaded')
        self.runtime.delete_task_data(self.task_id, screenshots=True, all_images=True)
        self.store.close()
        self.store = Store(Path(self.temp.name) / 'data', Path(self.temp.name) / 'library')
        self.assertEqual(self.store.screenshots(self.task_id)['screenshots'], [])
        self.assertIn('input-three.webp', self.store.get_task(self.task_id)['evidence_deleted']['names'])

    def test_single_delete_does_not_remove_another_images_copies_or_inline_content(self):
        other_copy = self.directory / 'transport-other-0.jpg'
        other_copy.write_bytes(b'other-derived-pixels')
        (self.directory / 'input-other.json').write_text(json.dumps({'image_transforms': [
            {'source_path': str(self.other_image), 'derived_path': str(other_copy)}]}))
        selected_inline = 'data:image/png;base64,' + base64.b64encode(self.image.read_bytes()).decode()
        other_inline = 'data:image/png;base64,' + base64.b64encode(self.other_image.read_bytes()).decode()
        self.store.event(self.task_id, 'IMAGES', message='image: ' + str(self.image),
                         data={'selected': selected_inline, 'other': other_inline})
        self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png'])
        self.assertTrue(other_copy.exists())
        self.assertTrue(self.other_image.exists())
        event = next(e for e in self.store.events(self.task_id) if e['kind'] == 'IMAGES')
        self.assertEqual(event['data']['selected'], '[截图已删除]')
        self.assertEqual(event['data']['other'], other_inline)
        self.assertNotIn(str(self.image), event['message'])

    def test_unbound_old_copies_remain_visible_and_can_be_deleted(self):
        orphan = self.directory / 'transport-unbound-0.jpg'
        orphan.write_bytes(b'unknown old source')
        self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png', 'screen-two.png'])
        listed = self.store.screenshots(self.task_id)['screenshots']
        self.assertEqual([item['name'] for item in listed], [orphan.name])
        self.runtime.delete_task_data(self.task_id, screenshots=True, all_images=True)
        self.assertFalse(orphan.exists())

    def test_active_or_any_still_writing_worker_cannot_delete(self):
        self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT'})
        with self.assertRaisesRegex(RuntimeError, '先结束'):
            self.runtime.delete_task_data(self.task_id)
        self.store.update_task(self.task_id, {'status': 'CANCELLED'})
        for field, value in [('_running_task_id', self.task_id),
                             ('_background_tasks', {'future': {self.task_id}}),
                             ('_background_tasks', {'unscoped-diagnosis': set()}),
                             ('_reading_jobs', {(self.task_id, 'source', 'offers', 'one')})]:
            old = getattr(self.runtime, field)
            setattr(self.runtime, field, value)
            with self.assertRaisesRegex(RuntimeError, '稍后重试'):
                self.runtime.delete_task_data(self.task_id)
            setattr(self.runtime, field, old)
        self.assertTrue(self.image.exists())
        self.assertIsNotNone(self.store.get_task(self.task_id))

    def test_task_delete_removes_history_files_preferences_and_rejects_late_events(self):
        other = self.store.create_task({'text': 'keep'})
        guided_preferences.save(self.store.data_dir, {'task_id': self.task_id, 'items': ['private']})
        guided_preferences.save(self.store.data_dir, {'task_id': other['id'], 'items': ['keep']})
        result = self.runtime.delete_task_data(self.task_id)
        self.assertEqual(result, {'deleted_task_id': self.task_id})
        self.assertIsNone(self.store.get_task(self.task_id))
        self.assertFalse(self.directory.exists())
        self.store.event(self.task_id, 'LATE_MODEL_RESULT', data={'text': 'old-data'})
        self.assertEqual(self.store.events(self.task_id), [])
        self.assertEqual([r['task_id'] for r in guided_preferences.load(self.store.data_dir)], [other['id']])
        guided_preferences.record_later(self.store, self.task_id, 'source').join(timeout=2)
        self.assertEqual(len(guided_preferences.load(self.store.data_dir)), 1)
        with self.assertRaises(KeyError):
            self.store.update_task(self.task_id, {'result': {'old': True}})

    def test_foreign_paths_and_symlinks_are_rejected_without_side_effects(self):
        other = self.store.create_task({})
        for name in ('../screen-one.png', '/tmp/secret.png', other['id'] + '/screen-one.png', 'missing.png'):
            with self.assertRaises(ValueError):
                self.runtime.delete_task_data(self.task_id, screenshots=True, names=[name])
        outside = Path(self.temp.name) / 'outside.png'
        outside.write_bytes(b'keep')
        link = self.directory / 'linked.png'
        link.symlink_to(outside)
        with self.assertRaises(ValueError):
            self.runtime.delete_task_data(self.task_id, screenshots=True, all_images=True)
        with self.assertRaises(ValueError):
            self.runtime.delete_task_data(self.task_id)
        self.assertEqual(outside.read_bytes(), b'keep')
        self.assertTrue(self.image.exists())

    def handler(self, body):
        handler = _Handler.__new__(_Handler)
        handler.server = mock.Mock(store=self.store, runtime=self.runtime)
        handler._body = mock.Mock(return_value=body)
        handler._json = mock.Mock()
        return handler

    def test_api_contract_and_conflict_are_explicit(self):
        handler = self.handler({'names': ['screen-one.png']})
        handler._delete('', ['api', 'tasks', self.task_id, 'screenshots'])
        self.assertEqual(handler._json.call_args.args[0], 200)
        self.assertIn('deleted_names', handler._json.call_args.args[1])
        self.store.update_task(self.task_id, {'status': 'RUNNING'})
        with self.assertRaises(RequestError) as conflict:
            self.handler({})._delete('', ['api', 'tasks', self.task_id])
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(conflict.exception.error, 'deletion_conflict')
        for body in ({}, {'all': 'true'}, {'all': True, 'names': []}, {'all': True, 'task_id': 'other'}):
            with self.assertRaises(RequestError):
                self.handler(body)._delete('', ['api', 'tasks', self.task_id, 'screenshots'])

    def test_old_supplement_cannot_recreate_a_deleted_task_directory(self):
        self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT', 'manual_request': {'type': 'test'}})
        handler = self.handler({'action': 'continue', 'images': ['validated-by-fixture']})
        def parse_then_delete(_):
            self.store.update_task(self.task_id, {'status': 'CANCELLED'})
            self.runtime.delete_task_data(self.task_id)
            return {}, [{'type': 'image/png', 'data': b'late-pixels'}]
        with mock.patch('server._task_input', side_effect=parse_then_delete):
            with self.assertRaises(RequestError) as failure:
                handler._post_control(self.task_id)
        self.assertEqual(failure.exception.status, 404)
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.store.events(self.task_id), [])

    def test_rejected_supplement_cleans_only_the_new_upload(self):
        self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT', 'manual_request': {'type': 'test'}})
        handler = self.handler({'action': 'continue', 'images': ['validated-by-fixture']})
        with mock.patch('server._task_input', return_value=({}, [{'type': 'image/png', 'data': b'late-pixels'}])), \
                mock.patch.object(self.runtime, 'control', side_effect=RuntimeError('handoff changed')):
            with self.assertRaises(RequestError):
                handler._post_control(self.task_id)
        self.assertEqual(list(self.directory.glob('supplement-*')), [])
        self.assertTrue(self.image.exists())

    def test_saved_supplement_survives_a_later_platform_restore_error(self):
        self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT', 'manual_request': {'type': 'test'}})
        handler = self.handler({'action': 'continue', 'images': ['validated-by-fixture']})
        def accepted_then_failed(task_id, payload):
            self.store.update_task(task_id, {'status': 'PAUSED', 'context': {'user_supplements': [payload]}})
            raise RuntimeError('shopping app unavailable after accepting supplement')
        with mock.patch('server._task_input', return_value=({}, [{'type': 'image/png', 'data': b'accepted-pixels'}])), \
                mock.patch.object(self.runtime, 'control', side_effect=accepted_then_failed):
            with self.assertRaises(RequestError):
                handler._post_control(self.task_id)
        images = self.store.get_task(self.task_id)['context']['user_supplements'][0]['images']
        self.assertEqual(Path(images[0]['path']).read_bytes(), b'accepted-pixels')

    def test_old_manual_observation_cannot_recreate_just_deleted_screenshots(self):
        def clear_before_observe():
            self.runtime.delete_task_data(self.task_id, screenshots=True, all_images=True)
            return 'fixture'
        with mock.patch.object(self.runtime, '_serial', side_effect=clear_before_observe), \
                mock.patch.object(self.runtime, '_capture') as capture:
            with self.assertRaisesRegex(RuntimeError, '截图已清理'):
                self.runtime.observe(self.task_id)
            capture.assert_not_called()
        self.assertEqual(self.store.screenshots(self.task_id)['screenshots'], [])

    def test_old_supplement_is_expired_even_if_task_returns_to_same_handoff(self):
        self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT', 'manual_request': {'type': 'test'}})
        handler = self.handler({'action': 'continue', 'images': ['validated-by-fixture']})
        def clear_then_resume(_):
            self.store.update_task(self.task_id, {'status': 'PAUSED'})
            self.runtime.delete_task_data(self.task_id, screenshots=True, all_images=True)
            self.store.update_task(self.task_id, {'status': 'HUMAN_WAIT'})
            return {}, [{'type': 'image/png', 'data': b'late-pixels'}]
        with mock.patch('server._task_input', side_effect=clear_then_resume):
            with self.assertRaises(RequestError) as failure:
                handler._post_control(self.task_id)
        self.assertEqual(failure.exception.error, 'supplement_expired')
        self.assertEqual(list(self.directory.glob('supplement-*')), [])

    def test_partial_filesystem_failure_keeps_the_record_and_allows_retry(self):
        with mock.patch('task_cleanup.shutil.rmtree', side_effect=PermissionError('blocked')):
            with self.assertRaises(RequestError) as failure:
                self.handler({})._delete('', ['api', 'tasks', self.task_id])
        self.assertEqual(failure.exception.error, 'deletion_incomplete')
        self.assertIsNotNone(self.store.get_task(self.task_id))
        self.assertTrue(self.image.exists())
        self.runtime.delete_task_data(self.task_id)
        self.assertIsNone(self.store.get_task(self.task_id))

    def test_partial_screenshot_failure_records_success_and_retries_the_same_selection(self):
        original_unlink = Path.unlink
        def fail_second(path, *args, **kwargs):
            if path == self.other_image:
                raise PermissionError('second screenshot is busy')
            return original_unlink(path, *args, **kwargs)
        names = ['screen-one.png', 'screen-two.png']
        with mock.patch.object(Path, 'unlink', fail_second):
            with self.assertRaises(OSError):
                self.runtime.delete_task_data(self.task_id, screenshots=True, names=names)
        task = self.store.get_task(self.task_id)
        self.assertFalse(self.image.exists())
        self.assertTrue(self.other_image.exists())
        self.assertIn(self.image.name, task['evidence_deleted']['names'])
        self.assertNotIn(self.other_image.name, task['evidence_deleted']['names'])
        result = self.runtime.delete_task_data(self.task_id, screenshots=True, names=names)
        self.assertFalse(self.other_image.exists())
        self.assertEqual(result['task']['evidence_deleted']['pending'], [])

    def test_a_failed_derived_copy_is_retried_after_its_source_has_been_removed(self):
        original_unlink = Path.unlink
        def fail_copy(path, *args, **kwargs):
            if path == self.derived:
                raise PermissionError('copy is busy')
            return original_unlink(path, *args, **kwargs)
        with mock.patch.object(Path, 'unlink', fail_copy):
            with self.assertRaises(OSError):
                self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png'])
        self.assertFalse(self.image.exists())
        self.assertTrue(self.derived.exists())
        self.runtime.delete_task_data(self.task_id, screenshots=True, names=['screen-one.png'])
        self.assertFalse(self.derived.exists())

    def test_recoverable_failure_can_be_explicitly_cancelled(self):
        self.store.update_task(self.task_id, {'status': 'ERROR', 'manual_request': {'type': 'retry'}, 'error': 'failed'})
        result = self.runtime.control(self.task_id, {'action': 'cancel'})
        self.assertEqual(result['status'], 'CANCELLED')
        self.assertIsNone(result['manual_request'])
        self.runtime.engine.cancel.assert_called_once_with(self.task_id)

    def test_overlay_control_is_bound_to_displayed_task(self):
        runtime = mock.Mock()
        with mock.patch.object(mobile_host, '_host', {'runtime': runtime}), mock.patch.object(mobile_host, 'status', return_value='{}'):
            self.assertEqual(mobile_host.control_task(self.task_id, 'cancel'), '{}')
            runtime.control.assert_called_once_with(self.task_id, {'action': 'cancel'})
            with self.assertRaises(ValueError):
                mobile_host.control_task(self.task_id, 'pay')


if __name__ == '__main__':
    unittest.main()
