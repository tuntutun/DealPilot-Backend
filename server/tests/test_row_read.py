"""A complete cart-row summary is enough: the model may skip the spec arrow, the phone never taps it."""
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
from dealpilot_server.floating_compare import CompareSession  # noqa: E402


class RowReadTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.ark = Mock()
        self.session = CompareSession(self.ark, self.folder, lambda: 0, lambda: 0)
        self.token = dict(protocol=2, task='a'*32, instance='1'*32, revision=0)
        self.start = dict(source='tb', target='jd', mode='cartReplay', installed=True, enabled=True,
                          add='near', check=True, pickerReadBudget=4, cartFlow=1, panelScan=1)
        out = io.BytesIO()
        Image.new('RGB', (45, 60)).save(out, format='JPEG')
        self.image = base64.b64encode(out.getvalue()).decode()
        # Run 251e3833: the Taobao row already shows the one selected value beside the arrow.
        self.cells = [dict(id=i, text=text, kind=kind, x=100, y=100*i)
                      for i, (text, kind) in enumerate([('', 'checked'), ('小佩可沸水清洁饮水机MAX2', 'text'),
                                                        ('【耐高温版】智能饮水机MAX2', 'arrow')], 1)]
        self.read = dict(action='READ_ROW', mark=1, title=2, spec=3)

    def admit(self):
        reply = self.session.call('start_compare', {**self.token, **self.start})
        self.assertTrue(reply['ok'])
        self.token.update(cartVision=1)
        return reply

    def locate(self, answer, **context):
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(answer))
        data = dict(attempt=1, cells=self.cells, **context)
        return self.session.call('compare_vision', dict(self.token, stage='cart_locate', revision=0,
                                                        context=data, crops=[self.image]))

    def sent(self):
        return self.ark.answer.call_args.args[0]

    def test_offered_phone_may_read_a_complete_summary_beside_an_arrow(self):
        self.assertEqual(1, self.admit()['rowRead'])
        reply = self.locate(self.read, rowRead=True)
        self.assertEqual(self.read, reply['result'])
        self.assertIn('右侧有灰色箭头也可以', self.sent()['instructions'])
        # An arrow is still required to open the sheet.
        opened = self.locate(dict(self.read, action='OPEN_SPEC'), rowRead=True)
        self.assertEqual('OPEN_SPEC', opened['result']['action'])

    def test_older_phone_keeps_opening_the_arrow(self):
        self.admit()
        reply = self.locate(self.read)
        self.assertEqual(dict(action='REOBSERVE'), reply['result'])
        self.assertIn('仅当没有可用箭头', self.sent()['instructions'])

    def test_switch_withdraws_the_mode(self):
        with patch.dict(os.environ, {'DP_ROW_READ': '0'}):
            self.assertNotIn('rowRead', self.admit())
            self.assertFalse(self.locate(self.read, rowRead=True)['ok'])

    def row_turn(self, answer, choices=('DONE', 'OPEN_SPEC', 'UNCLEAR'), **extra):
        spec = '【耐高温版】智能饮水机MAX2'
        row = dict(mode='cartSku', qty=1, title='小佩可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                   rowSpec=spec, selected=[spec], visible=[spec], titleEvidence=[], rowOnly=True,
                   rowActions=True, rowChoices=list(choices))
        row.update(extra)
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(answer))
        return self.session.call('compare_vision', dict(self.token, stage='selection', revision=0,
                                                        context=row, crops=[self.image]*2))

    def product(self, **extra):
        spec = '【耐高温版】智能饮水机MAX2'
        return dict(name='小佩可沸水清洁饮水机MAX2', item='可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                    specs=[spec], unit='台', reason='行内摘要', modelKnown=True, origin='selected',
                    query='小佩 饮水机 MAX2 耐高温版', styleConfirmed=False, missingSpec='', **extra)

    def test_model_judges_the_row_and_only_done_selects(self):
        self.admit()
        self.locate(self.read, rowRead=True)
        opened = self.row_turn(self.product(rowAction='OPEN_SPEC', rowGap='MISSING', rowReason='缺少容量'))
        self.assertEqual(dict(rowAction='OPEN_SPEC', rowReason='缺少容量'), opened['result'])
        self.assertIsNone(self.session.source_selection)
        sent = self.sent()
        self.assertIn('规格窗还没有打开', sent['instructions'])
        self.assertNotIn('当前没有可操作的规格箭头', sent['instructions'])
        self.assertEqual(['DONE', 'OPEN_SPEC', 'UNCLEAR'], sent['schema']['properties']['rowAction']['enum'])
        done = self.row_turn(self.product(rowAction='DONE', rowReason='一组规格已写全'))
        self.assertTrue(done['ok'], done)
        self.assertNotIn('rowAction', done['result'])
        self.assertEqual(['【耐高温版】智能饮水机MAX2'], done['result']['specs'])

    def test_complete_bundle_does_not_need_a_picker_highlight(self):
        self.admit()
        self.locate(self.read, rowRead=True)
        spec = '双子星可视喂食器2+饮水机MAX2'
        answer = self.product(rowAction='DONE', rowGap='NONE', rowReason='两件套型号清楚')
        answer.update(name='小佩喂食器饮水机套装', item='双子星可视喂食器2', specs=[spec], query='小佩 喂食器')
        reply = self.row_turn(answer, title=answer['name'], rowSpec=spec, selected=[spec], visible=[spec])
        self.assertEqual([spec], reply['result']['specs'])
        self.assertEqual('target', self.session.phase)
        prompt = self.sent()['instructions']
        self.assertNotIn('以面板中有选中框', prompt)
        self.assertNotIn('第二张图的选中框', prompt)
        self.assertIn('保留完整组合及代际', prompt)
        self.assertIn('本身不能成为展开理由', prompt)

    def test_unopened_panel_alone_never_issues_an_open_or_a_selection(self):
        self.admit()
        self.locate(self.read, rowRead=True)
        reply = self.row_turn(self.product(rowAction='OPEN_SPEC', rowGap='NONE', rowReason='未见规格面板'))
        self.assertNotIn('result', reply)
        self.assertTrue(reply['retrySelection'])
        self.assertIsNone(self.session.source_selection)

    def test_row_turns_are_bounded_and_need_the_row_only_mode(self):
        self.admit()
        # DONE must always be offered.
        self.assertFalse(self.row_turn(self.product(rowAction='OPEN_SPEC', rowReason='x'),
                                       choices=('OPEN_SPEC',))['ok'])
        for _ in range(2):
            self.row_turn(self.product(rowAction='OPEN_SPEC', rowGap='TRUNCATED', rowReason='末尾被省略'))
        self.assertFalse(self.row_turn(self.product(rowAction='DONE', rowReason='x'))['ok'])

    def test_no_arrow_row_cannot_be_asked_to_open(self):
        self.admit()
        reply = self.row_turn(self.product(rowAction='OPEN_SPEC', rowReason='x'), choices=('DONE', 'UNCLEAR'))
        self.assertNotIn('rowAction', reply.get('result', {}))
        self.assertIn('没有可点开的规格箭头', self.sent()['instructions'])


if __name__ == '__main__':
    unittest.main()
