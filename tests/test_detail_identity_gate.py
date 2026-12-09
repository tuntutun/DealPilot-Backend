"""Detail browsing must not demand a selected SKU or a cart quote."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock
from dealpilot_algorithm.fused_workflow import FusedWorkflow
from dealpilot_algorithm.roles import schema_for, guidance_for


class DetailIdentityGateTests(unittest.TestCase):
    def run_detail(self, review):
        runtime = FusedWorkflow()
        runtime.execution_profile = 'pc_fused_v1'
        runtime.store = Mock()
        runtime._save = Mock()
        runtime._record_page = Mock()
        runtime._learn_info_regions = Mock()
        runtime._human = Mock(side_effect=RuntimeError('handoff'))
        runtime._call = Mock(return_value=copy.deepcopy(review))
        response = {'status': 'PARTIAL', 'summary': '未选规格', 'conflicts': ['列表512G/1TB参数不同'],
                    'missing_fields': ['SKU', 'cart total'], 'evidence_refs': ['detail'],
                    '_section_findings': {'identity': {'status': 'PARTIAL', 'conflicts': ['列表512G/1TB参数不同']},
                        'discount': {'status': 'PARTIAL', 'conflicts': [], 'missing_fields': ['panel terms']}},
                    'data': {'page': {'page_type': 'PRODUCT_DETAIL', 'page_loaded': True, 'platform': 'TAOBAO_FAMILY', 'overlays': []},
                             'details': {'product_title': 'MacBook Pro 多规格', 'shop': None, 'configuration': [], 'identity_supported': False},
                             'discount': {'need_open_panel': True, 'panel_x': 800, 'panel_y': 900, 'return_required': False, 'offers': []}}}
        runtime._info = Mock(return_value=response)
        context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'source_platform': 'TAOBAO_FAMILY'}
        observation = {'observation_id': 'detail', 'width': 1280, 'height': 2772}
        return runtime, context, observation

    def test_observed_missing_sku_review_no_longer_blocks_reading_offers(self):
        # Same failure shape captured on 0.5.24: PARTIAL/INSUFFICIENT with
        # blocking=true and a conflict which only concerns unselected SKUs.
        review = {'status': 'PARTIAL', 'summary': '未选规格', 'conflicts': ['列表512G与参数1TB无法核实'],
                  'missing_fields': ['selected SKU', 'cart total'], 'data': {'verdict': 'INSUFFICIENT',
                  'target_identity_supported': False, 'blocking': True, 'issues': ['多规格商品']}}
        runtime, context, obs = self.run_detail(review)
        runtime._read_detail('t', context, 1, obs, {'id': 'selected'})
        runtime._human.assert_not_called()
        self.assertFalse(context['source_detail']['identity_supported'])
        self.assertEqual(context['source_detail_review']['missing_fields'], ['selected SKU', 'cart total'])
        self.assertEqual(context['source_detail_offers']['conflicts'], [])
        self.assertTrue(runtime._offer_read_usable(context['source_detail_offers']))
        self.assertNotIn('identity_confirmation', context['source_detail_offer_progress'])

    def test_explicitly_opened_wrong_listing_remains_blocked(self):
        review = {'status': 'SUCCESS', 'conflicts': ['所选Apple MacBook；本图Lenovo ThinkPad'],
                  'data': {'verdict': 'CONFLICT', 'target_identity_supported': False, 'blocking': True}}
        runtime, context, obs = self.run_detail(review)
        with self.assertRaisesRegex(RuntimeError, 'handoff'):
            runtime._read_detail('t', context, 1, obs, {'id': 'selected'})
        self.assertIn('不符', runtime._human.call_args.args[4])
        self.assertEqual(context['source_detail_offer_progress']['identity_confirmation'], 'PENDING_HUMAN')

    def test_detail_contract_does_not_request_cart_fields(self):
        detail = schema_for('evidence_reviewer', 'verify_opened_detail_identity')['properties']['data']['properties']
        cart = schema_for('evidence_reviewer', 'verify_cart_quote')['properties']['data']['properties']
        self.assertEqual(set(detail), {'verdict', 'target_identity_supported', 'issues', 'blocking'})
        self.assertIn('total_supported', cart)
        self.assertIn('quantity_supported', cart)
        self.assertIn('仅核查', guidance_for('evidence_reviewer', 'verify_opened_detail_identity'))

    def test_resume_old_handoff_rechecks_under_new_scope_without_faking_user_confirmation(self):
        runtime = FusedWorkflow()
        progress = {'stage': 'ENTRY_READ', 'identity_confirmation': 'PENDING_HUMAN', 'notes_before_handoff': 0}
        context = {'runtime': {'side': 'SOURCE'}, 'human_notes': [], 'source_detail_review': {'data': {'verdict': 'INSUFFICIENT'}}}
        self.assertEqual(runtime._resolve_identity_handoff('t', context, 1, progress), {})
        self.assertNotIn('human_confirmation', context['source_detail_review'])

    def test_existing_0524_detail_task_can_resume_on_updated_scope(self):
        import tempfile
        from store import Store
        from mobile_host import MobileModelEngine
        from experiments import digest
        class Bridge:
            def request(self, method, payload):
                return json.dumps({'ok': True, 'configured': True, 'model': 'fixture'})
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'data', Path(directory) / 'library')
            self.addCleanup(store.close)
            manifest = json.loads((root / 'kernel/manifest.json').read_text())
            engine = MobileModelEngine(store, root / 'kernel/DealPilot-Algorithm', manifest, Bridge())
            task = store.create_task({'text': 'MacBook', 'quantity': 1})
            engine.pin(task['id'])
            saved_path = engine._pins.path(task['id'])
            saved = json.loads(saved_path.read_text())
            saved['algorithm'].update(sha256='old', git_commit='4aab27ac564e7f76c0ecb7605661d977567239f3')
            saved['snapshot_sha256'] = digest({k: v for k, v in saved.items() if k != 'snapshot_sha256'})
            saved_path.write_text(json.dumps(saved))
            store.update_task(task['id'], {'status': 'HUMAN_WAIT', 'context': {
                'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'}, 'source_selected_candidate': {'id': 'chosen'}}})
            continued = engine.continue_demand_handoff(task['id'])
            self.assertEqual(continued['algorithm']['sha256'], engine._pins.algorithm_hash)
            self.assertEqual(store.get_task(task['id'])['context']['source_selected_candidate']['id'], 'chosen')
