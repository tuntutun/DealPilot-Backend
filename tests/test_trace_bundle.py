"""Portable replay must survive source removal without making a model call."""
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
from store import Store
from trace_bundle import export_trace, open_trace, set_retained
from replay_role import prepare_replay, frozen_replay, main
from server import _Handler, RequestError


class TraceBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'data', self.root / 'library')
        self.task = self.store.create_task({'text': 'synthetic trace'})
        self.tid = self.task['id']
        self.rid = 'a' * 32
        self.directory = self.store.data_dir / 'tasks' / self.tid
        self.directory.mkdir(parents=True, exist_ok=True)
        self.image = self.directory / 'screen-one.png'
        self.image.write_bytes(b'synthetic-original-image')
        self.answer = {'status': 'SUCCESS', 'data': {'amount_minor': 25999, 'condition': '不可叠加'}}
        (self.directory / ('input-' + self.rid + '.json')).write_text(json.dumps(
            {'role': 'cart', 'input': {'evidence': str(self.image)}}))
        (self.directory / ('answer-' + self.rid + '.json')).write_text(json.dumps(self.answer))
        (self.directory / ('prompt-' + self.rid + '.txt')).write_text('Read ' + str(self.image))
        self.store.event(self.tid, 'ROLE_START', role='cart', data={
            'request_id': self.rid, 'original_images': [str(self.image)]})
        self.store.update_task(self.tid, {'status': 'COMPLETED'})

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def bundle(self):
        path = self.root / 'trace.zip'
        path.write_bytes(export_trace(self.store, self.tid))
        return path

    def test_relocation_preserves_original_bytes_and_existing_replay_contract(self):
        path = self.bundle()
        shutil.rmtree(self.directory)
        with open_trace(path) as source:
            payload, images = prepare_replay(source, self.tid, self.rid)
            self.assertEqual(Path(images[0]).read_bytes(), b'synthetic-original-image')
            self.assertEqual(payload['input']['evidence'], images[0])
            self.assertNotIn(str(self.directory), images[0])
            self.assertEqual(frozen_replay(source, self.tid, self.rid)['output'], self.answer)
            prompt = source.data_dir / 'tasks' / self.tid / ('prompt-' + self.rid + '.txt')
            self.assertEqual(prompt.read_text(), 'Read ' + images[0])
            self.assertTrue(source.manifest['requests'][0]['live_replay_ready'])
        self.assertFalse(Path(images[0]).exists())

    def test_default_cli_is_frozen_and_never_constructs_model_engine(self):
        path = self.bundle()
        with patch('agents.AgentEngine', side_effect=AssertionError('model invoked')), patch('sys.stdout', new_callable=io.StringIO) as out:
            main([self.tid, self.rid, '--trace', str(path)])
        result = json.loads(out.getvalue())
        self.assertEqual(result['model_calls'], 0)
        self.assertEqual(result['output'], self.answer)
        self.assertFalse((self.root / 'unexpected-data').exists())
        with self.assertRaises(SystemExit), patch('sys.stderr', new_callable=io.StringIO):
            main([self.tid, self.rid, '--trace', str(path), '--mode', 'live'])

    def test_missing_original_is_explicit_but_frozen_answer_still_available(self):
        self.image.unlink()
        path = self.bundle()
        with open_trace(path) as source:
            self.assertFalse(source.manifest['requests'][0]['live_replay_ready'])
            with self.assertRaises(ValueError):
                prepare_replay(source, self.tid, self.rid)
            self.assertEqual(frozen_replay(source, self.tid, self.rid)['output'], self.answer)

    def test_missing_or_ambiguous_answer_cannot_pass_as_frozen_result(self):
        answer = self.directory / ('answer-' + self.rid + '.json')
        answer.unlink()
        with self.assertRaises(ValueError):
            frozen_replay(self.store, self.tid, self.rid)
        answer.write_text('{}')
        (self.directory / ('output-' + self.rid + '.json')).write_text('{}')
        with self.assertRaises(ValueError):
            frozen_replay(self.store, self.tid, self.rid)
        with open_trace(self.bundle()) as source:
            self.assertFalse(source.manifest['requests'][0]['frozen_output'])

    def test_checksum_tampering_extra_files_and_traversal_are_rejected(self):
        path = self.bundle()
        with zipfile.ZipFile(path) as bundle:
            original = {n: bundle.read(n) for n in bundle.namelist()}
        for name, content in [('artifacts/screen-one.png', b'changed'), ('unlisted.txt', b'extra'), ('../escape', b'escape')]:
            with self.subTest(name=name):
                data = dict(original)
                data[name] = content
                with zipfile.ZipFile(path, 'w') as bundle:
                    for n, body in data.items():
                        bundle.writestr(n, body)
                with self.assertRaises(ValueError), open_trace(path):
                    self.fail('invalid trace accepted')
        self.assertFalse((self.root.parent / 'escape').exists())

    def test_busy_pending_and_symlink_exports_are_rejected(self):
        self.store.update_task(self.tid, {'status': 'RUNNING'})
        with self.assertRaises(ValueError):
            self.bundle()
        self.store.update_task(self.tid, {'status': 'PAUSED', 'context': {
            'guided_readings': {'source': {'offers': {'state': 'pending'}}}}})
        with self.assertRaises(ValueError):
            self.bundle()
        self.store.update_task(self.tid, {'status': 'COMPLETED', 'context': {}})
        with self.assertRaises(ValueError):
            export_trace(self.store, self.tid, SimpleNamespace(_condition=self.store._lock,
                         _background_tasks={'job': {self.tid}}))
        (self.directory / 'external.json').symlink_to(self.root / 'outside.json')
        with self.assertRaises(ValueError):
            self.bundle()

    def test_export_size_limit(self):
        with patch('trace_bundle.MAX_BYTES', 1), self.assertRaises(ValueError):
            self.bundle()

    def test_retention_survives_reopen_without_changing_age_and_explicit_delete_wins(self):
        from mobile_host import _prune_old_evidence
        from task_cleanup import delete_screenshots
        old = '2020-01-01T00:00:00+00:00'
        task = self.store.get_task(self.tid)
        task['updated_at'] = old
        with self.store._db:
            self.store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (json.dumps(task), self.tid))
        marked = set_retained(self.store, self.tid, True)
        self.assertEqual(marked['updated_at'], old)
        self.store.close()
        self.store = Store(self.root / 'data', self.root / 'library')
        self.assertEqual(_prune_old_evidence(self.store), 0)
        self.assertTrue(self.image.exists())
        delete_screenshots(self.store, self.tid, names=[self.image.name])
        self.assertFalse(self.image.exists())
        self.image.write_bytes(b'new synthetic image')
        set_retained(self.store, self.tid, False)
        task = self.store.get_task(self.tid)
        task['updated_at'] = old
        with self.store._db:
            self.store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (json.dumps(task), self.tid))
        self.assertEqual(_prune_old_evidence(self.store), 1)

    def handler(self, body):
        handler = _Handler.__new__(_Handler)
        handler.server = SimpleNamespace(store=self.store, runtime=None)
        handler._body = Mock(return_value=body)
        handler._json = Mock()
        handler._send = Mock()
        return handler

    def test_http_retention_and_trace_contract(self):
        handler = self.handler({'retained': True})
        handler._post('', ['api', 'tasks', self.tid, 'evidence-retention'])
        self.assertTrue(handler._json.call_args.args[1]['evidence_retention']['retained'])
        handler._get_task_resource(['api', 'tasks', self.tid, 'trace'], {})
        self.assertEqual(handler._send.call_args.args[2], 'application/zip')
        with zipfile.ZipFile(io.BytesIO(handler._send.call_args.args[1])) as bundle:
            self.assertIn('artifacts/screen-one.png', bundle.namelist())
        for body in ({}, {'retained': 'true'}, {'retained': True, 'extra': 1}):
            with self.assertRaises(RequestError) as error:
                self.handler(body)._post('', ['api', 'tasks', self.tid, 'evidence-retention'])
            self.assertEqual(error.exception.status, 400)
        self.store.update_task(self.tid, {'status': 'RUNNING'})
        with self.assertRaises(RequestError) as error:
            handler._get_task_resource(['api', 'tasks', self.tid, 'trace'], {})
        self.assertEqual(error.exception.status, 409)
