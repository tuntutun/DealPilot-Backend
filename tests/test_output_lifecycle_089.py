"""Optional output work cannot gate shopping or hide a saved platform report."""
import copy
import unittest
from unittest.mock import patch

import test_offer_interpretation as original
import guided_interpretation as jobs


class LifecycleTests(unittest.TestCase):
    setUp = original.BackgroundTests.setUp
    tearDown = original.BackgroundTests.tearDown
    flush = original.BackgroundTests.flush

    def test_finished_source_can_be_explained_while_target_is_running(self):
        for status in ('QUEUED', 'RUNNING', 'HUMAN_WAIT'):
            with self.subTest(status=status):
                self.store.task['status'] = status
                self.store.task['context'].update(runtime={'side': 'TARGET'}, guided={'step': 'search'})
                self.store.task['context'].pop('offer_interpretations', None)
                self.store.task['result'] = None
                jobs.resume(self.runtime, 't')
                self.assertEqual(len(self.queued), 1)
                self.flush()
                task = self.store.task
                self.assertEqual(task['status'], status)
                self.assertEqual(task['context']['guided']['step'], 'search')
                self.assertEqual(task['context']['platform_reports']['source']['interpretation']['state'], 'ready')
                self.assertIsNone(task['result'])

    def test_paused_cancelled_archived_do_not_launch_output(self):
        for status in ('PAUSED', 'CANCELLED'):
            self.store.task['status'] = status
            jobs.resume(self.runtime, 't')
        self.store.task['status'] = 'COMPLETED'
        self.store.task['archived_at'] = '2026-12-01'
        jobs.resume(self.runtime, 't')
        self.assertEqual(self.queued, [])

    def test_scheduling_failure_is_terminal_output_fallback_only(self):
        def fail(*args, **kwargs):
            raise RuntimeError('executor stopped')
        self.runtime._submit_background = fail
        before = copy.deepcopy(self.store.task['context']['platform_reports']['source']['cart'])
        jobs.resume(self.runtime, 't')
        self.assertEqual(self.store.task['status'], 'COMPLETED')
        self.assertEqual(self.runtime._interpretation_jobs, set())
        report = self.store.task['result']['platform_reports']['source']
        self.assertEqual(report['cart'], before)
        self.assertEqual(report['interpretation']['state'], 'fallback')
        jobs.resume(self.runtime, 't')
        self.engine.call.assert_not_called()

    def test_projection_failure_preserves_raw_report(self):
        context = self.store.task['context']
        report = context['platform_reports']['source']
        before = copy.deepcopy(report)
        with patch.object(jobs.output, 'build', side_effect=ValueError('bad optional output')):
            jobs.project(context)
            jobs.resume(self.runtime, 't')
        self.assertEqual(report, before)
        self.assertEqual(self.store.task['status'], 'COMPLETED')
        self.assertEqual(self.queued, [])

    def test_late_unreadable_fingerprint_releases_job_without_overwriting_report(self):
        jobs.resume(self.runtime, 't')
        before = copy.deepcopy(self.store.task)
        with patch.object(jobs.output, 'fingerprint', side_effect=ValueError('late malformed data')):
            self.flush()
        self.assertEqual(self.runtime._interpretation_jobs, set())
        self.assertEqual(self.store.task, before)
        self.engine.call.assert_not_called()
        # Once readable, the previously attempted output falls back without a
        # second model call. The raw report and completed status remain intact.
        jobs.resume(self.runtime, 't')
        self.assertEqual(self.queued, [])
        self.assertEqual(self.store.task['status'], 'COMPLETED')
        self.assertEqual(self.store.task['context']['offer_interpretations']['source']['result']['state'], 'fallback')

    def test_mid_call_fingerprint_error_discards_late_answer_and_releases_job(self):
        jobs.resume(self.runtime, 't')
        before = copy.deepcopy(self.store.task)
        real_fingerprint = jobs.output.fingerprint
        with patch.object(jobs.output, 'fingerprint', side_effect=real_fingerprint) as fingerprint:
            def delayed_bad_data(*args, **kwargs):
                fingerprint.side_effect = ValueError('changed invalid report')
                return {'data': original.answer(args[2])}
            self.engine.call.side_effect = delayed_bad_data
            self.flush()
        self.assertEqual(self.runtime._interpretation_jobs, set())
        self.assertEqual(self.store.task, before)

    def test_logging_failure_does_not_escape_optional_output_paths(self):
        with patch.object(self.store, 'event', side_effect=OSError('log unavailable')):
            with patch.object(jobs.output, 'build', side_effect=ValueError('bad optional output')):
                jobs.resume(self.runtime, 't')
            jobs.resume(self.runtime, 't')
            self.engine.call.side_effect = TimeoutError('model timeout')
            self.flush()
        self.assertEqual(self.runtime._interpretation_jobs, set())
        self.assertEqual(self.store.task['status'], 'COMPLETED')
        self.assertEqual(self.store.task['context']['offer_interpretations']['source']['result']['state'], 'fallback')

    def test_publish_or_fallback_failure_always_releases_job(self):
        for target in ('publish', 'fallback'):
            with self.subTest(target=target):
                self.store.task['context'].pop('offer_interpretations', None)
                jobs.resume(self.runtime, 't')
                before = copy.deepcopy(self.store.task)
                module = jobs if target == 'publish' else jobs.output
                with patch.object(module, target, side_effect=OSError('optional output failed')), \
                        patch.object(self.store, 'event', side_effect=OSError('log also failed')):
                    self.flush()
                self.assertEqual(self.runtime._interpretation_jobs, set())
                self.assertEqual(self.store.task, before)


class RealFinishTests(unittest.TestCase):
    def test_output_preparation_error_cannot_prevent_platform_completion(self):
        import test_comparison_completion as completion
        harness = completion.ComparisonCompletionTests()
        harness.setUp()
        try:
            harness.engine.supports_offer_interpretation = True
            context = harness.make_task(side='SOURCE')
            with patch.object(jobs.output, 'build', side_effect=ValueError('bad optional output')):
                done = harness.finish(context)
            self.assertEqual(done['status'], 'COMPLETED')
            self.assertEqual(harness.runtime._device_status['owner'], 'NONE')
            report = done['result']['platform_reports']['source']
            self.assertEqual(report['purchase']['baseline']['amount_minor'], 23900)
            self.assertNotIn('interpretation', report)
            self.assertFalse(done['context']['guided']['cart_observing'])
            self.assertEqual(harness.bridge.operations, [])
        finally:
            harness.tearDown()
