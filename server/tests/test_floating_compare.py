import base64
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'kernel/DealPilot-Algorithm')]
from dealpilot_server.floating_compare import CompareSession  # noqa: E402


class CompareTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 0
        self.clock = lambda: self.now
        self.ark = Mock()
        self.session = CompareSession(self.ark, tmp.name, self.clock, self.clock)
        self.tag = dict(protocol=2, task='a'*32, revision=0)
        self.start = dict(self.tag, source='tb', target='jd', installed=True, enabled=True)
        image = io.BytesIO()
        Image.new('RGB', (45, 55), (15, 156, 144)).save(image, format='JPEG')
        self.encoded = base64.b64encode(image.getvalue()).decode()
        self.product = dict(name='运动鞋', item='X201', shop='品牌自营', specs=['黑色', '42'], qty=2,
                            unit='双', reason='原选黑色42码', modelKnown=True, origin='selected', query='X201跑鞋')
        self.pick = dict(id=1, match='same', evidence='同款号，尺码表对应', reason='配色一致')

    def begin(self, **params):
        return self.session.call('start_compare', dict(self.start, **params))

    def vision(self, stage, data, value, images=1):
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(value))
        return self.session.call('compare_vision', dict(self.tag, stage=stage, context=data, crops=[self.encoded]*images))

    def control(self, action, rev):
        self.tag['revision'] = rev
        return self.session.call('compare_control', dict(self.tag, action=action))

    def test_worker_only_yields_paused_slot_without_queue(self):
        from dealpilot_server.worker import Worker
        worker = Worker.__new__(Worker)
        worker.host = Mock()
        worker.compare = self.session
        for status in ({'ready': False}, {'ready': True, 'active_task_id': 'chat'},
                       {'ready': True, 'active_task_id': 'chat', 'active_task_status': 'HUMAN_WAIT'},
                       {'ready': True, 'active_task_id': 'chat', 'active_task_status': 'PAUSED', 'queued_task_ids': ['t']}):
            worker.host.status.return_value = json.dumps(status)
            self.assertEqual('busy', json.loads(worker.call('start_compare', [self.start]))['error'])
        worker.host.status.return_value = json.dumps(dict(ready=True, active_task_id='chat', active_task_status='PAUSED'))
        self.assertTrue(json.loads(worker.call('start_compare', [self.start]))['ok'])

    def test_worker_rejects_wrong_platform_and_duplicate_lease(self):
        self.assertFalse(self.begin(target='pd')['ok'])
        self.assertFalse(self.begin(installed=False)['ok'])
        self.assertFalse(self.begin(protocol=1)['ok'])
        self.assertFalse(self.session.call('start_compare', self.start, busy=True)['ok'])
        self.assertTrue(self.begin()['ok'])
        self.assertTrue(self.begin()['ok'])
        self.assertEqual(self.begin(task='b'*32)['error'], 'busy')
        self.assertFalse(self.ark.answer.called)

    def test_three_calls_eight_cards_one_rank_no_cart_upload(self):
        self.begin(source='jd', target='tm')
        self.assertTrue(self.vision('selection', {'qty': 2}, self.product)['ok'])
        self.assertTrue(self.control('target', 1)['ok'])
        cards = [dict(id=i, shop='店'+str(i)) for i in range(1, 9)]
        order = {'items': [dict(self.pick, id=i) for i in range(1, 9)]}
        receipt = self.vision('rank', dict(cards=cards), order, 5)
        self.assertTrue(receipt['ok'])
        self.assertGreaterEqual(receipt['providerMs'], 0)
        self.assertNotIn('providerMs', receipt['result'])
        self.assertEqual(len(self.ark.answer.call_args[0][0]['images']), 5)
        panel = dict(self.pick, shop='京东店', item='X201', specs=['曜石黑', 'EU42'], equivalent=True, optionIds=[8])
        del panel['id']
        output = self.vision('panel', dict(source=self.product, candidate=self.pick, controls=[{'id': 8}]), panel, 2)
        self.assertEqual(output['calls'], 3)
        self.assertTrue(output['result']['equivalent'])
        self.assertEqual(len({c[0][0]['request_id'] for c in self.ark.answer.call_args_list}), 3)
        self.assertFalse(any(Path(p).exists() for c in self.ark.answer.call_args_list for p in c[0][0]['images']))
        self.assertFalse(self.vision('cart', {}, {})['ok'])
        self.assertEqual(self.ark.answer.call_count, 3)

    def test_both_carts_require_their_own_row_and_sheet_and_the_saved_source(self):
        for here, there in [('tb', 'jd'), ('jd', 'tb')]:
            self.tag = dict(protocol=2, task=('a' if here == 'tb' else 'b')*32, revision=0)
            self.begin(source=here, target=there, task=self.tag['task'], mode='cartSku')
            cart = dict(mode='cartSku', qty=2, selected=['黑色', '42'])
            self.assertFalse(self.vision('selection', cart, self.product, 1)['ok'])
            source = self.vision('selection', cart, self.product, 2)['result']
            self.assertTrue(self.control('target', 1)['ok'])
            self.assertFalse(self.vision('rank', {}, {}, 1)['ok'])
            item = dict(self.pick, shop='旗舰店', item='X201', specs=['曜石黑', 'EU42'], equivalent=True,
                        qty=2, origin='selected')
            del item['id']
            self.assertFalse(self.vision('cart_match', dict(cart, source=dict(source, qty=1)), item, 3)['ok'])
            self.assertFalse(self.vision('cart_match', dict(cart, source=source), item, 2)['ok'])
            result = self.vision('cart_match', dict(cart, source=source), item, 3)
            self.assertEqual(2, result['calls'])
            self.assertTrue(result['result']['equivalent'])
            self.assertTrue(self.control('stop', 2)['ok'])
            self.assertIsNone(self.session.source_selection)

    def replay(self, add='same', check=True):
        self.assertTrue(self.begin(mode='cartReplay', add=add, check=check)['ok'])
        self.cart = dict(mode='cartSku', qty=2, selected=['黑色', '42'])
        self.vision('selection', self.cart, self.product, 2)
        self.assertTrue(self.control('target', 1)['ok'])
        self.assertFalse(self.vision('cart_match', dict(self.cart, source=self.product), {}, 3)['ok'])
        card = dict(id=1, shop='品牌自营', title='X201 跑鞋')
        rank = dict(cards=[card], source=self.product)
        self.assertFalse(self.vision('rank', dict(rank, source=dict(self.product, qty=1)), {}, 2)['ok'])
        self.assertTrue(self.vision('rank', rank, dict(items=[self.pick]), 2)['ok'])
        panel = dict(self.pick, shop='品牌自营', item='X201', specs=['曜石黑', 'EU42'], equivalent=True, optionIds=[8])
        del panel['id']
        data = dict(source=self.product, title=card['title'], shop=card['shop'], candidate=self.pick, controls=[{'id': 8}])
        self.assertFalse(self.vision('panel', dict(data, shop='别家'), panel, 2)['ok'])
        self.assertTrue(self.vision('panel', data, panel, 2)['ok'])
        self.audit = dict(source=self.product, plan=panel, qty=2, selected=panel['specs'], candidate=1)
        self.answer = dict(match='same', evidence='实际选中框', reason='尺码对应', specs=panel['specs'], qty=2, confirmed=True)

    def operation(self, **params):
        payload = dict(self.tag, kind='add', operation='e'*32, candidate=1, target='jd', qty=2, action='prepare')
        payload.update(params)
        return self.session.call('compare_control', payload)

    def test_replay_uses_five_bound_reads_and_each_permit_only_once(self):
        self.replay()
        self.assertFalse(self.operation()['ok'])
        key = self.vision('preadd', self.audit, self.answer, 2)['requestId']
        for invalid in (dict(candidate=2), dict(qty=1), dict(target='tb'), dict(kind='pay'), dict(revision=2)):
            self.assertFalse(self.operation(audit=key, **invalid)['ok'])
        self.assertTrue(self.operation(audit=key)['ok'])
        self.assertFalse(self.operation(audit=key)['ok'])
        self.assertFalse(self.operation(kind='check', operation='f'*32)['ok'])
        self.assertFalse(self.operation(action='receipt', outcome='observed', operation='f'*32)['ok'])
        self.assertTrue(self.operation(action='receipt', outcome='observed')['ok'])
        self.assertFalse(self.operation(audit=key, operation='b'*32)['ok'])
        self.assertTrue(self.operation(kind='check', operation='f'*32)['ok'])
        self.assertTrue(self.operation(kind='check', operation='f'*32, action='receipt', outcome='observed')['ok'])
        self.assertFalse(self.operation(kind='check', operation='b'*32)['ok'])
        result = dict(self.audit['plan'], qty=2, origin='selected')
        del result['optionIds']
        final = self.vision('cart_match', dict(self.cart, source=self.product), result, 3)
        self.assertEqual(final['calls'], 5)
        self.assertTrue(final['ok'])
        self.assertFalse(self.control('skip', 2)['ok'])

    def test_scope_and_stale_audit(self):
        self.replay(check=False)
        self.assertFalse(self.operation(kind='check')['ok'])
        for change in (dict(confirmed=False), dict(match='near'), dict(qty=1)):
            key = self.vision('preadd', self.audit, dict(self.answer, **change), 2)['requestId']
            self.assertFalse(self.operation(audit=key)['ok'])
        key = self.vision('preadd', self.audit, self.answer, 2)['requestId']
        self.now += 13
        self.assertFalse(self.operation(audit=key)['ok'])
        self.control('pause', 2)
        self.control('resume', 3)
        self.assertFalse(self.operation(audit=key)['ok'])

    def test_lost_receipt_blocks_new_run_until_reviewed_even_after_restart(self):
        self.replay(add='off')
        self.assertFalse(self.vision('preadd', self.audit, self.answer, 2)['ok'])
        self.assertTrue(self.operation(kind='check')['ok'])
        self.session = CompareSession(self.ark, self.session.directory, self.clock, self.clock)
        args = dict(task='f'*32, mode='cartReplay', add='same', check=True)
        self.assertEqual('pending', self.begin(**args)['error'])
        self.assertFalse(self.begin(**args, reviewed='0'*32)['ok'])
        self.assertTrue(self.begin(**args, reviewed='e'*32)['ok'])
        self.assertFalse(self.operation(kind='check', action='receipt', outcome='observed')['ok'])

    def test_cart_observer_requests_one_extra_look_at_same_product_only(self):
        self.assertTrue(self.begin(mode='cartReplay', observeCart=True, add='same', check=True)['ok'])
        data = dict(mode='cartSku', qty=1, title='【补贴】小米1', shop='数码专营店', rowSpec='白色 12GB+512GB')
        product = dict(self.product, name='小米1', item='小米1', query='小米1', qty=1,
                       specs=['白色', '12GB+512GB'], modelKnown=False)
        first = self.vision('selection', data, product, 2)
        self.assertTrue(first['retrySelection'])
        self.assertEqual('short_identity', first['issue'])
        self.assertFalse(self.control('target', 1)['ok'])
        self.tag['revision'] = 0
        self.assertFalse(self.vision('selection', dict(data, rowSpec='黑色'), product, 3)['ok'])
        again = self.vision('selection', data, product, 3)
        self.assertEqual(2, again['calls'])
        self.assertEqual('小米 白色 12GB+512GB', again['result']['query'])
        self.assertFalse(again['result']['modelKnown'])
        self.assertTrue(self.ark.answer.call_args.args[0]['input']['secondLook'])
        self.assertTrue(self.control('target', 1)['ok'])

    def test_invalid_selection_has_a_private_reason_and_no_retry_loop(self):
        self.begin(mode='cartReplay', observeCart=True, add='off', check=False)
        data = dict(mode='cartSku', qty=2, title='运动鞋', shop='品牌店', rowSpec='42')
        invalid = dict(self.product, specs=[])
        self.assertTrue(self.vision('selection', data, invalid, 2)['retrySelection'])
        again = self.vision('selection', data, invalid, 2)
        self.assertFalse(again['ok'])
        self.assertEqual('missing_specs', again['issue'])
        self.assertNotIn('运动鞋', json.dumps(again, ensure_ascii=False))

    def test_back_to_back_tasks_across_restart_still_reject_duplicates(self):
        for i in range(14):
            task = '%032x' % i
            if i == 7:
                self.session = CompareSession(self.ark, self.session.directory, self.clock, self.clock)
                self.assertEqual('stale', self.begin(task='0'*32)['error'])
            self.assertTrue(self.begin(task=task)['ok'])
            self.assertTrue(self.session.call('compare_control', dict(self.tag, action='stop', task=task, revision=1))['ok'])

    def test_both_directions_allow_selection_after_45s_and_share_remaining_time(self):
        for i, (source, target) in enumerate([('jd', 'tb'), ('tb', 'jd')]):
            self.tag.update(task='%032x' % i, revision=0)
            self.assertTrue(self.begin(source=source, target=target, task=self.tag['task'])['ok'])
            self.now += 51
            self.assertTrue(self.vision('selection', {}, self.product)['ok'])
            self.assertTrue(self.control('target', 1)['ok'])
            self.assertEqual(129000, self.session.call('compare_status', self.tag)['sideMs'])
            self.assertTrue(self.control('stop', 2)['ok'])

    def test_pause_during_model_ignores_late_reply(self):
        started, finish = threading.Event(), threading.Event()
        def reply(_):
            started.set()
            finish.wait(3)
            return dict(ok=True, content=json.dumps(self.product))
        self.ark.answer.side_effect = reply
        self.begin()
        outputs = []
        thread = threading.Thread(target=lambda: outputs.append(self.vision('selection', {}, self.product)))
        thread.start()
        self.assertTrue(started.wait(2))
        self.control('pause', 1)
        self.assertFalse(self.vision('selection', {}, self.product)['ok'])
        finish.set()
        thread.join(4)
        self.assertEqual(outputs[0]['error'], 'stale')
        self.assertTrue(self.control('resume', 2)['ok'])
        self.assertTrue(self.vision('selection', {}, self.product)['ok'])
        self.assertEqual(self.ark.answer.call_count, 2)
        self.control('pause', 3)
        self.now = 300
        self.assertFalse(self.control('resume', 4)['ok'])

    def test_invalid_crops_never_reach_model_and_timeouts(self):
        self.begin()
        self.encoded = '!'
        self.assertFalse(self.vision('selection', {}, {})['ok'])
        self.now = 180
        self.assertEqual(self.vision('selection', {}, {})['error'], 'stale')
        self.assertFalse(self.ark.answer.called)

    def test_failed_responses_consume_budget(self):
        self.begin()
        for i in range(11):
            result = self.vision('selection', {}, dict(self.product, action='pay'))
            self.assertEqual(result['calls'], i+1)
            self.assertFalse(result['ok'])
        self.assertEqual(self.vision('selection', {}, self.product)['error'], 'budget')
        self.assertEqual(self.ark.answer.call_count, 11)
