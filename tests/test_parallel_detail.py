import threading
import unittest
from unittest import mock
from mobile_host import MobileModelEngine, mobile_runtime_type

class ParallelDetailTests(unittest.TestCase):
    def test_readers_overlap_and_keep_uncertainty(self):
        barrier = threading.Barrier(2, timeout=2)
        engine = object.__new__(MobileModelEngine)
        page = dict(platform='TAOBAO_FAMILY', page_type='PRODUCT_DETAIL', page_loaded=True)
        def read(role, task_id, data, images, cancelled):
            barrier.wait()
            if data['_parallel_section'] == 'identity':
                return dict(status='SUCCESS', summary='商品', data=dict(page=page, details={}, identity_bounds=[]), evidence_refs=['frame'], missing_fields=[], conflicts=[])
            return dict(status='PARTIAL', summary='优惠待核实', data=dict(page=page, discount={}, footer_bounds=[]), evidence_refs=['frame'], missing_fields=['terms'], conflicts=[])
        source = dict(subtask='DETAIL_OFFER_ENTRY')
        with mock.patch.object(engine, '_call_single', side_effect=read):
            result = engine.call('page_info', 'task', source, ['image'])
        self.assertEqual(result['status'], 'PARTIAL')
        self.assertEqual(result['missing_fields'], ['terms'])
        self.assertEqual(result['evidence_refs'], ['frame'])
        self.assertIn('discount', result['data'])
        self.assertEqual(result['_section_findings']['discount']['missing_fields'], ['terms'])
        self.assertEqual(result['_section_findings']['identity']['missing_fields'], [])
        self.assertNotIn('_parallel_section', source)

    def test_offer_exit_uses_back_without_rule_link_coordinates(self):
        class Base:
            def _local_operation(self, *args):
                return {'action': {'type': 'tap', 'native_intent': 'CLOSE_PANEL', 'x': 1231, 'y': 2463}}
        runtime = mobile_runtime_type(Base, None)()
        result = runtime._local_operation('task', {}, {}, {'page_type': 'OFFER_PANEL'}, {'navigation_intent': 'CLOSE_OFFERS'})
        self.assertEqual(result['action']['type'], 'back')
        self.assertNotIn('x', result['action'])

    def test_offer_exit_prefers_current_panel_close(self):
        class Base:
            def _local_operation(self, *args):
                return {'action': {'type': 'back', 'native_intent': 'CLOSE_PANEL'}}
        runtime = mobile_runtime_type(Base, None)()
        page = {'page_type': 'OFFER_PANEL', 'landmarks': [{'label': '关闭优惠面板', 'x': 1198, 'y': 587}]}
        result = runtime._local_operation('task', {}, {}, page, {'navigation_intent': 'CLOSE_OFFERS'})
        self.assertEqual(result['action']['type'], 'tap')
        self.assertEqual((result['action']['x'], result['action']['y']), (1198, 587))

    def test_verified_native_close_is_not_replaced_with_back(self):
        class Base:
            def _local_operation(self, *args):
                return {'action': {'type': 'tap', 'native_intent': 'CLOSE_PANEL',
                                   'target_id': 'close', 'x': 1198, 'y': 587}}
        runtime = mobile_runtime_type(Base, None)()
        observation = {'targets': [{'id': 'close', 'text': '关闭'}]}
        result = runtime._local_operation('task', {}, observation, {'page_type': 'OFFER_PANEL'}, {'navigation_intent': 'CLOSE_OFFERS'})
        self.assertEqual(result['action']['type'], 'tap')
        self.assertEqual(result['action']['target_id'], 'close')
