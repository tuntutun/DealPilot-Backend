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
        self.assertIn('即使右侧有灰色箭头也不必打开', self.sent()['instructions'])
        self.assertIn('省略', self.sent()['instructions'])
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

    def test_row_only_selection_no_longer_claims_the_arrow_is_absent(self):
        self.admit()
        self.locate(self.read, rowRead=True)
        spec = '【耐高温版】智能饮水机MAX2'
        row = dict(mode='cartSku', qty=1, title='小佩可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                   rowSpec=spec, selected=[spec], visible=[spec], titleEvidence=[], rowOnly=True)
        product = dict(name='小佩可沸水清洁饮水机MAX2', item='可沸水清洁饮水机MAX2', shop='小佩宠物用品旗舰店',
                       specs=[spec], unit='台', reason='行内摘要完整', modelKnown=True, origin='selected',
                       query='小佩 饮水机 MAX2 耐高温版', styleConfirmed=False, missingSpec='')
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(product))
        reply = self.session.call('compare_vision', dict(self.token, stage='selection', revision=0,
                                                         context=row, crops=[self.image]*2))
        self.assertTrue(reply['ok'], reply)
        self.assertIn('本轮没有打开规格窗', self.sent()['instructions'])
        self.assertNotIn('当前没有可操作的规格箭头', self.sent()['instructions'])


if __name__ == '__main__':
    unittest.main()
