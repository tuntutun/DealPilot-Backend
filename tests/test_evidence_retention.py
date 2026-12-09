"""Retention may remove old completed evidence, never an active reader's input."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/src/main/python'), str(ROOT / 'kernel/DealPilot-Backend'),
                str(ROOT / 'kernel/DealPilot-Algorithm')]
import mobile_host
from store import Store

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc).timestamp()
OLD = '2026-11-20T00:00:00+00:00'


class EvidenceRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.temp.name) / 'data', Path(self.temp.name) / 'library')
        self.runtime = SimpleNamespace(_condition=threading.RLock(), _active_task_id=None,
                                       _running_task_id=None, _queue=[], _archiving=set(),
                                       _background_tasks={}, _reading_jobs=set(), _interpretation_jobs=set())

    def tearDown(self):
        self.store._db.close()
        self.store._library.close()
        self.temp.cleanup()

    def save(self, task):
        with self.store._lock, self.store._db:
            self.store._db.execute('UPDATE tasks SET data_json=? WHERE id=?', (json.dumps(task), task['id']))

    def task(self, status='COMPLETED', context=None, stamp=OLD, names=('screen-o.png',)):
        task = self.store.create_task({'text': 'test'})
        task.update(status=status, updated_at=stamp, context=context or {},
                    result={'amount_minor': 699800, 'offers': ['已减500元']})
        self.save(task)
        directory = self.store.data_dir / 'tasks' / task['id']
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            (directory / name).write_bytes(b'local synthetic image')
        return task, directory

    def prune(self):
        return mobile_host._prune_old_evidence(self.store, now=NOW, runtime=self.runtime)

    def test_old_terminal_images_all_formats_expire_without_reordering_task_or_deleting_results(self):
        names = ['screen-o.png', 'search-term-1.jpg', 'a.jpeg', 'b.webp', 'c.PNG', 'd.JPEG', 'e.WEBP']
        task, directory = self.task('ERROR', names=names)
        (directory / 'result.json').write_text('{}')
        self.assertEqual(self.prune(), len(names))
        after = self.store.get_task(task['id'])
        self.assertEqual(after['updated_at'], OLD)
        self.assertEqual(after['revision'], task['revision'] + 1)
        self.assertEqual(after['result'], task['result'])
        self.assertEqual(after['evidence_expired']['names'], sorted(names))
        self.assertEqual([p.name for p in directory.iterdir()], ['result.json'])
        self.assertIsNone(mobile_host._recent_task_id(self.store, now=NOW))
        self.assertEqual(self.prune(), 0)

    def test_new_and_unfinished_tasks_are_never_pruned(self):
        for status in ['QUEUED', 'RUNNING', 'HUMAN_WAIT', 'PAUSED']:
            self.task(status)
        self.task(stamp='2026-12-01T00:00:00+00:00')
        self.assertEqual(self.prune(), 0)

    def test_persisted_readers_are_protected_before_startup_registration(self):
        for context in [
            {'guided_readings': {'source': {'offers': {'state': 'pending', 'ref': 'o'}}}},
            {'offer_interpretations': {'source': {'result': {'state': 'pending'}}}},
        ]:
            task, directory = self.task(context=context)
            self.assertEqual(self.prune(), 0)
            self.assertTrue((directory / 'screen-o.png').exists())
        self.assertEqual(mobile_host._prune_old_evidence(self.store, now=NOW), 0)

    def test_registered_background_and_execution_work_are_protected(self):
        task, directory = self.task()
        task_id = task['id']
        for field, value in [('_active_task_id', task_id), ('_running_task_id', task_id),
                             ('_queue', [task_id]), ('_archiving', {task_id}),
                             ('_background_tasks', {'job': {task_id}}), ('_background_tasks', {'job': set()}),
                             ('_reading_jobs', {(task_id, 'source', 'offers', 'o')}),
                             ('_interpretation_jobs', {(task_id, 'source', 'hash')})]:
            old = getattr(self.runtime, field)
            with self.subTest(field=field):
                setattr(self.runtime, field, value)
                self.assertEqual(self.prune(), 0)
                self.assertTrue((directory / 'screen-o.png').exists())
            setattr(self.runtime, field, old)
        self.assertEqual(self.prune(), 1)

    def test_live_state_is_reread_instead_of_trusting_list_snapshot(self):
        task, directory = self.task()
        stale = copy.deepcopy(task)
        def resumed(**kwargs):
            self.store.update_task(task['id'], {'status': 'RUNNING'})
            return [stale]
        with patch.object(self.store, 'list_tasks', side_effect=resumed):
            self.assertEqual(self.prune(), 0)
        self.assertTrue((directory / 'screen-o.png').exists())

    def test_background_reader_registered_while_cleanup_waits_keeps_its_input(self):
        task, directory = self.task()
        listed = threading.Event()
        original = self.store.list_tasks
        def notify(**kwargs):
            tasks = original(**kwargs)
            listed.set()
            return tasks
        result = []
        with patch.object(self.store, 'list_tasks', side_effect=notify), self.runtime._condition:
            worker = threading.Thread(target=lambda: result.append(self.prune()))
            worker.start()
            self.assertTrue(listed.wait(2))
            self.runtime._background_tasks['reader'] = {task['id']}
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, [0])
        self.assertTrue((directory / 'screen-o.png').exists())

    def test_partial_file_failure_is_retryable_and_only_deleted_names_are_marked(self):
        task, directory = self.task(names=('good.png', 'busy.jpg'))
        unlink = Path.unlink
        def busy(path, *args, **kwargs):
            if path.name == 'busy.jpg':
                raise PermissionError('synthetic busy image')
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', busy):
            self.assertEqual(self.prune(), 1)
        after = self.store.get_task(task['id'])
        self.assertEqual(after['evidence_expired']['names'], ['good.png'])
        self.assertTrue((directory / 'busy.jpg').exists())
        self.assertEqual(after['updated_at'], OLD)
        self.assertEqual(self.prune(), 1)
        self.assertEqual(self.store.get_task(task['id'])['evidence_expired']['names'], ['busy.jpg', 'good.png'])

    def test_diagnostic_failure_does_not_undo_expired_marker_or_stop_cleanup(self):
        task, directory = self.task()
        another, _ = self.task()
        with patch.object(self.store, '_insert_event', side_effect=RuntimeError('diagnostic unavailable')):
            self.assertEqual(self.prune(), 2)
        for task_id in [task['id'], another['id']]:
            after = self.store.get_task(task_id)
            self.assertEqual(after['evidence_expired']['names'], ['screen-o.png'])
            self.assertEqual(after['updated_at'], OLD)
        self.assertFalse((directory / 'screen-o.png').exists())

    def test_symlinked_files_and_task_directory_never_delete_external_images(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        target = outside / 'keep.png'
        target.write_bytes(b'keep')
        task, directory = self.task(names=())
        (directory / 'linked.png').symlink_to(target)
        self.assertEqual(self.prune(), 0)
        (directory / 'linked.png').unlink()
        directory.rmdir()
        directory.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.prune(), 0)
        self.assertTrue(target.exists())


if __name__ == '__main__':
    unittest.main()
