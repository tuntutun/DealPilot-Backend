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
        self.assertTrue(self.vision('rank', dict(cards=cards), order, 5)['ok'])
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

    def test_limit_and_restart(self):
        self.begin()
        self.control('stop', 1)
        self.session = CompareSession(self.ark, self.session.directory, self.clock, self.clock)
        self.assertFalse(self.begin()['ok'])
        for i in range(1, 10):
            if i % 2 == 0:
                self.now += 601
            self.assertTrue(self.begin(task=('%032x' % i))['ok'])
            self.session.call('compare_control', dict(self.tag, action='stop', task=('%032x' % i)))
            if i == 1:
                self.assertEqual(self.begin(task='d'*32)['error'], 'limit')
        self.now += 601
        self.assertEqual(self.begin(task='e'*32)['error'], 'limit')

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
        self.now = 45
        self.assertEqual(self.vision('selection', {}, {})['error'], 'budget')
        self.assertFalse(self.ark.answer.called)

    def test_failed_responses_consume_budget(self):
        self.begin()
        for i in range(11):
            result = self.vision('selection', {}, dict(self.product, action='pay'))
            self.assertEqual(result['calls'], i+1)
            self.assertFalse(result['ok'])
        self.assertEqual(self.vision('selection', {}, self.product)['error'], 'budget')
        self.assertEqual(self.ark.answer.call_count, 11)
