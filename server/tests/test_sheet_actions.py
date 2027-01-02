"""The open source cart sheet: the model names one step, the phone only executes it."""
import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'kernel/DealPilot-Algorithm')]
from dealpilot_server import compare_observe  # noqa: E402
from dealpilot_server.floating_compare import CompareSession  # noqa: E402

CHOICES = ['DONE', 'SCROLL', 'WAIT', 'NOT_SHEET', 'UNCLEAR']


class SheetActionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ark = Mock()
        self.session = CompareSession(self.ark, Path(temp.name), lambda: 0, lambda: 0)
        self.token = dict(protocol=2, task='a'*32, instance='1'*32, revision=0)
        self.start = dict(source='tb', target='jd', mode='cartReplay', installed=True, enabled=True,
                          add='near', check=True, pickerReadBudget=4, cartFlow=1, panelScan=1)
        out = io.BytesIO()
        Image.new('RGB', (45, 60)).save(out, format='JPEG')
        self.image = base64.b64encode(out.getvalue()).decode()
        # Run bfb6b2c8: one 产品颜色 group, 【耐高温版】 selected.
        self.row = dict(mode='cartSku', qty=1, title='可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                        rowSpec='【耐高温版】智能饮水机MAX2', selected=[], visible=[], titleEvidence=[])
        self.product = dict(name='小佩可沸水清洁饮水机MAX2', item='可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                            specs=['【耐高温版】智能饮水机MAX2'], unit='台', reason='产品颜色一组橙框选中',
                            modelKnown=True, origin='selected', query='小佩 饮水机 MAX2 耐高温版',
                            styleConfirmed=False, missingSpec='')

    def admit(self):
        reply = self.session.call('start_compare', {**self.token, **self.start})
        self.assertTrue(reply['ok'])
        self.token.update(cartVision=1)
        return reply

    def ask(self, answer, pages=1, **context):
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(answer))
        data = {**self.row, 'sheetActions': True, 'sheetChoices': CHOICES, 'panelPages': pages, **context}
        return self.session.call('compare_vision', dict(self.token, stage='selection', revision=0,
                                                        context=data, crops=[self.image]*(1 + pages)))

    def sent(self):
        return self.ark.answer.call_args.args[0]

    def return_check(self, action='READ_ROW', **fields):
        cells = [dict(id=1, text='', kind='checked', x=30, y=500),
                 dict(id=2, text=self.row['title'], kind='text', x=550, y=420),
                 dict(id=3, text=self.row['rowSpec'], kind='arrow', x=550, y=495)]
        data = dict(cells=cells, attempt=1, returnCheck=True)
        data.update(fields)
        answer = dict(action=action, mark=1, title=2, spec=3)
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(answer))
        return self.session.call('compare_vision', dict(self.token, stage='cart_locate', revision=0,
                                                       context=data, crops=[self.image]))

    def test_only_one_read_only_return_check_after_sheet_done(self):
        self.assertEqual(1, self.admit()['returnCheck'])
        self.assertFalse(self.return_check()['ok'])
        selected = self.ask(dict(self.product, sheetAction='DONE', sheetReason='已选'))['result']
        for bad in (dict(returnCheck=False), dict(attempt=2), dict(rowRead=True), dict(qty=2)):
            self.assertFalse(self.return_check(**bad)['ok'])
        receipt = self.return_check()
        self.assertEqual('READ_ROW', receipt['result']['action'])
        self.assertNotIn('OPEN_SPEC', self.sent()['schema']['properties']['action']['enum'])
        self.assertEqual('target', self.session.phase)
        self.assertEqual(selected, self.session.source_selection)
        self.assertFalse(self.return_check()['ok'])
        self.assertEqual(2, self.ark.answer.call_count)

    def test_return_check_rejects_model_navigation_even_with_an_arrow(self):
        self.admit()
        self.ask(dict(self.product, sheetAction='DONE', sheetReason='已选'))
        self.assertEqual(dict(action='REOBSERVE'), self.return_check('OPEN_SPEC')['result'])
        self.assertFalse(self.return_check()['ok'])

    def test_admission_offers_the_mode_and_the_switch_withdraws_it(self):
        self.assertEqual(1, self.admit()['sheetActions'])
        with patch.dict(os.environ, {'DP_SHEET_ACTIONS': '0'}):
            self.session = CompareSession(self.ark, Path(tempfile.mkdtemp()), lambda: 0, lambda: 0)
            self.assertNotIn('sheetActions', self.admit())
            reply = self.ask(dict(self.product, sheetAction='DONE', sheetReason='选中'))
            self.assertFalse(reply['ok'])
            self.ark.answer.assert_not_called()

    def test_scroll_returns_only_the_step_and_done_selects_with_every_page(self):
        self.admit()
        reply = self.ask(dict(self.product, sheetAction='SCROLL', sheetReason='套餐组被截在下方'))
        self.assertEqual(dict(sheetAction='SCROLL', sheetReason='套餐组被截在下方'), reply['result'])
        self.assertIsNone(self.session.source_selection)
        self.assertEqual('selection', self.session.phase)
        schema = self.sent()['schema']
        self.assertEqual(CHOICES, schema['properties']['sheetAction']['enum'])
        self.assertIn('sheetReason', schema['required'])
        self.assertIn('不要为了看完全部备选项而 SCROLL', self.sent()['instructions'])

        done = self.ask(dict(self.product, sheetAction='DONE', sheetReason='两屏内各组均可见'), pages=2)
        result = done['result']
        self.assertNotIn('sheetAction', result)
        self.assertEqual(['【耐高温版】智能饮水机MAX2'], result['specs'])
        self.assertEqual(result, self.session.source_selection)
        self.assertEqual('target', self.session.phase)
        self.assertEqual(3, len(self.sent()['images']))
        self.assertEqual(2, done['calls'])

    def test_after_four_steps_only_final_answers_remain(self):
        self.admit()
        for step in ('WAIT', 'SCROLL', 'WAIT', 'SCROLL'):
            self.assertEqual(step, self.ask(dict(self.product, sheetAction=step, sheetReason='x'))['result']['sheetAction'])
        reply = self.ask(dict(self.product, sheetAction='SCROLL', sheetReason='还想再滑'))
        enum = self.sent()['schema']['properties']['sheetAction']['enum']
        self.assertEqual(['DONE', 'NOT_SHEET', 'UNCLEAR'], enum)
        self.assertIn('已不能再滑动', self.sent()['instructions'])
        self.assertNotIn('sheetAction', reply.get('result', {}))
        self.assertEqual('sheet_action', reply['issue'])
        self.assertIsNone(self.session.source_selection)

    def test_not_a_sheet_or_unclear_never_selects(self):
        self.admit()
        for step in ('NOT_SHEET', 'UNCLEAR'):
            reply = self.ask(dict(self.product, sheetAction=step, sheetReason='登录弹窗'))
            self.assertEqual(step, reply['result']['sheetAction'])
            self.assertIsNone(self.session.source_selection)

    def test_only_the_admitted_cart_reader_may_ask(self):
        self.admit()
        product = dict(self.product, sheetAction='DONE', sheetReason='选中')
        for bad in (dict(sheetChoices=['SCROLL']), dict(sheetChoices=['DONE', 'TAP']),
                    dict(sheetChoices=['DONE', 'DONE']), dict(sheetChoices='DONE'), dict(sheetActions=1),
                    dict(rowOnly=True)):
            with self.subTest(bad=bad):
                self.ark.answer.reset_mock()
                reply = self.ask(product, **bad)
                self.assertFalse(reply['ok'])
                self.ark.answer.assert_not_called()
        del self.token['cartVision']
        self.assertFalse(self.ask(product)['ok'])

    def test_one_frame_must_still_be_sent_as_one_panel_page(self):
        # Run f1086a23 (0.6.38): the phone sent row + sheet without panelPages.
        self.admit()
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(dict(self.product, sheetAction='DONE',
                                                                             sheetReason='选中')))
        data = {**self.row, 'sheetActions': True, 'sheetChoices': CHOICES}
        reply = self.session.call('compare_vision', dict(self.token, stage='selection', revision=0,
                                                         context=data, crops=[self.image]*2))
        self.assertEqual((False, 'images'), (reply['ok'], reply['error']))
        self.ark.answer.assert_not_called()
        self.assertTrue(self.ask(dict(self.product, sheetAction='DONE', sheetReason='选中'), pages=1)['ok'])

    def test_contract_helpers(self):
        prompt, schema = compare_observe.sheet_contract('', dict(properties=dict(specs=dict(type='array'))),
                                                       ('DONE', 'UNCLEAR'))
        self.assertEqual(['DONE', 'UNCLEAR'], schema['properties']['sheetAction']['enum'])
        self.assertIn('已不能再等待', prompt)
        out = dict(sheetAction='DONE', sheetReason=' 选中 ', specs=[])
        self.assertEqual(('DONE', '选中'), compare_observe.sheet_action(out, ('DONE',)))
        self.assertEqual(dict(specs=[]), out)
        for bad in (dict(sheetAction='SCROLL', sheetReason=''), dict(sheetAction='TAP', sheetReason=''),
                    dict(sheetAction='DONE', sheetReason=3), []):
            with self.assertRaises(ValueError):
                compare_observe.sheet_action(bad, ('DONE',))


if __name__ == '__main__':
    unittest.main()
