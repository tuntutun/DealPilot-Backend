"""A claim that failed (even via a vanished toast) is not clicked again."""
import os
import sys
import time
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
import mobile_host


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

    def claim_sent(self, ago_ms=1000, identity='packet-a'):
        self.runtime._claim_sent['t'] = {'identity': identity, 'at_ms': time.time() * 1000 - ago_ms}

    def test_vanished_toast_counts_as_claim_failure_once(self):
        self.claim_sent()
        toast = {'seq': 3, 'ageMs': 400, 'source': 'toast', 'text': '来晚了，红包已领完'}
        first = observation('o1', [toast])
        self.assertIn('领完', self.runtime._promotion_failure(first))
        self.assertIsNone(self.runtime._promotion_failure(observation('o2', [toast])))

    def test_unrelated_or_successful_toast_is_not_failure(self):
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [{'seq': 1, 'text': '领取成功'}])))

    def test_new_observer_epoch_reads_its_own_sequence(self):
        self.claim_sent()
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


    def test_failure_toast_without_a_recent_claim_is_not_a_claim_failure(self):
        # An ordinary navigation toast must not disable the user's claims.
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [{'seq': 1, 'source': 'toast', 'text': '网络异常，请稍后再试'}])))
        self.claim_sent(ago_ms=mobile_host.CLAIM_FEEDBACK_WINDOW_MS + 5000)
        self.assertIsNone(self.runtime._promotion_failure(observation('o2', [{'seq': 2, 'source': 'toast', 'text': '网络异常，请稍后再试'}])))

    def test_feedback_shown_before_the_claim_was_sent_is_ignored(self):
        self.claim_sent(ago_ms=1000)
        old = {'seq': 1, 'ageMs': 5000, 'source': 'toast', 'text': '来晚了，红包已领完'}
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [old])))

    def test_success_popup_mentioning_expiry_is_not_a_failure(self):
        self.claim_sent()
        popup = {'seq': 1, 'ageMs': 200, 'source': 'window', 'text': '领取成功 优惠券3天后过期'}
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [popup])))

    def test_shop_window_text_must_be_about_the_claim(self):
        self.claim_sent()
        banner = {'seq': 1, 'ageMs': 200, 'source': 'window', 'text': '会员资格今日过期'}
        self.assertIsNone(self.runtime._promotion_failure(observation('o1', [banner])))
        failed = {'seq': 2, 'ageMs': 100, 'source': 'window', 'text': '红包已失效'}
        self.assertIsNotNone(self.runtime._promotion_failure(observation('o2', [failed])))

    def test_skip_records_the_claim_just_sent_not_a_stale_one(self):
        self.runtime._claim_attempts['t'] = {'identity': 'stale', 'at_ms': time.time() * 1000 - 600000}
        self.claim_sent(identity='packet-now')
        self.runtime._skip_promotion_claim('t', self.context, 1, observation('o1'), 'x')
        self.assertEqual(self.context['skipped_promotion_identities'], ['packet-now'])
        context = {'runtime': {'side': 'SOURCE', 'stage': 'cart'}, 'source_selected_candidate': {'id': 'c1'}}
        self.runtime._claim_attempts['t'] = {'identity': 'stale', 'at_ms': time.time() * 1000 - 600000}
        self.runtime._skip_promotion_claim('t', context, 1, observation('o2'), 'x')
        self.assertNotIn('stale', context.get('skipped_promotion_identities', []))

    def test_visible_success_confirms_claim_even_if_button_remains(self):
        self.claim_sent()
        self.runtime.text_reader.read.return_value = {'records': [{'text': '领取成功'}, {'text': '领取'}]}
        self.assertTrue(self.runtime._promotion_received(observation('after')))
        self.assertIsNone(self.runtime._promotion_failure(observation('after')))
        self.runtime._record_promotion_received('t', self.context, 1)
        self.assertEqual(self.context['received_promotion_identities'], ['packet-a'])
        self.assertNotIn('skipped_promotion_scopes', self.context)

    def test_success_toast_must_follow_current_claim(self):
        self.claim_sent(ago_ms=1000)
        old = {'seq': 1, 'ageMs': 5000, 'source': 'toast', 'text': '领取成功'}
        fresh = {**old, 'seq': 2, 'ageMs': 200}
        self.assertFalse(self.runtime._promotion_received(observation('old', [old])))
        self.assertTrue(self.runtime._promotion_received(observation('new', [fresh])))

    def test_already_visible_success_is_not_receipt_for_next_coupon(self):
        self.claim_sent()
        self.runtime._claim_sent['t']['success_was_visible'] = True
        self.runtime.text_reader.read.return_value = {'records': [{'text': '领取成功'}]}
        self.assertFalse(self.runtime._promotion_received(observation('after')))


if __name__ == '__main__':
    unittest.main()
