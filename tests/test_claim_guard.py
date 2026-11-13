"""A claim that failed (even via a vanished toast) is not clicked again."""
import os
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Backend'))
sys.path.insert(0, str(ROOT / 'kernel/DealPilot-Algorithm'))
sys.path.insert(0, str(ROOT / 'app/src/main/python'))
os.environ['DEALPILOT_ALGORITHM_DIR'] = str(ROOT / 'kernel/DealPilot-Algorithm')
from runtime import Runtime
from mobile_host import mobile_runtime_type, claim_identity


def observation(oid, transient=(), epoch='e1'):
    return {'observation_id': oid, 'task_id': 't', 'package': 'com.taobao.taobao', 'width': 1000, 'height': 2000,
            'targets': [], 'screenshot_path': '/tmp/fixture.png', 'input_allowed': True,
            'native_state': {'observerEpoch': epoch, 'transientTexts': list(transient)}}


def claim_page():
    claim = {'label': '开心收下', 'bounds': [400, 1200, 600, 1300], 'x': 500, 'y': 1250}
    return {'platform': 'TAOBAO_FAMILY', 'page_type': 'UNKNOWN', 'page_loaded': True,
            'overlays': [{'type': 'PROMOTION_CLAIM', 'blocking': True}], 'landmarks': [claim],
            'promotion_claim': claim, 'promotion_identity': ['10元', '无门槛红包'],
            'evidence_source': 'pc_promotional_overlay'}


class ClaimGuardTests(unittest.TestCase):
    def setUp(self):
        cls = mobile_runtime_type(Runtime, Mock())
        self.runtime = cls.__new__(cls)
        self.runtime.store = Mock()
        self.runtime._save = Mock()
        self.runtime.execution_profile = 'pc_fused_v1'
        self.runtime.text_reader = Mock()
        self.runtime.text_reader.read.return_value = {}
        self.runtime._fast_page = Mock(return_value={})
        self.context = {'runtime': {'side': 'SOURCE', 'stage': 'detail_offer'},
                        'source_selected_candidate': {'id': 'c1'}}

    def test_vanished_toast_counts_as_claim_failure_once(self):
        toast = {'seq': 3, 'ageMs': 400, 'source': 'toast', 'text': '来晚了，红包已领完'}
        first = observation('o1', [toast])
        self.assertIn('领完', self.runtime._promotion_failure(first))
        self.assertIsNone(self.runtime._promotion_failure(observation('o2', [toast])))

    def test_unrelated_or_successful_toast_is_not_failure(self):
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [{'seq': 1, 'text': '领取成功'}])))

    def test_new_observer_epoch_reads_its_own_sequence(self):
        self.runtime._promotion_failure(observation('o1', [{'seq': 5, 'text': '稍后再试'}]))
        self.assertIsNotNone(self.runtime._promotion_failure(observation('o2', [{'seq': 1, 'text': '已抢光'}], epoch='e2')))

    def test_failed_entry_is_not_offered_again_in_a_later_stage(self):
        page = claim_page()
        first = self.runtime._local_operation('t', self.context, observation('o1'), page, {'navigation_intent': 'HANDLE_POPUP'})
        self.assertEqual(first['action']['native_intent'], 'CLAIM_PROMOTION')
        self.runtime._skip_promotion_claim('t', self.context, 1, observation('o2'), '领取结果未确认')
        self.assertEqual(len(self.context['skipped_promotion_identities']), 1)

        self.context['runtime']['stage'] = 'cart'
        later = self.runtime._local_operation('t', self.context, observation('o3'), claim_page(), {'navigation_intent': 'HANDLE_POPUP'})
        self.assertNotEqual(((later or {}).get('action') or {}).get('native_intent'), 'CLAIM_PROMOTION')
        self.assertIn(self.runtime._promotion_scope(self.context), self.context['skipped_promotion_scopes'])

    def test_a_different_packet_is_still_claimable(self):
        self.context['skipped_promotion_identities'] = [claim_identity(observation('o'), claim_page(),
            {'native_intent': 'CLAIM_PROMOTION'})]
        other = claim_page()
        other['promotion_identity'] = ['5元', '品类券']
        result = self.runtime._local_operation('t', self.context, observation('o1'), other, {'navigation_intent': 'HANDLE_POPUP'})
        self.assertEqual(result['action']['native_intent'], 'CLAIM_PROMOTION')


if __name__ == '__main__':
    unittest.main()
