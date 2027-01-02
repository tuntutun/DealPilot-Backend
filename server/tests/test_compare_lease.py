"""Replay the interrupted cart and lost acknowledgements without a phone or a model."""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock
from unittest.mock import Mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'server'), str(ROOT / 'kernel/DealPilot-Algorithm')]
from dealpilot_server import cart_selection, compare_platform  # noqa: E402
from dealpilot_server.floating_compare import CompareSession  # noqa: E402
from dealpilot_server.worker import Worker  # noqa: E402


class LeaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.clock = 0
        self.ark = Mock()
        self.token = dict(protocol=2, task='a'*32, instance='1'*32, revision=0)
        self.start = dict(source='tb', target='jd', mode='cartReplay', installed=True, enabled=True,
                          add='near', check=True)
        self.reset()
        out = io.BytesIO()
        Image.new('RGB', (45, 60)).save(out, format='JPEG')
        self.image = base64.b64encode(out.getvalue()).decode()

    def reset(self):
        self.session = CompareSession(self.ark, self.directory, lambda: self.clock, lambda: self.clock)

    def admit(self, **kwargs):
        return self.session.call('start_compare', {**self.token, **self.start, **kwargs})

    def control(self, action, revision, **kwargs):
        return self.session.call('compare_control', dict(self.token, action=action, revision=revision, **kwargs))

    def status(self, instance='1'*32):
        return self.session.call('compare_status', dict(protocol=2, instance=instance))

    def vision(self, stage, revision, context, result, count=2):
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(result))
        return self.session.call('compare_vision', dict(self.token, stage=stage, revision=revision,
                                                        context=context, crops=[self.image]*count))

    def source(self):
        row = dict(mode='cartSku', qty=1, title='X201 跑鞋', shop='商场', rowSpec='黑色')
        selected = dict(name='运动鞋', item='X201', shop='商场', specs=['黑色'], qty=1,
                        unit='双', reason='选中框', modelKnown=True, origin='selected', query='X201跑鞋')
        return row, selected

    def test_dec17_pause_and_four_restarts_return_the_same_accepted_task(self):
        self.assertTrue(self.admit()['ok'])
        # Eight pauses at the original relative times, seven foreground continuations.
        for rev, when in enumerate([.976, 2.297, 3.086, 8.008, 9.237, 12.509, 13.327, 14.863,
                                    15.962, 20.049, 21.202, 24.480, 25.620, 29.487, 30.623], 1):
            self.clock = when
            self.assertTrue(self.control('pause' if rev % 2 else 'reselect', rev,
                                         checkpoint=dict(step='CART_SOURCE', seq=rev, reason='勾选框'))['ok'])
        for index, when in enumerate([91.448, 103.208, 106.011, 144.646], 2):
            self.clock = when
            response = self.admit(task=str(index)*32, instance=str(index)*32)
            self.assertEqual(('busy', 'paused', 'a'*32, True),
                             (response['error'], response['owner'], response['ownerTask'], response['canRecover']))
            self.assertEqual('勾选框', response['checkpoint']['reason'])
        self.assertEqual(1, len(self.session.ledger.data['starts']))
        self.assertTrue(self.control('stop', 16, instance='5'*32)['ok'])
        self.assertTrue(self.admit(task='b'*32, instance='5'*32)['ok'])
        self.assertEqual('b'*32, self.status()['task'])
        self.assertFalse(self.ark.answer.called)

    def test_one_owner_across_simultaneous_admissions_and_double_tap(self):
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda task: self.admit(task=task), ['a'*32, 'b'*32]))
        self.assertEqual(1, sum(r['ok'] for r in replies))
        accepted = next(r for r in replies if r['ok'])
        self.assertEqual(accepted, self.admit(task=accepted['task']))
        self.assertEqual(1, len(self.session.ledger.data['starts']))
        self.assertEqual('busy', self.admit(task=accepted['task'], instance='2'*32)['error'])

    def test_heartbeat_checkpoint_instance_fencing_and_explicit_recover(self):
        self.admit()
        self.clock = 5
        snapshot = dict(step='CART_SOURCE_TOTAL', seq=3, name='手机', specs=['白色'], qty=1,
                        firstCents=699900, firstAt=45749, screenshot='not allowed', buttons=[1, 2])
        self.assertTrue(self.control('heartbeat', 0, checkpoint=snapshot)['ok'])
        self.control('heartbeat', 0, checkpoint=dict(seq=2, firstCents=0))
        self.assertNotIn('screenshot', self.session.ledger.path.read_text())
        self.clock = 19
        self.assertEqual('running', self.status()['state'])
        self.assertFalse(self.control('recover', 1, instance='2'*32)['ok'])
        self.clock = 20
        status = self.status()
        self.assertEqual(('interrupted', 160000, 160000),
                         (status['state'], status['remainingMs'], status['sideMs']))
        self.assertEqual(699900, status['checkpoint']['firstCents'])
        self.assertFalse(status['authorizationValid'])
        self.assertFalse(self.control('resume', 1)['ok'])
        self.assertFalse(self.control('heartbeat', 0)['ok'])
        self.clock = 30
        recovery = self.control('recover', 1, instance='2'*32, add='near', check=True)
        self.assertTrue(recovery['ok'])
        self.assertEqual((160000, 160000, 'off', False),
                         (recovery['remainingMs'], recovery['sideMs'], recovery['add'], recovery['check']))
        self.assertFalse(self.control('stop', 2)['ok'])
        self.assertTrue(self.control('pause', 2, instance='2'*32)['ok'])
        self.assertFalse(self.control('recover', 3)['ok'])
        self.assertFalse(self.control('stop', 3)['ok'])

    def test_server_restart_keeps_checkpoints_and_budget_but_no_permissions(self):
        self.admit()
        self.clock = 3
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.control('heartbeat', 0, checkpoint=dict(seq=1, step='OPEN', firstCents=699900))
        self.clock = 6
        self.reset()
        reply = self.status()
        self.assertEqual('interrupted', reply['state'])
        self.assertFalse(reply['authorizationValid'])
        self.assertEqual((1, 174000, 699900), (reply['calls'], reply['remainingMs'], reply['checkpoint']['firstCents']))
        self.assertFalse(self.control('heartbeat', 0)['ok'])
        self.assertTrue(self.control('recover', 1, instance='2'*32)['ok'])
        self.token['instance'] = '2'*32
        self.assertEqual(2, self.vision('selection', 1, *self.source())['calls'])

    def test_selection_saved_before_next_heartbeat_and_stale_data_cannot_replace_it(self):
        self.admit()
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.assertEqual(['黑色'], self.session.ledger.data['current']['checkpoint']['specs'])
        self.control('heartbeat', 0, checkpoint=dict(step='CART_SOURCE', seq=1, specs=['蓝色'], qty=2))
        self.reset()
        checkpoint = self.status()['checkpoint']
        self.assertEqual((['黑色'], 1, 'X201'), (checkpoint['specs'], checkpoint['qty'], checkpoint['item']))
        self.assertNotIn('query', checkpoint)

    def test_detail_title_can_complete_first_read_without_changing_selected_spec(self):
        self.assertTrue(self.admit(source='jd', target='tb')['ok'])
        row, product = self.source()
        row.update(title='【国补】小米1…', rowSpec='白色 12GB+512GB', selected=['白色', '12GB+512GB'],
                   detailTitles=['小米 18 Pro 手机', '官方展示 黑色 256GB'])
        product.update(name='小米 18 Pro 手机', item='小米 18 Pro', specs=row['selected'], unit='台',
                       reason='已选摘要为白色 12GB+512GB', query='小米 18 Pro 512GB')
        reply = self.vision('selection', 0, row, product, count=3)
        self.assertEqual((1, dict(product, query='小米 18 Pro')), (reply['calls'], reply['result']))
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(3, len(request['images']))
        self.assertFalse(request['input']['secondLook'])
        self.assertEqual(row['detailTitles'], request['input']['detailTitles'])
        self.assertIn('第三张图是从该购物车行进入的商品详情标题', request['instructions'])
        self.assertNotIn('补充近照', request['instructions'])
        self.assertNotIn('页面默认项', request['instructions'])
        self.assertNotIn('官方展示', self.session.ledger.path.read_text())
        self.assertEqual(row['selected'], self.status()['checkpoint']['specs'])

    def test_cart_confirm_with_no_model_uses_two_images_and_returns_specs_once(self):
        self.admit()
        self.token.update(toolPlan=1, allowRead=False)
        row, product = self.source()
        row.update(title='棉质浴巾', rowSpec='青竹色 大号 两条装', selected=[])
        product.update(name='棉质浴巾', query='', item='', modelKnown=False, unit='组',
                       specs=['青竹色', '大号', '两条装'], nextAction='CONFIRM')
        reply = self.vision('selection', 0, row, product)
        self.assertEqual(('CONFIRM', 1, False), (reply['nextAction'], reply['calls'], reply['result']['modelKnown']))
        self.assertEqual('棉质浴巾', reply['result']['query'])
        self.assertEqual('棉质浴巾', reply['result']['item'])
        self.assertEqual(product['specs'], reply['result']['specs'])
        self.assertNotIn('retrySelection', reply)
        self.assertIsNone(self.session.retry_row)
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(2, len(request['images']))
        self.assertFalse(request['input']['secondLook'])
        self.assertEqual(['CONFIRM'], request['schema']['properties']['nextAction']['enum'])
        self.assertIn('商品可以没有型号', request['instructions'])
        self.assertTrue(self.control('target', 1)['ok'])

    def test_model_less_query_does_not_repeat_compound_specs_or_change_the_selection(self):
        self.admit()
        row, product = self.source()
        base = '卡骆驰 经典羊茸 厚绒保暖 加绒洞洞鞋 黑色 42-43'
        specs = ['颜色：001-黑色/经典羊茸/厚绒保暖', '尺码：42-43']
        product.update(name='卡骆驰加绒洞洞鞋', item='加绒洞洞鞋', modelKnown=False,
                       query=base, specs=specs)
        row.update(title=product['name'], rowSpec=' '.join(specs))
        reply = self.vision('selection', 0, row, product)
        self.assertEqual('卡骆驰 加绒洞洞鞋', reply['result']['query'])
        self.assertEqual(specs, reply['result']['specs'])
        self.assertEqual(reply['result'], self.session.source_selection)

    def test_short_query_does_not_replace_the_source_sku_in_either_direction(self):
        for source, target, query, item, specs, expected in (
                ('tb', 'jd', '耐克 莫兰特4 低帮篮球鞋 IM4136-405', 'IM4136-405',
                 ['颜色分类：绿黑 IM4136-405', '鞋码：43 尺码偏小建议拍大半码'], '耐克 莫兰特4 低帮篮球鞋'),
                ('jd', 'tb', 'Nike HV1488-300 男士缓震运动鞋 44.5码', 'HV1488-300',
                 ['颜色分类：HV1488-300', '鞋码：44.5'], 'Nike 男士缓震运动鞋')):
            self.token['task'] = ('a' if source == 'tb' else 'b') * 32
            self.assertTrue(self.admit(source=source, target=target)['ok'])
            row, product = self.source()
            row.update(title=expected, rowSpec=' '.join(specs))
            product.update(name=expected, item=item, query=query, specs=specs)
            result = self.vision('selection', 0, row, product)['result']
            self.assertEqual(dict(product, query=expected), result)
            self.assertEqual(result, self.session.source_selection)
            prompt = self.ark.answer.call_args.args[0]['instructions']
            self.assertNotIn('关键已选规格', prompt)
            self.assertIn('不要带已选规格', prompt)
            self.assertTrue(self.control('stop', 1)['ok'])

    def test_short_search_keeps_model_numbers_separate_from_selected_sizes(self):
        for item, query, specs, expected in (
                ('小米 18 Pro', '小米 18 Pro 手机 512GB', ['版本：小米 18 Pro 12GB+512GB'], '小米 18 Pro 手机'),
                ('小米 18 Pro', '小米 18 Pro 12+512G', ['存储容量：12GB+512GB'], '小米 18 Pro'),
                ('iPhone 16 Pro', '苹果 iPhone 16 Pro 白色', ['型号：iPhone 16 Pro', '颜色：白色'], '苹果 iPhone 16 Pro'),
                ('X143', '品牌 X143 43', ['鞋码：43码'], '品牌 X143'),
                ('棉质浴巾', '青竹色 大号', ['青竹色', '大号'], '棉质浴巾')):
            selection = dict(name=item, item=item, specs=specs)
            self.assertEqual(expected, cart_selection.product_query(query, selection))

    def test_earlier_phone_confirm_is_not_overridden_by_unknown_model(self):
        self.admit()
        self.token.update(toolPlan=1, allowRead=True)
        row, product = self.source()
        product.update(item='运动鞋', query='运动鞋', modelKnown=False, nextAction='CONFIRM')
        reply = self.vision('selection', 0, row, product)
        self.assertEqual('CONFIRM', reply['nextAction'])
        self.assertFalse(reply['result']['modelKnown'])
        self.assertEqual('运动鞋', reply['result']['query'])
        self.assertEqual(1, self.ark.answer.call_count)

    def test_unplanned_cart_selection_does_not_require_a_model_number(self):
        self.admit()
        row, product = self.source()
        row.update(title='运动鞋', rowSpec='黑色')
        product.update(item='运动鞋', query='运动鞋', modelKnown=False)
        reply = self.vision('selection', 0, row, product)
        self.assertEqual(('运动鞋', False), (reply['result']['query'], reply['result']['modelKnown']))
        self.assertEqual(1, self.ark.answer.call_count)
        self.assertIsNone(self.session.retry_row)

    def test_cart_confirmation_does_not_search_with_a_partial_model(self):
        self.admit()
        self.token.update(toolPlan=1, allowRead=False)
        row, product = self.source()
        row.update(title='小米1…', rowSpec='白色 512GB', selected=['白色', '512GB'])
        product.update(name='小米1', item='小米1', query='小米1', specs=row['selected'],
                       modelKnown=False, nextAction='CONFIRM', styleConfirmed=True)
        self.token.update(cartVision=1)
        reply = self.vision('selection', 0, row, product)
        self.assertEqual(('小米', False), (reply['result']['query'], reply['result']['modelKnown']))
        self.assertNotIn('styleConfirmed', reply['result'])
        self.assertEqual(1, self.ark.answer.call_count)
        self.assertIsNone(self.session.retry_row)

    def test_optional_model_cannot_replace_missing_selection_or_override_qty(self):
        self.admit()
        self.token.update(toolPlan=1, allowRead=False)
        row, product = self.source()
        product.update(modelKnown=False, nextAction='CONFIRM')
        invalid = self.vision('selection', 0, row, dict(product, origin='default', specs=[]))
        self.assertTrue(invalid['retrySelection'])
        self.assertEqual('missing_specs', invalid['issue'])
        invalid = self.vision('selection', 0, row, dict(product, qty=2))
        self.assertEqual('incomplete_or_qty', invalid['issue'])
        self.assertIsNone(self.session.source_selection)
        self.assertFalse(self.control('target', 1)['ok'])

    def test_selection_limits_match_kernel_and_log_only_validated_field_names(self):
        self.admit()
        self.token.update(toolPlan=1, allowRead=False)
        row, product = self.source()
        product.update(nextAction='CONFIRM')
        first = self.vision('selection', 0, row, dict(product, reason='长'*121))
        self.assertEqual(('schema', 'reason', True), (first['issue'], first['field'], first['retrySelection']))
        fields = self.ark.answer.call_args.args[0]['schema']['properties']
        for key, limit in [('name', 120), ('item', 120), ('reason', 120), ('query', 60), ('unit', 4)]:
            self.assertEqual(limit, fields[key]['maxLength'])
        self.assertEqual(8, fields['specs']['maxItems'])
        self.assertEqual(120, fields['specs']['items']['maxLength'])
        other = self.vision('selection', 0, row, dict(product, specs=['a']*9))
        self.assertEqual(('schema', 'specs'), (other['issue'], other['field']))
        extra = self.vision('selection', 0, row, dict(product, privateKey='privateValue'))
        self.assertEqual('structure', extra['field'])
        self.assertNotIn('private', str(extra))
        self.assertIsNone(self.session.source_selection)
        ok = self.vision('selection', 0, row, dict(product, reason='字'*120))
        self.assertTrue(ok['ok'])

    def test_retry_with_detail_is_bound_to_original_cart_row(self):
        self.admit()
        row, product = self.source()
        row.update(title='【国补】小米1', rowSpec='白色', selected=['白色'])
        product.update(name='小米1', item='小米1', specs=['白色'], query='小米1', modelKnown=False)
        self.assertTrue(self.vision('selection', 0, row, product)['retrySelection'])
        row['detailTitles'] = ['小米 18 Pro 手机']
        product.update(name='小米 18 Pro 手机', item='小米 18 Pro', query='小米 18 Pro', modelKnown=True)
        for change in (dict(title='小米 18 Pro 手机'), dict(rowSpec='黑色'), dict(qty=2), dict(shop='另一家')):
            self.assertEqual('selection', self.vision('selection', 0, dict(row, **change), product, 3)['error'])
        reply = self.vision('selection', 0, row, product, 3)
        self.assertEqual((2, product), (reply['calls'], reply['result']))
        self.assertTrue(self.ark.answer.call_args.args[0]['input']['secondLook'])

    def test_detail_default_cannot_fill_missing_cart_selection(self):
        self.admit()
        row, product = self.source()
        row['detailTitles'] = ['X201 跑鞋 白色 42码']
        default = self.vision('selection', 0, row, dict(product, origin='default'), 3)
        self.assertTrue(default['retrySelection'])
        missing = self.vision('selection', 0, row, dict(product, specs=[]), 3)
        self.assertEqual(('model', 'missing_specs', 2), (missing['error'], missing['issue'], missing['calls']))
        self.assertIsNone(self.session.source_selection)
        self.assertFalse(self.control('target', 1)['ok'])

    def test_detail_titles_and_extra_crop_are_one_bounded_cart_only_supplement(self):
        self.admit()
        row, product = self.source()
        for invalid in (None, 1, 'X201', [], [''], [' '], ['X201']*5, ['X'*121], ['X201', None],
                        ['https://example.com'], ['13812345678'], ['点击立即购买'], ['地址'], ['X201\n点击']):
            reply = self.vision('selection', 0, dict(row, detailTitles=invalid), product, 3)
            self.assertEqual('selection', reply['error'])
        for data, count in [(row, 3), (dict(row, detailTitles=['X201']), 2), (dict(row, detailTitles=['X201']), 4)]:
            self.assertEqual('images', self.vision('selection', 0, data, product, count)['error'])
        self.assertTrue(self.control('stop', 1)['ok'])
        self.assertTrue(self.admit(mode='detail', task='b'*32)['ok'])
        self.token['task'] = 'b'*32
        self.assertEqual('selection', self.vision('selection', 0, dict(detailTitles=['X201']), product, 1)['error'])
        self.assertFalse(self.ark.answer.called)

    def platform_home(self):
        self.assertEqual(1, self.admit()['platformPlan'])
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.assertTrue(self.control('target', 1)['ok'])
        return dict(surface='HOME', facts=['HOME_SELECTED', 'ENTRY', 'NEED_HOME'],
                    tools=['OPEN_SEARCH', 'WAIT', 'STOP'], history=[])

    def test_platform_plan_is_goal_bound_and_replans_after_tool_receipts(self):
        home = self.platform_home()
        plan = ['OPEN_SEARCH', 'TYPE', 'SUBMIT', 'READ_RESULTS']
        reply = self.vision('platform', 1, home, dict(assessment='SEARCH', plan=plan), 0)
        self.assertEqual((plan, 2, 1), (reply['plan'], reply['calls'], reply['platformCalls']))
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(('compare_platform', [], 'jd', 'X201跑鞋'),
                         (request['role'], request['images'], request['input']['site'], request['input']['query']))
        self.assertFalse(request['schema']['additionalProperties'])
        self.assertNotIn('OPEN_VISUAL', request['schema']['properties']['plan']['items']['enum'])
        history = [dict(tool='OPEN_SEARCH', outcome='SENT'), dict(tool='TYPE', outcome='REJECTED')]
        editor = dict(surface='EDITOR', facts=['FIELD', 'EMPTY', 'SEARCH_SENT'],
                      tools=['FOCUS', 'WAIT', 'STOP'], history=history)
        revised = self.vision('platform', 1, editor, dict(assessment='RECOVER', plan=['FOCUS', 'TYPE', 'IME']), 0)
        self.assertEqual('RECOVER', revised['assessment'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual((history, 4, 9), (request['input']['history'], request['input']['turnsLeft'],
                                          request['input']['callsLeft']))
        self.assertEqual('rank', self.session.phase)
        self.assertFalse(self.session.candidates)
        self.assertIsNone(self.session.plan)
        self.assertNotIn('OPEN_SEARCH', self.session.ledger.path.read_text())

    def test_platform_rejects_extra_data_invalid_actions_and_mixed_protocol(self):
        home = self.platform_home()
        output = dict(assessment='SEARCH', plan=['OPEN_SEARCH'])
        for bad in (dict(query='任意搜索词'), dict(site='tb'), dict(surface='pay'), dict(facts=['title']),
                    dict(tools=['ADD']), dict(history=[dict(tool='TYPE', outcome='SENT', text='raw text')]),
                    dict(history=[dict(tool='TYPE', outcome='TYPE')]),
                    dict(history=[dict(tool='TYPE', outcome='SENT')]*9)):
            self.assertFalse(self.vision('platform', 1, dict(home, **bad), output, 0)['ok'])
        self.assertFalse(self.vision('platform', 1, home, output, 1)['ok'])
        self.assertFalse(self.vision('platform', 0, home, output, 0)['ok'])
        self.token['toolPlan'] = 1
        self.assertFalse(self.vision('platform', 1, home, output, 0)['ok'])
        del self.token['toolPlan']
        self.assertEqual(1, self.ark.answer.call_count)
        for bad in (dict(plan=['SUBMIT']), dict(plan=['OPEN_SEARCH', 'ADD']), dict(plan=['TYPE', 'TYPE']),
                    dict(assessment='UNSAFE'), dict(x=77)):
            reply = self.vision('platform', 1, home, dict(output, **bad), 0)
            self.assertEqual(('model', 'plan'), (reply['error'], reply['issue']))
        self.assertEqual('budget', self.vision('platform', 1, home, output, 0)['error'])

    def test_platform_rejected_first_tool_can_replan_once_with_new_observation(self):
        home = self.platform_home()
        invalid = self.vision('platform', 1, home, dict(assessment='SEARCH', plan=['TYPE']), 0)
        self.assertEqual((False, 'model', 'plan', 'FIRST_UNAVAILABLE', 2, 1),
                         tuple(invalid[k] for k in ('ok', 'error', 'issue', 'planError', 'calls', 'platformCalls')))
        self.assertNotIn('plan', invalid)
        self.assertNotIn('assessment', invalid)
        refreshed = dict(home, tools=['INSPECT_SEARCH', 'WAIT', 'STOP'],
                         facts=['JD_MAIN_OBSERVED', 'JD_SEARCH_UNCERTAIN'], planError=invalid['planError'])
        valid = dict(assessment='REOBSERVE', plan=['INSPECT_SEARCH'])
        for wrong in ('arbitrary text', 'DUPLICATE', None, {}):
            self.assertFalse(self.vision('platform', 1, dict(refreshed, planError=wrong), valid, 0)['ok'])
        self.assertEqual(2, self.ark.answer.call_count)
        reply = self.vision('platform', 1, refreshed, valid, 0)
        self.assertEqual((True, 3, 2, ['INSPECT_SEARCH']),
                         (reply['ok'], reply['calls'], reply['platformCalls'], reply['plan']))
        request = self.ark.answer.call_args.args[0]
        self.assertEqual('FIRST_UNAVAILABLE', request['input']['planError'])
        self.assertIn('INSPECT_SEARCH, WAIT, STOP', request['instructions'])
        self.assertIn(compare_platform.CORRECTIONS[invalid['planError']], request['instructions'])
        self.assertEqual([], request['images'])
        self.assertEqual('stale', self.vision('platform', 1, refreshed, valid, 0)['error'])
        self.assertEqual(3, self.ark.answer.call_count)
        rejected, approved = [call.args[0] for call in self.ark.logger.call_args_list]
        self.assertEqual((home['tools'], [], invalid['planError']),
                         (rejected['offered'], rejected['selected'], rejected['reason']))
        self.assertEqual((refreshed['tools'], valid['plan'], None),
                         (approved['offered'], approved['selected'], approved['reason']))
        self.assertNotIn(request['input']['query'], json.dumps([rejected, approved], ensure_ascii=False))

    def test_platform_plan_errors_have_fixed_codes_and_never_echo_raw_output(self):
        cases = [
            ('FORMAT', 'SEARCH', 'TYPE'),
            ('ASSESSMENT', 'free text', ['WAIT']),
            ('LENGTH', 'SEARCH', []),
            ('UNKNOWN_TOOL', 'SEARCH', ['ADD']),
            ('DUPLICATE', 'SEARCH', ['TYPE', 'TYPE']),
            ('STOP_MISMATCH', 'SEARCH', ['STOP']),
            ('STOP_MISMATCH', 'STOP', ['WAIT']),
            ('STOP_MISMATCH', 'STOP', ['WAIT', 'STOP']),
            ('VISUAL_ORDER', 'SEARCH', ['WAIT', 'OPEN_VISUAL']),
            ('TERMINAL_ORDER', 'SEARCH', ['INSPECT_SEARCH', 'TYPE']),
            ('DOUBLE_OPEN', 'SEARCH', ['OPEN_SEARCH', 'OPEN_VISUAL']),
            ('DOUBLE_SUBMIT', 'SEARCH', ['IME', 'SUBMIT']),
        ]
        for code, assessment, plan in cases:
            self.assertEqual(code, compare_platform.plan_error(dict(assessment=assessment, plan=plan),
                                                                compare_platform.TOOLS))
        self.assertEqual(set(compare_platform.CORRECTIONS), {case[0] for case in cases} | {'FIRST_UNAVAILABLE'})
        home = self.platform_home()
        request = dict(self.token, revision=1, stage='platform', context=home, crops=[])
        for i, content in enumerate(('private garbage', None, '{"plan":["private"],"plan":["WAIT"],"assessment":"SEARCH"}',
                                     '{"plan":["private"],"assessment":"SEARCH"}'), 1):
            self.ark.answer.return_value = dict(ok=True, content=content)
            reply = self.session.call('compare_vision', request)
            self.assertEqual((False, 'model', 'plan', i+1, i), (reply['ok'], reply['error'], reply['issue'],
                                                                 reply['calls'], reply['platformCalls']))
            self.assertEqual('FORMAT' if i<4 else 'UNKNOWN_TOOL', reply['planError'])
            self.assertNotIn('private', json.dumps(reply))
            self.assertNotIn('private', json.dumps(self.ark.logger.call_args.args[0]))
        self.ark.answer.return_value = dict(ok=False, message='private provider failure')
        failed = self.session.call('compare_vision', request)
        self.assertEqual(('provider', 5, 6), (failed['issue'], failed['platformCalls'], failed['calls']))
        self.assertNotIn('planError', failed)
        self.assertEqual('budget', self.session.call('compare_vision', request)['error'])

    def test_platform_correction_is_not_a_permission_and_expires_on_pause(self):
        home = self.platform_home()
        ctx = dict(home, surface='UNKNOWN', tools=['WAIT', 'STOP'], facts=['JD_MAIN_OBSERVED', 'JD_SEARCH_UNCERTAIN'])
        unsafe = dict(assessment='SEARCH', plan=['OPEN_VISUAL'])
        correct = dict(ctx, planError='FIRST_UNAVAILABLE')
        self.assertFalse(self.vision('platform', 1, correct, unsafe, 0)['ok'])
        self.assertEqual('FIRST_UNAVAILABLE', self.vision('platform', 1, ctx, unsafe, 0)['planError'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertTrue(self.control('resume', 3)['ok'])
        self.assertEqual('stale', self.vision('platform', 3, correct, unsafe, 0)['error'])
        self.assertEqual('FIRST_UNAVAILABLE', self.vision('platform', 3, ctx, unsafe, 0)['planError'])
        repeated = self.vision('platform', 3, correct, unsafe, 0)
        self.assertEqual(('FIRST_UNAVAILABLE', 3), (repeated['planError'], repeated['platformCalls']))
        self.assertEqual('stale', self.vision('platform', 3, correct, unsafe, 0)['error'])
        self.assertFalse(self.session.candidates)
        self.assertEqual('rank', self.session.phase)
        with self.assertRaises(ValueError):
            compare_platform.observation('tb', 'q', ctx, 1, 2)

    def test_platform_correction_cannot_overrun_overall_budget(self):
        home = self.platform_home()
        self.session.count = 10
        invalid = self.vision('platform', 1, home, dict(assessment='SEARCH', plan=['TYPE']), 0)
        self.assertEqual((11, 1), (invalid['calls'], invalid['platformCalls']))
        corrected = dict(home, planError=invalid['planError'])
        reply = self.vision('platform', 1, corrected, dict(assessment='SEARCH', plan=['OPEN_SEARCH']), 0)
        self.assertEqual('budget', reply['error'])
        self.assertEqual(2, self.ark.answer.call_count)

    def test_platform_plan_batches_obey_action_boundaries(self):
        for steps in ([], ['TYPE']*2, ['WAIT', 'OPEN_VISUAL'], ['OPEN_VISUAL', 'OPEN_SEARCH'],
                      ['STOP', 'WAIT'], ['TYPE', 'STOP'], ['STOP'], ['TYPE', 'SUBMIT', 'IME'], ['INSPECT_SEARCH', 'OPEN_SEARCH'],
                      ['READ_RESULTS', 'RANK', 'SCROLL'], ['HOME', 'OPEN_SEARCH', 'TYPE', 'IME', 'READ_RESULTS', 'RANK'],
                      [{'tool': 'WAIT'}], 'WAIT'):
            self.assertFalse(compare_platform.valid_plan(dict(assessment='SEARCH', plan=steps), compare_platform.TOOLS))
        self.assertTrue(compare_platform.valid_plan(
            dict(assessment='COLLECT', plan=['READ_RESULTS', 'RANK']), ['READ_RESULTS']))

        self.assertTrue(compare_platform.valid_plan(dict(assessment='STOP', plan=['STOP']), ['STOP']))
        self.assertFalse(compare_platform.valid_plan(dict(assessment='STOP', plan=['TYPE']), ['TYPE']))

    def test_platform_resume_reports_only_admitted_calls(self):
        home = self.platform_home()
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertEqual(0, self.control('resume', 3)['platformCalls'])
        self.assertTrue(self.vision('platform', 3, home, dict(assessment='REOBSERVE', plan=['WAIT']), 0)['ok'])
        self.assertTrue(self.control('pause', 4)['ok'])
        receipt = self.control('resume', 5)
        self.assertEqual((1, 2), (receipt['platformCalls'], receipt['calls']))

    def test_platform_wait_retired_by_pause_and_budget_survives_worker_restart(self):
        home = self.platform_home()
        output = dict(assessment='REOBSERVE', plan=['WAIT'])

        def pause(_):
            self.assertTrue(self.control('pause', 2)['ok'])
            return dict(ok=True, content=json.dumps(output))

        self.ark.answer.side_effect = pause
        self.assertEqual('stale', self.vision('platform', 1, home, output, 0)['error'])
        self.ark.answer.side_effect = None
        self.reset()
        self.token['instance'] = '2'*32
        resumed = self.control('recover', 3)
        self.assertEqual((1, 1, 2), (resumed['platformPlan'], resumed['platformCalls'], resumed['calls']))
        self.assertFalse(self.vision('platform', 3, home, output, 0)['ok'])
        self.assertTrue(self.vision('selection', 3, *self.source())['ok'])
        self.assertFalse(self.vision('platform', 3, home, output, 0)['ok'])
        self.assertTrue(self.control('target', 4)['ok'])
        for n in range(2, 6):
            self.assertEqual(n, self.vision('platform', 4, home, output, 0)['platformCalls'])
        self.assertEqual('budget', self.vision('platform', 4, home, output, 0)['error'])

    def test_platform_accepts_one_masked_search_header_only_when_bound(self):
        home = self.platform_home()
        output = dict(assessment='SEARCH', plan=['OPEN_VISUAL', 'TYPE', 'SUBMIT'])
        home.update(tools=['OPEN_VISUAL', 'WAIT', 'STOP'], facts=['HOME_SELECTED', 'VISUAL', 'VISUAL_BOUND'])
        self.assertFalse(self.vision('platform', 1, home, output, 0)['ok'])
        self.assertFalse(self.vision('platform', 1, home, output, 1)['ok'])  # wrong dimensions
        out = io.BytesIO()
        Image.new('RGB', (640, 112)).save(out, format='JPEG')
        self.image = base64.b64encode(out.getvalue() + b'never-forward').decode()
        uncertain = dict(home, facts=['VISUAL', 'VISUAL_UNCERTAIN'])
        for ctx in (uncertain, dict(home, surface='EDITOR'), dict(home, facts=[])):
            self.assertFalse(self.vision('platform', 1, ctx, output, 1)['ok'])
        self.assertFalse(self.vision('platform', 1, home, output, 2)['ok'])

        def inspect(request):
            self.assertEqual(1, len(request['images']))
            self.assertNotIn(b'never-forward', Path(request['images'][0]).read_bytes())
            return dict(ok=True, content=json.dumps(output))

        self.ark.answer.side_effect = inspect
        self.assertEqual(output['plan'], self.vision('platform', 1, home, output, 1)['plan'])
        self.assertFalse(Path(self.ark.answer.call_args.args[0]['images'][0]).exists())

    def test_editor_and_result_recovery_use_one_restricted_search_image(self):
        self.platform_home()
        out = io.BytesIO()
        Image.new('RGB', (640, 112)).save(out, format='JPEG')
        self.image = base64.b64encode(out.getvalue()).decode()
        for surface, facts, tool in (
            ('EDITOR', ['SEARCH_SENT', 'FIELD', 'EMPTY'], 'TYPE'),
            ('RESULTS', ['SUBMITTED', 'RESULT_CARDS'], 'READ_RESULTS'),
        ):
            ctx = dict(surface=surface, facts=facts + ['SEARCH_HEADER'], tools=['WAIT', 'STOP', tool], history=[])
            output = dict(assessment='VERIFY', plan=[tool])
            for invalid in [dict(ctx, surface='HOME'), dict(ctx, tools=['OPEN_VISUAL']),
                            dict(ctx, facts=['SEARCH_HEADER']), dict(ctx, tools=ctx['tools'] + ['HOME'])]:
                self.assertFalse(self.vision('platform', 1, invalid, output, 1)['ok'])
            self.assertFalse(self.vision('platform', 1, ctx, output, 0)['ok'])
            self.assertFalse(self.vision('platform', 1, ctx, output, 2)['ok'])
            reply = self.vision('platform', 1, ctx, output, 1)
            self.assertEqual([tool], reply['plan'])
            request = self.ark.answer.call_args.args[0]
            self.assertEqual(1, len(request['images']))
            self.assertEqual(ctx['tools'], request['schema']['properties']['plan']['items']['enum'])
            self.assertIn('搜索栏', request['instructions'])
            self.assertEqual('LENGTH', self.vision('platform', 1, ctx, dict(output, plan=[tool, 'WAIT']), 1)['planError'])

    def test_platform_turn_after_more_only_before_candidates_are_issued(self):
        self.platform_home()
        cards = [dict(id=i, title='X201', shop='店') for i in range(1, 5)]
        context = dict(source=self.session.source_selection, cards=cards)
        ranked = dict(items=[dict(id=i, match='near', reason='待核', evidence='X201', needsEvidence=True)
                             for i in range(1, 5)])
        self.token.update(toolPlan=1, allowRead=True)
        self.assertTrue(self.vision('rank', 1, context, dict(ranked, nextAction='MORE'), 3)['ok'])
        del self.token['toolPlan'], self.token['allowRead']
        results = dict(surface='RESULTS', facts=['QUERY_MATCH', 'FOUR_TO_SEVEN', 'SCROLLABLE'],
                       tools=['SCROLL', 'RANK'], history=[dict(tool='RANK', outcome='MORE')])
        output = dict(assessment='COLLECT', plan=['SCROLL', 'READ_RESULTS', 'RANK'])
        self.assertTrue(self.vision('platform', 1, results, output, 0)['ok'])
        self.assertTrue(self.vision('rank', 1, context, ranked, 3)['ok'])
        self.assertFalse(self.vision('platform', 1, results, output, 0)['ok'])

    def test_jd_popup_uses_only_facts_and_receipts_then_binds_to_ranked_candidate(self):
        self.assertEqual(1, self.admit()['popupPlan'])
        ad = dict(surface='POPUP', candidate=0, facts=['RESULTS', 'AD_LABEL', 'CLOSE_LABEL', 'AD_CLOSE'],
                  tools=['WAIT', 'DISMISS_AD', 'STOP'], history=[])
        wait = dict(assessment='REOBSERVE', plan=['WAIT'])
        self.assertFalse(self.vision('popup', 0, ad, wait, 0)['ok'])
        source = self.vision('selection', 0, *self.source())['result']
        self.control('target', 1)
        self.ark.answer.reset_mock()
        for changed in (dict(candidate=1), dict(candidate=False), dict(surface='HOME'), dict(query='X201'),
                        dict(facts=['RESULTS', 'CLOSE_LABEL']), dict(facts=ad['facts']+['MULTIPLE']),
                        dict(facts=ad['facts']+['CLOSE_ATTEMPTED']), dict(history=[dict(tool='WAIT', outcome='text')]),
                        dict(tools=['STOP', 'TYPE']), dict(visible=['广告'])):
            self.assertFalse(self.vision('popup', 1, dict(ad, **changed), wait, 0)['ok'])
        self.assertFalse(self.vision('popup', 1, ad, wait, 1)['ok'])
        self.ark.answer.assert_not_called()
        self.assertEqual(['WAIT'], self.vision('popup', 1, ad, wait, 0)['plan'])
        close = dict(assessment='RECOVER', plan=['DISMISS_AD'])
        fresh = dict(ad, tools=['DISMISS_AD', 'STOP'], history=[dict(tool='WAIT', outcome='UNCHANGED')])
        answer = self.vision('popup', 1, fresh, close, 0)
        self.assertEqual((3, 2, close['plan']), (answer['calls'], answer['platformCalls'], answer['plan']))
        req = self.ark.answer.call_args.args[0]
        self.assertEqual(('compare_popup', [], 5000), (req['role'], req['images'], req['request_budget_ms']))
        self.assertEqual(dict(fresh, site='jd', turnsLeft=4, callsLeft=9), req['input'])
        self.assertEqual(fresh['tools'], req['schema']['properties']['plan']['items']['enum'])
        cards = [dict(id=1, title='X201跑鞋', shop='官方旗舰店')]
        ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='X201', needsEvidence=True)])
        self.assertTrue(self.vision('rank', 1, dict(source=source, cards=cards), ranked)['ok'])
        self.assertFalse(self.vision('popup', 1, fresh, close, 0)['ok'])
        self.assertFalse(self.vision('popup', 1, dict(fresh, candidate=2), close, 0)['ok'])
        sku = dict(ad, candidate=1, facts=['PRODUCT', 'SKU_OPTIONS'], tools=['READ_SKU', 'STOP'])
        read = dict(assessment='VERIFY', plan=['READ_SKU'])
        self.assertFalse(self.vision('platform', 1, sku, read, 0)['ok'])
        self.assertEqual(read['plan'], self.vision('popup', 1, sku, read, 0)['plan'])
        self.assertEqual('panel', self.session.phase)
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.session.issued)
        self.assertFalse(compare_platform.valid_plan(read, ['READ_SKU']))

    def test_jd_product_coupon_is_claimed_once_only_when_offered(self):
        self.assertEqual(1, self.admit()['couponClaim'])
        source = self.vision('selection', 0, *self.source())['result']
        self.control('target', 1)
        cards = [dict(id=1, title='X201跑鞋', shop='官方旗舰店')]
        ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='X201', needsEvidence=True)])
        self.assertTrue(self.vision('rank', 1, dict(source=source, cards=cards), ranked)['ok'])
        coupon = dict(surface='POPUP', candidate=1, facts=['PRODUCT', 'CLOSE_LABEL', 'COUPON_CLAIM'],
                      tools=['WAIT', 'CLAIM_COUPON', 'STOP'], history=[])
        claim = dict(assessment='RECOVER', plan=['CLAIM_COUPON'])
        self.ark.answer.reset_mock()
        for changed in (dict(candidate=0), dict(facts=['RESULTS', 'CLOSE_LABEL', 'COUPON_CLAIM']),
                        dict(facts=['PRODUCT', 'CLOSE_LABEL']), dict(tools=['WAIT', 'STOP']),
                        dict(facts=coupon['facts']+['CLAIM_ATTEMPTED']), dict(facts=coupon['facts']+['MULTIPLE'])):
            ctx = dict(coupon, **changed)
            if 'CLAIM_COUPON' not in ctx['tools'] and 'COUPON_CLAIM' not in ctx['facts']:
                continue
            self.assertFalse(self.vision('popup', 1, ctx, claim, 0)['ok'])
        self.ark.answer.assert_not_called()
        reply = self.vision('popup', 1, coupon, claim, 0)
        self.assertEqual(['CLAIM_COUPON'], reply['plan'])
        self.assertIn('用户已同意自动领取', self.ark.answer.call_args.args[0]['instructions'])
        after = dict(coupon, facts=['PRODUCT', 'CLOSE_LABEL', 'CLAIM_ATTEMPTED'], tools=['WAIT', 'STOP'],
                     history=[dict(tool='CLAIM_COUPON', outcome='SENT')])
        self.assertEqual(['WAIT'], self.vision('popup', 1, after, dict(assessment='REOBSERVE', plan=['WAIT']), 0)['plan'])
        self.assertNotIn('用户已同意自动领取', self.ark.answer.call_args.args[0]['instructions'])

    def test_coupon_claim_switch_withdraws_the_tool(self):
        with mock.patch.dict(os.environ, {'DP_COUPON_CLAIM': '0'}):
            self.assertNotIn('couponClaim', self.admit())
            source = self.vision('selection', 0, *self.source())['result']
            self.control('target', 1)
            cards = [dict(id=1, title='X201跑鞋', shop='官方旗舰店')]
            ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='X201', needsEvidence=True)])
            self.vision('rank', 1, dict(source=source, cards=cards), ranked)
            coupon = dict(surface='POPUP', candidate=1, facts=['PRODUCT', 'COUPON_CLAIM'],
                          tools=['CLAIM_COUPON', 'STOP'], history=[])
            self.assertFalse(self.vision('popup', 1, coupon, dict(assessment='RECOVER', plan=['CLAIM_COUPON']), 0)['ok'])

    def test_taobao_popup_uses_the_admitted_site_and_no_raw_screen_text(self):
        self.admit(source='jd', target='tb')
        self.vision('selection', 0, *self.source())
        self.control('target', 1)
        ctx = dict(surface='POPUP', candidate=0, facts=['RESULTS', 'AD_LABEL', 'CLOSE_LABEL', 'AD_CLOSE'],
                   tools=['WAIT', 'DISMISS_AD', 'STOP'], history=[])
        close = dict(assessment='RECOVER', plan=['DISMISS_AD'])
        self.assertFalse(self.vision('popup', 1, ctx, close, 0)['ok'])
        self.token.update(cartVision=1)
        self.assertEqual(['DISMISS_AD'], self.vision('popup', 1, ctx, close, 0)['plan'])
        request = self.ark.answer.call_args.args[0]
        self.assertIn('淘宝', request['instructions'])
        self.assertEqual('tb', request['input']['site'])
        self.assertFalse(request['images'])
        self.assertFalse(self.vision('popup', 1, dict(ctx, site='jd'), close, 0)['ok'])

    def test_popup_rejects_multi_step_and_disallowed_actions_and_shares_platform_limit(self):
        self.admit()
        self.vision('selection', 0, *self.source())
        self.control('target', 1)
        ctx = dict(surface='POPUP', candidate=0, facts=['SEARCH'], tools=['WAIT', 'STOP'], history=[])
        for n, (plan, reason) in enumerate([(['WAIT', 'DISMISS_AD'], 'LENGTH'), (['DISMISS_AD'], 'FIRST_UNAVAILABLE'),
                                            (['SCROLL'], 'UNKNOWN_TOOL'), (['READ_SKU'], 'FIRST_UNAVAILABLE')], 1):
            reply = self.vision('popup', 1, ctx, dict(assessment='REOBSERVE', plan=plan), 0)
            self.assertEqual((False, n, reason), (reply['ok'], reply['platformCalls'], reply['planError']))
            self.assertNotIn('plan', reply)
        stop = dict(assessment='STOP', plan=['STOP'])
        corrected = dict(ctx, planError='FIRST_UNAVAILABLE')
        generic = dict(surface='UNKNOWN', facts=[], tools=['STOP'], history=[], planError='FIRST_UNAVAILABLE')
        self.assertFalse(self.vision('platform', 1, generic, stop, 0)['ok'])
        self.assertEqual(['STOP'], self.vision('popup', 1, corrected, stop, 0)['plan'])
        self.assertEqual('budget', self.vision('popup', 1, ctx, stop, 0)['error'])
        self.assertEqual('budget', self.vision('platform', 1, generic, stop, 0)['error'])

    def test_jd_identity_only_compares_ranked_card_to_current_product(self):
        self.assertEqual(1, self.admit()['identityPlan'])
        context = dict(id=1, visible=['卡骆驰 215014', '深蓝色 40'], sheet=True)
        verdict = dict(verdict='MATCH')
        self.assertFalse(self.vision('page_identity', 0, context, verdict)['ok'])
        source = self.vision('selection', 0, *self.source())['result']
        self.control('target', 1)
        cards = [dict(id=1, title='卡骆驰 215014 黑色 43 420元', shop='官方旗舰店')]
        ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='215014', needsEvidence=True)])
        self.assertTrue(self.vision('rank', 1, dict(source=source, cards=cards), ranked)['ok'])
        self.ark.answer.reset_mock()
        for changed in (dict(id=2), dict(id=True), dict(visible=['配送至']), dict(sheet=1),
                        dict(source=source), dict(x=3), dict(visible=['a']*33)):
            self.assertFalse(self.vision('page_identity', 1, dict(context, **changed), verdict)['ok'])
        self.assertFalse(self.vision('page_identity', 1, context, verdict, 1)['ok'])
        self.ark.answer.assert_not_called()
        result = self.vision('page_identity', 1, context, verdict)
        self.assertEqual(verdict, result['result'])
        self.assertEqual(3, result['calls'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual('compare_page_identity', request['role'])
        self.assertEqual(2, len(request['images']))
        self.assertEqual(dict(title=cards[0]['title'], shop=cards[0]['shop'], visible=context['visible']), request['input'])
        self.assertFalse(self.vision('page_identity', 1, context, verdict)['ok'])
        self.assertEqual('panel', self.session.phase)
        self.assertIsNone(self.session.plan)
        self.assertIsNone(self.session.chosen)
        self.assertFalse(self.control('prepare', 1, kind='check', candidate=1, target='jd',
                                      qty=1, operation='e'*32)['ok'])
        extra = self.vision('page_identity', 1, dict(context, sheet=False), dict(verdict='MATCH', action='click'))
        self.assertFalse(extra['ok'])
        self.assertIsNone(self.session.plan)

    def test_navigation_replan_is_fenced_read_only_and_carries_no_cart_or_query(self):
        reply = self.admit()
        self.assertEqual((1, 1), (reply['navigationPlan'], reply['reviewPlan']))
        source = self.vision('selection', 0, *self.source())['result']
        home = dict(surface='home', binding='none', ocrSearch=False, homeSelected=True)
        self.assertFalse(self.vision('navigation', 0, home, {}, 0)['ok'])
        self.assertTrue(self.control('target', 1)['ok'])
        self.assertFalse(self.vision('navigation', 1, dict(home, title='sensitive'), {}, 0)['ok'])
        self.assertFalse(self.vision('navigation', 1, home, {}, 1)['ok'])
        again = self.vision('navigation', 1, home, dict(nextAction='OBSERVE_AGAIN'), 0)
        self.assertEqual('OBSERVE_AGAIN', again['nextAction'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual([], request['images'])
        self.assertNotIn('OPEN_SEARCH', request['schema']['properties']['nextAction']['enum'])
        self.assertNotIn('source', request['input'])
        home.update(binding='search_bar', ocrSearch=True)
        action = self.vision('navigation', 1, home, dict(nextAction='OPEN_SEARCH'), 0)
        self.assertEqual('OPEN_SEARCH', action['nextAction'])
        self.assertEqual('OBSERVE_AGAIN', self.ark.answer.call_args.args[0]['input']['previousAction'])
        self.assertEqual('rank', self.session.phase)
        self.assertFalse(self.session.candidates)
        self.assertFalse(self.vision('navigation', 1, home, dict(nextAction='OPEN_SEARCH'), 0)['ok'])
        self.assertEqual(source, self.session.source_selection)

    def test_unbound_navigation_and_extra_fields_are_rejected(self):
        self.admit()
        self.vision('selection', 0, *self.source())
        self.control('target', 1)
        old = dict(surface='old_results', binding='back', ocrSearch=False, homeSelected=False)
        result = self.vision('navigation', 1, old, dict(nextAction='RETURN', x=5), 0)
        self.assertFalse(result['ok'])
        self.assertEqual('rank', self.session.phase)
        self.assertFalse(self.vision('navigation', 1, old, dict(nextAction='RETURN'), 0)['ok'])

    def test_independent_review_releases_lease_first_and_never_replays(self):
        self.mapped_plan()
        row, source = self.source()
        row.update(source=source, rowSpec='曜石黑')
        item = dict(item='X201', shop='商场', origin='selected', specs=['曜石黑'], qty=1, match='same',
                    identity='same', equivalent=True, reason='勾选曜石黑', evidence='型号相同',
                    dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='图示黑色')])
        self.assertTrue(self.vision('cart_match', 1, row, item, 3)['ok'])
        prices = dict(sourceCents=10000, targetCents=9900)
        self.assertFalse(self.control('review', 1, **prices)['ok'])
        reply = self.control('stop', 2, review=True)
        self.assertTrue(reply['ok'])
        self.assertEqual('idle', self.status()['state'])
        self.assertFalse(self.control('review', 2, sourceCents=-1, targetCents=500)['ok'])
        self.assertFalse(self.control('review', 3, **prices)['ok'])
        pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(pool.shutdown)

        def answer(_request):
            # A separate worker thread can read the lease while the model is running.
            self.assertEqual('idle', pool.submit(self.status).result(timeout=2)['state'])
            return dict(ok=True, content=json.dumps(dict(verdict='SPEC')))

        self.ark.answer.side_effect = answer
        result = self.control('review', 2, **prices)
        self.assertEqual('SPEC', result['verdict'])
        self.assertEqual(6, result['calls'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual('compare_review', request['role'])
        self.assertNotIn('match', request['input']['target'])
        self.assertNotIn('reason', request['input']['source'])
        self.assertFalse(request['images'])
        self.assertFalse(self.control('review', 2, **prices)['ok'])
        self.assertEqual(reply, self.control('stop', 2, review=True))
        self.assertFalse(self.control('review', 2, **prices)['ok'])

    def test_target_cart_title_appends_a_fourth_crop_and_preserves_source(self):
        self.mapped_plan()
        row, source = self.source()
        row.update(source=source, rowSpec='曜石黑', detailTitles=['X201 跑鞋'])
        item = dict(item='X201', shop='商场', origin='selected', specs=['曜石黑'], qty=1, match='same',
                    identity='same', equivalent=True, reason='勾选曜石黑', evidence='型号相同',
                    dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='图示黑色')])
        self.assertEqual('images', self.vision('cart_match', 1, row, item, 3)['error'])
        changed = dict(row, source=dict(source, qty=2))
        self.assertEqual('selection', self.vision('cart_match', 1, changed, item, 4)['error'])
        reply = self.vision('cart_match', 1, row, item, 4)
        self.assertEqual((5, 'same'), (reply['calls'], reply['result']['match']))
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(4, len(request['images']))
        self.assertIn('第四张图是从目标平台购物车该行进入的商品详情标题', request['instructions'])
        self.assertIn('第三张是点开该行灰色规格箭头后的面板', request['instructions'])

    def test_target_without_current_price_is_read_only_despite_prior_checkpoint(self):
        self.admit()
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.control('heartbeat', 0, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=2))['ok'])
        self.assertEqual(('off', False), (self.status()['add'], self.status()['check']))
        self.assertNotIn('firstCents', self.status()['checkpoint'])

    def test_offline_stop_is_idempotent_after_restart_and_cannot_stop_a_new_task(self):
        self.admit()
        self.control('pause', 1)
        reply = self.control('stop', 2)
        self.reset()
        self.assertTrue(self.admit(task='b'*32)['ok'])
        self.assertEqual(reply, self.control('stop', 2))
        self.assertFalse(self.control('stop', 3)['ok'])
        self.assertEqual('b'*32, self.status()['task'])
        self.assertTrue(self.control('stop', 1, task='b'*32)['ok'])
        self.assertTrue(self.admit(task='c'*32)['ok'])

    def test_after_five_minutes_paused_the_old_stop_can_still_be_acknowledged(self):
        self.admit()
        self.control('pause', 1)
        self.clock = 298
        self.reset()
        self.assertEqual('interrupted', self.status()['state'])
        self.clock = 300
        self.assertEqual('idle', self.status()['state'])
        self.assertTrue(self.control('stop', 2)['ok'])

    def test_worker_distinguishes_chat_queue_connection_and_comparison(self):
        worker = Worker.__new__(Worker)
        worker.compare = self.session
        worker.host = Mock()
        for owner, task, status in [('offline', '', {}), ('queued', 'q', dict(ready=True, queued_task_ids=['q'])),
                                    ('chat', 'c', dict(ready=True, active_task_id='c'))]:
            worker.host.status.return_value = json.dumps(status)
            reply = json.loads(worker.call('compare_status', [self.token]))
            self.assertEqual((owner, task), (reply['owner'], reply['ownerTask']))
            self.assertEqual('busy', json.loads(worker.call('start_compare', [self.token]))['error'])
        self.admit()
        self.assertEqual('chat', json.loads(worker.call('compare_status', [self.token]))['owner'])
        worker.host.status.return_value = json.dumps(dict(ready=True))
        self.assertEqual('interrupted', json.loads(worker.call('compare_status', [self.token]))['owner'])
        self.assertIsNone(json.loads(worker.call('status', [])).get('active_task_id'))

    def test_recover_rechecks_source_without_resetting_shared_budget(self):
        self.admit()
        self.clock = 10
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.assertTrue(self.control('target', 1)['ok'])
        self.clock = 20
        self.reset()
        self.clock = 40
        self.reset()
        self.assertEqual(160000, self.status()['remainingMs'])
        self.token['instance'] = '2'*32
        self.assertEqual(160000, self.control('recover', 2)['sideMs'])
        self.clock = 45
        self.assertTrue(self.vision('selection', 2, *self.source())['ok'])
        self.assertTrue(self.control('target', 3)['ok'])
        self.assertEqual(155000, self.status()['sideMs'])

    def test_user_can_reallow_add_once_after_cold_resume_on_the_target_side(self):
        # Run 12-30 (water fountain): auto-add stayed off after the resume with no way back.
        self.admit(add='near', check=True)
        self.clock = 10
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        self.clock = 20
        self.reset()
        self.clock = 30
        self.token['instance'] = '2'*32
        self.assertEqual('off', self.control('recover', 2, add='near', check=True)['add'])
        self.assertEqual('off', self.session.add)
        quote = dict(step='OPEN', seq=2, firstCents=5000, firstAt=31)
        # Not on the source side, before the product was checked again.
        self.assertTrue(self.control('pause', 3)['ok'])
        self.assertFalse(self.control('resume', 4, allowAdd=True, checkpoint=quote)['ok'])
        self.assertTrue(self.control('resume', 4)['ok'])
        self.assertTrue(self.vision('selection', 4, *self.source())['ok'])
        self.assertTrue(self.control('target', 5, checkpoint=quote)['ok'])
        self.assertTrue(self.control('pause', 6)['ok'])
        # Needs a verified source price.
        self.assertFalse(self.control('resume', 7, allowAdd=True, checkpoint=dict(quote, firstCents=0))['ok'])
        granted = self.control('resume', 7, allowAdd=True, checkpoint=quote)
        self.assertEqual(1, granted['addAllowed'])
        self.assertEqual(('near', True), (self.session.add, self.session.check))
        # Only once, and a plain resume never grants it.
        self.assertTrue(self.control('pause', 8)['ok'])
        self.assertNotIn('addAllowed', self.control('resume', 9))
        self.assertTrue(self.control('pause', 10)['ok'])
        self.assertFalse(self.control('resume', 11, allowAdd=True, checkpoint=quote)['ok'])

    def test_allow_add_is_never_accepted_without_a_cold_resume(self):
        self.admit(add='off', check=False)
        self.assertTrue(self.vision('selection', 0, *self.source())['ok'])
        quote = dict(step='OPEN', seq=1, firstCents=5000, firstAt=1)
        self.assertTrue(self.control('target', 1, checkpoint=quote)['ok'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertFalse(self.control('resume', 3, allowAdd=True, checkpoint=quote)['ok'])
        self.assertEqual('off', self.session.add)

    def test_confirm_source_before_search_in_both_directions(self):
        for i, (origin, destination) in enumerate([('jd', 'tb'), ('tb', 'jd')]):
            self.token['task'] = '%032x' % (i+10)
            self.assertTrue(self.admit(source=origin, target=destination)['ok'])
            row, selection = self.source()
            source = self.vision('selection', 0, row, selection)['result']
            self.assertIn('京东' if origin == 'jd' else '淘宝', self.ark.answer.call_args.args[0]['instructions'])
            self.assertTrue(self.control('pause', 1)['ok'])
            self.assertFalse(self.control('target', 2)['ok'])
            self.assertTrue(self.control('resume', 2)['ok'])
            quote = dict(step='OPEN', seq=1, firstCents=5000, firstAt=1)
            self.assertTrue(self.control('target', 3, checkpoint=quote)['ok'])
            self.assertEqual('rank', self.session.phase)
            self.assertFalse(self.vision('cart_match', 3, dict(row, source=source), {})['ok'])
            self.assertIsNone(self.session.plan)
            self.assertTrue(self.control('stop', 4)['ok'])

    def test_cart_picture_goes_first_and_ids_cannot_invent_a_control(self):
        self.assertEqual(1, self.admit()['cartVision'])
        cells = [dict(id=i, text=text, kind=kind, x=100, y=100*i)
                 for i, (text, kind) in enumerate([('', 'checked'), ('国家补贴 手机', 'text'),
                                                   ('蓝色 256G', 'arrow')], 1)]
        scene = dict(attempt=1, cells=cells)
        result = dict(action='OPEN_SPEC', mark=1, title=2, spec=3)
        self.assertFalse(self.vision('cart_locate', 0, scene, result, 1)['ok'])
        self.token.update(cartVision=1)
        self.assertFalse(self.vision('cart_locate', 0, scene, result, 2)['ok'])
        self.assertFalse(self.vision('cart_locate', 0, dict(scene, cells=[dict(cells[0], text='送至地址')]), result, 1)['ok'])
        self.assertFalse(self.ark.answer.called)
        self.assertEqual(result, self.vision('cart_locate', 0, scene, result, 1)['result'])
        for invalid in (dict(result, spec=2), dict(result, qty=2), dict(result, action='ADD'),
                        dict(result, mark=True), dict(result, x=2), dict(result, action='READ_ROW')):
            receipt = self.vision('cart_locate', 0, scene, invalid, 1)
            self.assertEqual(dict(action='REOBSERVE'), receipt['result'])
        self.assertEqual('selection', self.session.phase)
        self.assertIsNone(self.session.source_selection)
        self.assertFalse(self.control('target', 1)['ok'])

    def test_row_summary_uses_independent_evidence_without_opening_detail(self):
        self.admit(source='jd', target='tb')
        self.token.update(cartVision=1)
        row, item = self.source()
        row.update(rowOnly=True, selected=['黑色'])
        self.assertFalse(self.vision('selection', 0, row, item, 1)['ok'])
        self.assertFalse(self.vision('selection', 0, dict(row, selected=['默认']), item)['ok'])
        self.assertEqual(item, self.vision('selection', 0, row, item)['result'])
        prompt = self.ark.answer.call_args.args[0]['instructions']
        self.assertIn('摘要近照', prompt)
        self.assertNotIn('点开灰色规格箭头后的面板', prompt)

    def visual_candidate(self, priced=False, candidates=1, **admission):
        self.admit(**admission)
        self.token.update(cartVision=1)
        item = self.vision('selection', 0, *self.source())['result']
        quote = dict(step='OPEN', seq=1, firstCents=5000, firstAt=1) if priced else {}
        self.assertTrue(self.control('target', 1, checkpoint=quote)['ok'])
        card = dict(title='X201 跑鞋', shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='X201', reason='待核')
        cards = [dict(id=i+1, **card) for i in range(candidates)]
        rank = self.vision('rank', 1, dict(source=item, cards=cards),
                           dict(items=[dict(pick, id=c['id']) for c in cards]))
        return dict(source=item, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)

    def test_covered_product_read_is_judged_by_the_model_and_only_names_a_step(self):
        # Run 12-30 15:33: JD's own 采销直播 window over the gallery; the user could not move it.
        self.visual_candidate()
        self.assertEqual(1, self.session._admission()['coverPlan'])
        ask = dict(field='商品主图', overlay=[770, 152, 974, 317], closable=True,
                   choices=['READ_AROUND', 'CLOSE', 'WAIT', 'ASK_USER'], attempt=1)
        answer = dict(action='READ_AROUND', reason='左侧主图和标题完整')
        reply = self.vision('cover', 1, ask, answer, 1)
        self.assertEqual(answer, reply['result'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(ask['choices'], request['schema']['properties']['action']['enum'])
        self.assertIn('不返回坐标', request['instructions'])
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.session.issued)
        # A close step only for a verified close control; ASK_USER is always offered.
        for bad in (dict(ask, closable=False), dict(ask, choices=['READ_AROUND', 'CLOSE']),
                    dict(ask, field='购物车'), dict(ask, overlay=[0, 0, 0, 0]), dict(ask, x=1)):
            self.assertFalse(self.vision('cover', 1, bad, answer, 1)['ok'])
        self.assertEqual(dict(action='REOBSERVE'),
                         self.vision('cover', 1, ask, dict(action='TAP', reason='x'), 1)['result'])
        self.assertEqual('CLOSE', self.vision('cover', 1, ask, dict(action='CLOSE', reason='直播小窗'), 1)['result']['action'])
        self.assertTrue(self.vision('cover', 1, ask, answer, 1)['ok'])
        # Bounded per candidate.
        self.assertFalse(self.vision('cover', 1, ask, answer, 1)['ok'])

    def test_cover_steps_need_the_target_page_and_the_switch(self):
        self.admit()
        self.token.update(cartVision=1)
        ask = dict(field='商品主图', overlay=[770, 152, 974, 317], closable=False,
                   choices=['READ_AROUND', 'WAIT', 'ASK_USER'], attempt=1)
        self.assertFalse(self.vision('cover', 0, ask, dict(action='READ_AROUND', reason='x'), 1)['ok'])
        with mock.patch.dict(os.environ, {'DP_COVER_PLAN': '0'}):
            self.assertNotIn('coverPlan', self.session._admission())

    def test_picker_allowance_is_earned_only_by_admitted_reads_and_survives_resume(self):
        for bad in (True, '4', 5, -1):
            self.assertFalse(self.admit(pickerReadBudget=bad)['ok'])
        self.assertFalse(self.admit(mode='cartSku', pickerReadBudget=4)['ok'])
        self.visual_candidate(priced=True, candidates=2, pickerReadBudget=4)
        self.assertEqual((11, 0, 4), (self.session.call_limit, self.status()['pickerReads'],
                                       self.status()['pickerReadBudget']))
        ctx = dict(id=1, visible=[], options=['黑色'], picked=[])
        read = dict(action='READY', option=1)
        for invalid in (1, 'true', None):
            reply = self.vision('sku_view', 1, dict(ctx, stockConflict=invalid), read, 1)
            self.assertEqual('scope', reply['error'])
        self.assertEqual(0, self.status()['pickerReads'])
        reply = self.vision('sku_view', 1, dict(ctx, stockConflict=True), read, 1)
        self.assertEqual((1, read), (reply['pickerReads'], reply['result']))
        self.assertIn('当前选中目标规格', self.ark.answer.call_args.args[0]['instructions'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertEqual(1, self.control('resume', 3)['pickerReads'])
        for n in range(2, 6):
            reply = self.vision('sku_view', 3, ctx, read, 1)
            self.assertEqual(min(n, 4), reply['pickerReads'])
        self.assertEqual(15, self.session.call_limit)
        skipped = self.control('skip', 4)
        self.assertEqual((4, 7), (skipped['pickerReads'], skipped['calls']))
        for n in range(8, 12):
            self.assertEqual(n, self.vision('sku_view', 4, dict(ctx, id=2), read, 1)['calls'])
        self.assertEqual(0, self.session.platform_calls)
        self.assertFalse(self.session.issued)
        self.assertTrue(self.control('pause', 5)['ok'])
        self.reset()
        self.assertTrue(self.status()['canRecover'])
        reply = self.control('recover', 6, instance='2'*32)
        self.assertEqual((4, 11, 'off', 15), (reply['pickerReads'], reply['calls'], reply['add'], self.session.call_limit))

    def test_picker_does_not_expand_old_budget_or_exceed_negotiated_limit(self):
        for budget in (0, 4):
            self.visual_candidate(**({'pickerReadBudget': budget} if budget else {}))
            if not budget:
                self.assertNotIn('pickerReadBudget', self.status())
            context = dict(id=1, visible=[], options=[], picked=[])
            for count in range(3, 12 + budget):
                reply = self.vision('sku_view', 1, context, dict(action='REOBSERVE', option=0), 1)
                self.assertEqual(count, reply['calls'])
            self.assertEqual('budget', self.vision('sku_view', 1, context, {}, 1)['error'])
            self.assertEqual(11 + budget, self.session.call_limit)
            self.assertTrue(self.control('stop', 2)['ok'])
            self.token.update(task='b'*32)

    def test_authorized_detail_summary_cannot_bypass_picker_with_inspect(self):
        self.visual_candidate(priced=True)
        ctx = dict(id=1, inline=True, sheet=True, visible=['已选黑色'], attempt=1,
                   choices=['OPEN_ADD_PICKER', 'INSPECT', 'SKIP'], entry='plain', sought=False,
                   toolbar=False, detailPicker=True)
        inspect = dict(action='INSPECT', verdict='MATCH')
        self.assertEqual('OPEN_ADD_PICKER', self.vision('sku_entry', 1, ctx, inspect)['result']['action'])
        for bad in (dict(inspect, verdict='UNKNOWN'), dict(inspect, verdict='DIFFERENT'), dict(inspect, x=5)):
            self.assertEqual('REOBSERVE', self.vision('sku_entry', 1, ctx, bad)['result']['action'])
        request = self.ark.answer.call_args.args[0]
        self.assertEqual(['OPEN_ADD_PICKER', 'SKIP'], request['input']['choices'])
        self.assertEqual(request['input']['choices'], request['schema']['properties']['action']['enum'])
        self.assertEqual('OPEN_ADD_PICKER', self.vision('sku_entry', 1, ctx,
                         dict(inspect, action='OPEN_ADD_PICKER'))['result']['action'])
        sheet = dict(ctx, inline=False, entry='sheet', choices=['INSPECT', 'SKIP'])
        self.assertEqual(inspect, self.vision('sku_entry', 1, sheet, inspect)['result'])
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.session.issued)

    def test_source_and_target_use_only_the_checkout_quantity(self):
        self.admit(observeCart=True)
        self.token.update(cartVision=1)
        row, item = self.source()
        row['qty'] = 3
        self.assertFalse(self.vision('selection', 0, dict(row, qty=0), item)['ok'])
        self.assertFalse(self.vision('selection', 0, dict(row, qty=True), item)['ok'])
        source = self.vision('selection', 0, row, dict(item, qty=201))['result']
        self.assertEqual(3, source['qty'])
        request = self.ark.answer.call_args.args[0]
        self.assertNotIn('qty', request['schema']['properties'])
        self.assertNotIn('qty', request['schema']['required'])
        self.assertIn('底部结算栏', request['instructions'])
        self.assertEqual(3, self.session.source_selection['qty'])
        self.assertTrue(self.control('target', 1)['ok'])
        card = dict(title='X201 跑鞋', shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='X201', reason='待核')
        rank = self.vision('rank', 1, dict(source=source, cards=[dict(id=1, **card)]), dict(items=[pick]))
        ctx = dict(source=source, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)
        same = dict(match='same', specs=['曜石黑'], identity='same', evidence='X201', reason='黑色',
                    dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='对应')],
                    equivalent=True, shop='运动旗舰店', item='X201')
        self.assertTrue(self.vision('panel', 1, ctx, dict(same, optionIds=[1]))['ok'])
        target = dict(row, source=source, rowSpec='曜石黑', shop='运动旗舰店')
        reply = self.vision('cart_match', 1, target, dict(same, origin='selected'), 3)
        self.assertEqual(3, reply['result']['qty'])
        self.assertTrue(reply['result']['equivalent'])
        self.assertNotIn('qty', self.ark.answer.call_args.args[0]['schema']['properties'])
        changed = self.vision('cart_match', 1, dict(target, qty=4), dict(same, origin='selected', qty=3), 3)
        self.assertEqual(4, changed['result']['qty'])
        self.assertFalse(changed['result']['equivalent'])

    def test_picker_observation_only_selects_current_ids_and_cannot_authorize_add(self):
        self.visual_candidate(priced=True)
        ctx = dict(id=1, visible=['颜色', '尺码'], options=['42.5', '44.5'], picked=[])
        select = dict(action='PICK', option=2)
        self.assertFalse(self.vision('sku_view', 1, dict(ctx, id=2), select, 1)['ok'])
        self.assertFalse(self.vision('sku_view', 1, dict(ctx, options=['收货地址']), select, 1)['ok'])
        self.assertEqual(select, self.vision('sku_view', 1, ctx, select, 1)['result'])
        for bad in (dict(select, option=3), dict(select, action='ADD'), dict(select, x=100), dict(select, option=True)):
            self.assertEqual('REOBSERVE', self.vision('sku_view', 1, ctx, bad, 1)['result']['action'])
        for action in ('SCROLL', 'OUT', 'READY'):
            value = dict(action=action, option=0)
            self.assertEqual(value, self.vision('sku_view', 1, ctx, value, 1)['result'])
        self.assertIsNone(self.session.plan)
        self.assertIsNone(self.session.audit)

    def test_entry_only_uses_offered_actions_and_a_bound_candidate(self):
        self.visual_candidate()
        ctx = dict(id=1, inline=True, sheet=True, visible=['运动鞋'], attempt=1,
                   choices=['OPEN_ADD_PICKER', 'INSPECT', 'SKIP'])
        select = dict(action='OPEN_ADD_PICKER', verdict='MATCH')
        self.assertFalse(self.vision('sku_entry', 1, dict(ctx, id=2), select)['ok'])
        self.assertFalse(self.vision('sku_entry', 1, dict(ctx, choices=['ADD', 'SKIP']), select)['ok'])
        for bad in (dict(select, action='ADD'), dict(select, action='OPEN_SPEC'),
                    dict(select, verdict='UNKNOWN'), dict(select, coord=100)):
            self.assertEqual('REOBSERVE', self.vision('sku_entry', 1, ctx, bad)['result']['action'])
        self.assertEqual(select, self.vision('sku_entry', 1, ctx, select)['result'])
        self.assertIsNone(self.session.plan)
        self.assertIsNone(self.session.audit)
        self.assertEqual('panel', self.session.phase)

    def test_picker_strip_never_grants_a_cart_write_or_a_blind_click(self):
        self.visual_candidate()
        ctx = dict(id=1, inline=False, sheet=False, visible=['运动鞋'], attempt=1,
                   choices=['FIND_SPEC', 'REOBSERVE', 'SKIP'], entry='plain', sought=False, toolbar=True)
        select = dict(action='FIND_SPEC', verdict='MATCH')
        self.assertFalse(self.vision('sku_entry', 1, ctx, select)['ok'])
        self.assertFalse(self.vision('sku_entry', 1, ctx, select, 3)['ok'])  # portrait is not a toolbar
        out = io.BytesIO()
        Image.new('RGB', (300, 45)).save(out, format='JPEG')
        strip = base64.b64encode(out.getvalue()).decode()

        def submit(data, result):
            self.ark.answer.return_value = dict(ok=True, content=json.dumps(result))
            return self.session.call('compare_vision', dict(self.token, stage='sku_entry', revision=1,
                                     context=data, crops=[self.image, self.image, strip]))
        for bad in (dict(ctx, attempt=2), dict(ctx, sought=True), dict(ctx, toolbar=1),
                    dict(ctx, entry='payment'), dict(ctx, choices=['OPEN_ADD_PICKER', 'SKIP'])):
            self.assertFalse(submit(bad, select)['ok'])
        self.assertEqual('REOBSERVE', submit(ctx, dict(select, verdict='UNKNOWN'))['result']['action'])
        self.assertEqual(select, submit(ctx, select)['result'])
        self.assertIn('底部操作栏', self.ark.answer.call_args.args[0]['instructions'])
        for proof in ('choice', 'required', 'popup', 'expand', 'visual'):
            fresh = dict(ctx, attempt=2, sought=True, entry=proof, choices=['OPEN_ADD_PICKER', 'SKIP'])
            pick = dict(action='OPEN_ADD_PICKER', verdict='MATCH')
            self.assertEqual(pick, submit(fresh, pick)['result'])
        self.assertIsNone(self.session.plan)
        self.assertIsNone(self.session.audit)
        self.assertFalse(self.session.issued)

    def test_plain_detail_picker_requires_scoped_rank_and_matched_product(self):
        self.visual_candidate(priced=True)
        self.assertEqual(1, self.session._admission()['detailPicker'])
        pick = dict(action='OPEN_ADD_PICKER', verdict='MATCH')
        ctx = dict(id=1, inline=False, sheet=False, visible=['运动鞋'], attempt=1,
                   choices=['OPEN_ADD_PICKER', 'SKIP'], entry='plain', sought=False,
                   toolbar=False, detailPicker=True)
        self.assertEqual(pick, self.vision('sku_entry', 1, ctx, pick)['result'])
        self.assertIn('无需证明', self.ark.answer.call_args.args[0]['instructions'])
        self.assertEqual('REOBSERVE', self.vision('sku_entry', 1, ctx, dict(pick, verdict='UNKNOWN'))['result']['action'])
        for bad in (dict(ctx, sheet=True), dict(ctx, entry='missing'), dict(ctx, detailPicker=1)):
            self.assertFalse(self.vision('sku_entry', 1, bad, pick)['ok'])
        for scope in ('off', 'same'):
            self.session.add = scope
            self.assertFalse(self.vision('sku_entry', 1, ctx, pick)['ok'])
        self.assertFalse(self.session.issued)
        self.assertIsNone(self.session.audit)

    def test_unexecuted_seek_is_still_offered_after_a_discarded_read(self):
        self.visual_candidate()
        ctx = dict(id=1, inline=False, sheet=False, visible=[], attempt=2, detailPicker=True,
                   choices=['FIND_SPEC', 'SKIP'], entry='missing', sought=False, toolbar=False)
        find = dict(action='FIND_SPEC', verdict='MATCH')
        self.assertEqual(find, self.vision('sku_entry', 1, ctx, find)['result'])
        for bad in (dict(ctx, sought=True), dict(ctx, attempt=3)):
            self.assertFalse(self.vision('sku_entry', 1, bad, find)['ok'])
        last = dict(ctx, attempt=3, sought=True, choices=['OPEN_SPEC', 'SKIP'])
        open_spec = dict(action='OPEN_SPEC', verdict='MATCH')
        self.assertEqual(open_spec, self.vision('sku_entry', 1, last, open_spec)['result'])

    def test_bad_panel_ids_offer_one_scoped_correction_then_stop(self):
        ctx = self.visual_candidate()
        self.token.update(toolPlan=1, allowRead=False)
        response = dict(match='same', specs=['曜石黑'], identity='same', evidence='X201', reason='黑色',
                        dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='对应')],
                        equivalent=True, optionIds=[9], shop='运动旗舰店', item='X201', nextAction='EVALUATE')
        for expected in (True, False):
            reply = self.vision('panel', 1, ctx, response)
            self.assertEqual(expected, reply['retryPanel'])
            self.assertEqual('optionIds', reply['field'])
            self.assertNotIn('result', reply)
            self.assertIsNone(self.session.plan)
            self.assertIsNone(self.session.audit)
        self.assertIn('上次回复未通过校验，检查 optionIds', self.ark.answer.call_args.args[0]['instructions'])

    def test_malformed_panel_can_recover_without_consuming_cart_permit(self):
        ctx = self.visual_candidate()
        self.token.update(toolPlan=1, allowRead=False)
        reply = self.vision('panel', 1, ctx, dict(nextAction='EVALUATE', item='x'))
        self.assertTrue(reply['retryPanel'])
        self.assertIsNone(self.session.plan)
        response = dict(match='same', specs=['曜石黑'], identity='same', evidence='X201', reason='黑色',
                        dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='对应')],
                        equivalent=True, optionIds=[1], shop='运动旗舰店', item='X201', nextAction='EVALUATE')
        self.assertEqual([1], self.vision('panel', 1, ctx, response)['result']['optionIds'])
        self.assertFalse(self.session.issued)
        self.assertIsNone(self.session.audit)

    def _obscured_jd_rank(self):
        self.assertTrue(self.admit()['ok'])
        source = self.vision('selection', 0, *self.source())['result']
        self.assertTrue(self.control('target', 1)['ok'])
        self.token.update(toolPlan=1, allowRead=False, cartVision=1)
        ctx = dict(source=source, cards=[dict(id=1, title='测试运动鞋', shop='官方旗舰店')], checkOcclusion=True)
        blocked = dict(items=[], nextAction='RECAPTURE')
        reply = self.vision('rank', 1, ctx, blocked)
        self.assertEqual('RECAPTURE', reply['nextAction'])
        self.assertNotIn('result', reply)
        self.assertIn('RECAPTURE', self.ark.answer.call_args.args[0]['schema']['properties']['nextAction']['enum'])
        self.assertEqual('rank', self.session.phase)
        self.assertFalse(self.session.listings or self.session.candidates or self.session.issued)
        return ctx, blocked

    def test_jd_blocked_rank_can_observe_popup_then_rank_new_photos(self):
        ctx, _ = self._obscured_jd_rank()
        ad = dict(surface='POPUP', candidate=0, facts=['RESULTS', 'AD_LABEL', 'CLOSE_LABEL', 'AD_CLOSE'],
                  tools=['WAIT', 'DISMISS_AD', 'STOP'], history=[])
        close = dict(assessment='RECOVER', plan=['DISMISS_AD'])
        del self.token['toolPlan'], self.token['allowRead']
        self.assertEqual(close['plan'], self.vision('popup', 1, ad, close, 0)['plan'])
        self.token.update(toolPlan=1, allowRead=False)
        ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='运动鞋', needsEvidence=True)],
                      nextAction='INSPECT')
        self.assertTrue(self.vision('rank', 1, ctx, ranked)['ok'])
        self.assertEqual({1}, self.session.candidates)
        self.assertEqual('panel', self.session.phase)

    def test_jd_blocked_rank_is_bounded_and_never_issues_ids(self):
        ctx, blocked = self._obscured_jd_rank()
        refused = self.vision('rank', 1, ctx, blocked)
        self.assertFalse(refused['ok'])
        self.assertEqual('occluded', refused['issue'])
        self.assertFalse(self.session.candidates or self.session.issued)
        del ctx['checkOcclusion']
        self.assertFalse(self.vision('rank', 1, ctx, blocked)['ok'])
        self.assertNotIn('RECAPTURE', self.ark.answer.call_args.args[0]['schema']['properties']['nextAction']['enum'])

    def test_taobao_invalid_ranking_is_corrected_once_before_issuing_candidates(self):
        self._check_rank_correction(True)

    def test_taobao_second_invalid_rank_does_not_authorize_candidates(self):
        self._check_rank_correction(False)

    def test_jd_rank_correction_is_limited_to_one_retry(self):
        self._check_rank_correction(False, source='tb', target='jd')

    def test_jd_rank_correction_accepts_the_same_complete_batch(self):
        self._check_rank_correction(True, source='tb', target='jd')

    def _check_rank_correction(self, good, source='jd', target='tb'):
        self.assertTrue(self.admit(source=source, target=target)['ok'])
        row, item = self.source()
        self.assertTrue(self.vision('selection', 0, row, item)['ok'])
        self.assertTrue(self.control('target', 1)['ok'])
        self.token.update(toolPlan=1, allowRead=False, cartVision=1)
        cards = [dict(id=i, title='测试床垫', shop='测试旗舰店') for i in (1, 2)]
        ctx = dict(source=item, cards=cards)
        pick = dict(id=1, match='near', needsEvidence=True, reason='待核', evidence='同一品牌')
        bad = dict(items=[pick], nextAction='INSPECT')
        first = self.vision('rank', 1, ctx, bad)
        self.assertFalse(first['ok'])
        self.assertTrue(first['retryRank'])
        self.assertEqual('items', first['field'])
        count = self.ark.answer.call_count
        changed = dict(ctx, cards=[cards[0], dict(cards[1], title='其他商品')])
        self.assertFalse(self.vision('rank', 1, changed, bad)['ok'])
        self.assertFalse(self.session.call('compare_vision', dict(self.token, stage='rank', revision=1,
                         context=ctx, crops=[self.image, self.image+'AAAA']))['ok'])
        self.assertEqual(count, self.ark.answer.call_count)
        self.assertNotIn('result', first)
        self.assertEqual('rank', self.session.phase)
        self.assertFalse(self.session.candidates)
        fixed = dict(bad, items=[pick, dict(pick, id=2, match='skip', needsEvidence=False)])
        second = self.vision('rank', 1, ctx, fixed if good else bad)
        self.assertIn('上次排序未通过校验', self.ark.answer.call_args.args[0]['instructions'])
        self.assertEqual(first['calls'] + 1, second['calls'])
        self.assertEqual(good, second['ok'])
        if good:
            self.assertEqual({1}, self.session.candidates)
        else:
            self.assertFalse(second['retryRank'])
            self.assertNotIn('result', second)
            self.assertFalse(self.session.candidates)

    def test_observation_actions_do_not_advance_or_authorize_writes(self):
        self.assertEqual(1, self.admit()['toolPlan'])
        self.token.update(toolPlan=1, allowRead=True)
        row, item = self.source()
        reply = self.vision('selection', 0, row, dict(item, nextAction='READ_TITLE'))
        self.assertEqual('read_title', reply['issue'])
        self.assertIsNone(self.session.source_selection)
        self.assertFalse(self.control('target', 1)['ok'])
        self.assertFalse(self.vision('selection', 0, row, dict(item, nextAction='READ_TITLE'))['ok'])
        result = self.vision('selection', 0, row, dict(item, nextAction='CONFIRM'))
        self.assertEqual('READ_TITLE', self.ark.answer.call_args.args[0]['input']['previousAction'])
        self.assertEqual(item, result['result'])
        self.assertTrue(self.control('target', 1)['ok'])
        cards = [dict(id=i, title='X201', shop='') for i in range(1, 5)]
        context = dict(source=item, cards=cards)
        ranked = dict(items=[dict(id=i, match='near', reason='待核', evidence='X201', needsEvidence=True)
                             for i in range(1, 5)])
        reply = self.vision('rank', 1, context, dict(ranked, nextAction='MORE'), 3)
        self.assertEqual('MORE', reply['nextAction'])
        self.assertNotIn('result', reply)
        self.assertFalse(self.session.candidates)
        self.assertEqual('rank', self.session.phase)
        result = self.vision('rank', 1, context, dict(ranked, nextAction='INSPECT'), 3)
        candidate = result['result']['items'][0]
        detail = dict(source=item, candidate=candidate, controls=[dict(id=1)], title='X201', shop='')
        panel = dict(match='same', specs=['曜石黑'], identity='same', evidence='款号 X201', reason='选中黑色款',
                     dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='配色图对应')],
                     equivalent=True, optionIds=[1], shop='', item='X201')
        reply = self.vision('panel', 1, detail, dict(panel, nextAction='READ_VISUAL'))
        self.assertEqual('READ_VISUAL', reply['nextAction'])
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.vision('panel', 1, detail, dict(panel, nextAction='READ_VISUAL'))['ok'])
        self.assertIsNone(self.session.plan)
        reply = self.vision('panel', 1, detail, dict(panel, nextAction='EVALUATE'))
        self.assertEqual(self.session.plan, reply['result'])
        self.assertNotIn('nextAction', self.session.plan)

    def test_action_allowlist_is_per_request_and_preserves_old_protocol(self):
        self.admit()
        row, item = self.source()
        self.token.update(toolPlan=1, allowRead=False)
        for action in ('READ_TITLE', 'MORE', 'ADD', {'x': 20}, None):
            answer = self.vision('selection', 0, row, dict(item, nextAction=action))
            self.assertEqual('action', answer['issue'])
            self.assertIsNone(self.session.source_selection)
        del self.token['toolPlan']
        self.assertEqual(item, self.vision('selection', 0, row, item)['result'])
        self.assertNotIn('nextAction', self.ark.answer.call_args.args[0]['schema']['properties'])

    def style_candidate(self, source='tb', target='jd', add='near', confirmed=True, flow=0, scan=0):
        self.assertTrue(self.admit(source=source, target=target, add=add, pickerReadBudget=4, cartFlow=flow,
                                   panelScan=scan)['ok'])
        self.token.update(cartVision=1)
        row = dict(mode='cartSku', qty=1, title='经典暖绒洞洞鞋', shop='鞋店', rowSpec='黑色 43')
        product = dict(name=row['title'], item=row['title'], shop=row['shop'], specs=['黑色', '43'],
                       unit='双', reason='经典款加绒内衬，黑色43码选中', modelKnown=False,
                       origin='selected', query=row['title'], styleConfirmed=confirmed)
        if flow:
            product.update(missingSpec='')
        if scan:
            row.update(panelPages=2)
        selection = self.vision('selection', 0, row, product, 3 if scan else 2)['result']
        self.assertIn('styleConfirmed', self.ark.answer.call_args.args[0]['schema']['required'])
        self.assertFalse(selection['modelKnown'])
        self.assertIs(confirmed, selection.get('styleConfirmed', False))
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        card = dict(title='经典加绒洞洞鞋', shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='同系列', reason='尺码待核')
        rank = self.vision('rank', 1, dict(source=selection, cards=[dict(id=1, **card)]), dict(items=[pick]))
        context = dict(source=selection, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)
        mapping = dict(match='same', specs=['曜石黑', 'EU43'], identity='same',
                       evidence='经典版加绒内衬和鞋面对应', reason='黑色43码选中',
                       dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='色卡对应'),
                                   dict(sourceIndex=2, targetIndex=2, verdict='equal', evidence='同尺码表')])
        return context, mapping

    def test_taobao_article_and_colour_in_one_value_map_to_two_jd_groups(self):
        # Run 12-30: Taobao "IM4136-501君王紫" + "39"; JD shows 货号, 颜色 and 尺码 separately.
        self.assertTrue(self.admit(source='tb', target='jd', add='same', pickerReadBudget=4, cartFlow=1)['ok'])
        self.token.update(cartVision=1)
        row, product = self.source()
        original = ['IM4136-501君王紫', '39']
        row.update(title='莫兰特4 IM4136-501', rowSpec=' '.join(original))
        product.update(name='莫兰特4', item=row['title'], specs=original, query='耐克 莫兰特4',
                       styleConfirmed=False, missingSpec='')
        source = self.vision('selection', 0, row, product)['result']
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        card = dict(title=row['title'], shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='同款号', reason='待核')
        rank = self.vision('rank', 1, dict(source=source, cards=[dict(id=1, **card)]), dict(items=[pick]))
        ctx = dict(source=source, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)
        jd = ['IM4136-501', '君王紫', '39']
        base = dict(identity='same', match='same', specs=jd, evidence='同款号', reason='货号颜色尺码一致',
                    optionIds=[], equivalent=True, item=card['title'], shop=card['shop'])
        one_only = [dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='货号一致'),
                    dict(sourceIndex=2, targetIndex=3, verdict='equal', evidence='同尺码')]
        # Before: the colour group had no counterpart, so the exact SKU stayed "待核".
        old = self.vision('panel', 1, ctx, dict(base, dimensions=one_only))['result']
        self.assertTrue(old['needsEvidence'])
        self.assertIn('alsoTargetIndex', self.ark.answer.call_args.args[0]['instructions'])
        split = [dict(one_only[0], alsoTargetIndex=2), dict(one_only[1], alsoTargetIndex=0)]
        plan = self.vision('panel', 1, ctx, dict(base, dimensions=split))['result']
        self.assertEqual(('same', False), (plan['match'], plan['needsEvidence']))
        # Each visible value is still checked on the sheet one by one.
        self.assertEqual(jd, plan['specs'])
        self.assertEqual(jd, self.session.plan['specs'])
        data = dict(source=source, plan=plan, qty=1, selected=jd, candidate=1)
        audit = dict(base, dimensions=split, qty=1, confirmed=True, missingSpec='', alreadyInCart=False)
        for key in ('optionIds', 'equivalent', 'item', 'shop'):
            audit.pop(key)
        ok = self.vision('preadd', 1, data, audit)
        self.assertTrue(ok['result']['confirmed'], ok)
        self.assertEqual(jd, ok['result']['specs'])
        # A different colour in the second group is still a mismatch.
        wrong = dict(audit, specs=['IM4136-501', '绿黑', '39'],
                     dimensions=[dict(split[0], verdict='different', evidence='颜色不同'), split[1]])
        self.assertFalse(self.vision('preadd', 1, data, wrong)['result']['confirmed'])
        # The same target twice is not a split.
        bad = [dict(one_only[0], alsoTargetIndex=1), split[1]]
        self.assertNotIn('result', self.vision('preadd', 1, data, dict(audit, dimensions=bad)))

    def test_numbered_specs_compare_actual_size_not_the_purchase_hint_in_both_directions(self):
        for origin, target in [('tb', 'jd'), ('jd', 'tb')]:
            with self.subTest(origin=origin):
                self.assertTrue(self.admit(source=origin, target=target, add='same', pickerReadBudget=4, cartFlow=1)['ok'])
                self.token.update(cartVision=1)
                row, product = self.source()
                original = ['绿黑 IM4136-405', '43 尺码偏小建议拍大半码']
                row.update(title='莫兰特4 IM4136-405', rowSpec=' '.join(original))
                product.update(name='莫兰特4', item=row['title'], specs=original, query='耐克 莫兰特4',
                               styleConfirmed=False, missingSpec='')
                source = self.vision('selection', 0, row, product)['result']
                self.assertIn('不得按建议换码', self.ark.answer.call_args.args[0]['instructions'])
                self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
                card = dict(title=row['title'], shop='运动旗舰店')
                pick = dict(id=1, match='near', needsEvidence=True, evidence='同款号', reason='待核')
                rank = self.vision('rank', 1, dict(source=source, cards=[dict(id=1, **card)]), dict(items=[pick]))
                ctx = dict(source=source, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)
                pairs = [dict(sourceIndex=i, targetIndex=i, verdict='equal', evidence='已选标记清晰') for i in (1, 2)]
                mapping = dict(identity='same', match='same', specs=['绿黑 IM4136-405', '43'],
                               evidence='同款号', reason='颜色尺码一致', dimensions=pairs)
                panel = dict(mapping, optionIds=[], equivalent=True, item=card['title'], shop=card['shop'])
                plan = self.vision('panel', 1, ctx, panel)['result']
                request = self.ark.answer.call_args.args[0]
                props = request['schema']['properties']['dimensions']['items']['properties']
                self.assertEqual({'sourceIndex', 'targetIndex', 'alsoTargetIndex', 'verdict', 'evidence'}, set(props))
                self.assertNotIn('照抄原规格', request['instructions'])
                self.assertNotIn('原样抄录原规格', request['instructions'])
                self.assertEqual(('same', False), (plan['match'], plan['needsEvidence']))
                self.assertEqual(original, [p['source'] for p in plan['dimensions']])
                data = dict(source=source, plan=plan, qty=1, selected=plan['specs'], candidate=1)
                op = dict(kind='add', operation='e'*32, candidate=1, target=target, qty=1)
                changed = [dict(p, targetIndex=3-p['targetIndex']) for p in pairs]
                # The source still has advice attached. Even a false 'equal'
                # must not turn a visible change from planned 43 to 42 into a permit.
                wrong = dict(mapping, specs=['绿黑', '42'], qty=1, confirmed=True, missingSpec='', alreadyInCart=False)
                refused = self.vision('preadd', 1, data, wrong)
                self.assertFalse(refused['result']['confirmed'])
                self.assertFalse(self.control('prepare', 1, **op, audit=refused['requestId'])['ok'])
                actual = dict(mapping, specs=['EU 43', '绿黑'], dimensions=changed[::-1])
                audit = self.vision('preadd', 1, data, dict(actual, qty=1, confirmed=True, missingSpec='', alreadyInCart=False))
                self.assertTrue(audit['result']['confirmed'])
                self.assertEqual(mapping['specs'], self.session.plan['specs'])
                self.assertEqual(actual['specs'], audit['result']['specs'])
                self.assertTrue(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
                self.assertFalse(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
                self.assertTrue(self.control('receipt', 1, **op, outcome='observed')['ok'])
                checked = self.vision('cart_match', 1, dict(mode='cartSku', source=source, qty=1),
                                      dict(actual, origin='selected', equivalent=True,
                                           item=card['title'], shop=card['shop']), 3)['result']
                self.assertTrue(checked['equivalent'])
                self.assertEqual('EU 43', checked['dimensions'][1]['target'])
                self.assertTrue(self.control('stop', 2)['ok'])
                self.token.update(task='b'*32)

    def test_invalid_indices_cannot_supply_missing_evidence_or_change_the_plan(self):
        ctx, mapping = self.style_candidate()
        pair, size = mapping['dimensions']
        panel = dict(mapping, optionIds=[1], equivalent=True, item=ctx['title'], shop=ctx['shop'])
        plan = self.vision('panel', 1, ctx, panel)['result']
        data = dict(source=ctx['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1)
        verify = dict(mapping, qty=1, confirmed=True)
        for bad in (dict(sourceIndex=1), dict(sourceIndex=3), dict(targetIndex=True), dict(targetIndex=-1),
                    dict(targetIndex=3), dict(targetIndex='2'), dict(source='43'), dict(evidence=None)):
            with self.assertRaises(ValueError):
                cart_selection.validate_match('preadd', dict(verify, dimensions=[pair, dict(size, **bad)]), data)
        for bad in (dict(targetIndex=0), dict(verdict='unknown'), dict(evidence='')):
            audit = cart_selection.validate_match('preadd', dict(verify, dimensions=[pair, dict(size, **bad)]), data)
            self.assertFalse(audit['confirmed'])
            self.assertIn('43', audit['reason'])
        for bad in (dict(specs=['黑色', 'EU42']), dict(specs=['曜石黑', 'EU43', '附带服务']),
                    dict(confirmed=False), dict(qty=2),
                    dict(dimensions=[pair, dict(size, verdict='conflict')])):
            self.assertFalse(cart_selection.validate_match('preadd', dict(verify, **bad), data)['confirmed'])
        self.assertEqual(['曜石黑', 'EU43'], plan['specs'])

    def _preadd_ready(self):
        self.assertTrue(self.admit(source='tb', target='jd', add='same', pickerReadBudget=4, cartFlow=1)['ok'])
        self.token.update(cartVision=1)
        row, product = self.source()
        original = ['IM4136-501君王紫', '39']
        row.update(title='莫兰特4 IM4136-501', rowSpec=' '.join(original))
        product.update(name='莫兰特4', item=row['title'], specs=original, query='耐克 莫兰特4',
                       styleConfirmed=False, missingSpec='')
        source = self.vision('selection', 0, row, product)['result']
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        card = dict(title=row['title'], shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='同款号', reason='待核')
        rank = self.vision('rank', 1, dict(source=source, cards=[dict(id=1, **card)]), dict(items=[pick]))
        ctx = dict(source=source, candidate=rank['result']['items'][0], controls=[dict(id=1)], **card)
        pairs = [dict(sourceIndex=i, targetIndex=i, verdict='equal', evidence='已选标记清晰') for i in (1, 2)]
        mapping = dict(identity='same', match='same', specs=['IM4136-501君王紫', '39'],
                       evidence='同款号', reason='颜色尺码一致', dimensions=pairs)
        plan = self.vision('panel', 1, ctx, dict(mapping, optionIds=[], equivalent=True, item=card['title'],
                                                 shop=card['shop']))['result']
        data = dict(source=source, plan=plan, qty=1, selected=plan['specs'], candidate=1)
        audit = dict(mapping, qty=1, confirmed=True, missingSpec='', alreadyInCart=False)
        op = dict(kind='add', operation='f'*32, candidate=1, target='jd', qty=1)
        return data, audit, op

    def test_preadd_format_error_keeps_the_plan_and_retries_once(self):
        data, audit, op = self._preadd_ready()
        broken = {k: v for k, v in audit.items() if k != 'confirmed'}
        first = self.vision('preadd', 1, data, broken)
        self.assertEqual((True, True), (first['ok'], first['retryPreadd']))
        self.assertNotIn('result', first)
        self.assertTrue(first['field'])
        self.assertIsNotNone(self.session.plan)
        self.assertFalse(self.control('prepare', 1, **op, audit=first['requestId'])['ok'])
        second = self.vision('preadd', 1, data, audit)
        self.assertIn('上一次复核输出不符合格式', self.ark.answer.call_args.args[0]['instructions'])
        self.assertTrue(second['result']['confirmed'])
        self.assertTrue(self.control('prepare', 1, **op, audit=second['requestId'])['ok'])

    def test_preadd_format_error_twice_never_permits_an_add(self):
        data, audit, op = self._preadd_ready()
        broken = dict(audit, dimensions='x')
        self.assertTrue(self.vision('preadd', 1, data, broken)['retryPreadd'])
        again = self.vision('preadd', 1, data, broken)
        self.assertFalse(again['retryPreadd'])
        self.assertFalse(self.control('prepare', 1, **op, audit=again['requestId'])['ok'])

    def test_numbered_group_requires_independent_visual_evidence_and_preserves_preadd(self):
        ctx, mapping = self.style_candidate(flow=1, scan=1)
        self.assertEqual(1, self.status()['pickerGroups'])
        picker = dict(id=1, visible=[], options=['EU43'], picked=[], panelPages=2, atBottom=False, groupCount=9)
        ready = dict(action='READY', option=1, missingSpec='', coveredCount=9, allSelected=True,
                     selectedQty=1, noExtras=True)
        for bad in (dict(groupCount=True), dict(groupCount=61), dict(atBottom=True)):
            self.assertFalse(self.vision('sku_view', 1, dict(picker, **bad), ready, 2)['ok'])
        ctx.update(panelPages=2)
        result = dict(mapping, optionIds=[1], equivalent=True, item=ctx['title'], shop=ctx['shop'])
        for bad in (dict(coveredCount=8), dict(allSelected=False), dict(selectedQty=True),
                    dict(noExtras=False), dict(selectedQty=2), dict(option=0)):
            reply = self.vision('sku_view', 1, picker, dict(ready, **bad), 2)['result']
            self.assertNotIn('groupVerified', reply)
            self.assertFalse(self.vision('panel', 1, ctx, result, 3)['ok'])
        self.assertTrue(self.vision('sku_view', 1, picker, ready, 2)['result']['groupVerified'])
        self.assertFalse(self.vision('panel', 1, dict(ctx, panelPages=1), result, 2)['ok'])
        self.assertTrue(self.vision('panel', 1, ctx, result, 3)['ok'])
        self.assertIsNone(self.session.audit)

    def test_model_can_see_the_last_group_without_scrolling_when_the_phone_cannot_count_it(self):
        # Run 12-30 16:15 (f45c5dc8): 规格(2) + 自定义, then 优选服务; the model said READY on page 1
        # but the phone could not count groups, scrolled, the swipe was rejected and the run held.
        ctx, mapping = self.style_candidate(flow=1, scan=1)
        picker = dict(id=1, visible=[], options=['小佩饮水机MAX2耐高版'], picked=[], panelPages=1,
                      atBottom=False, endCheck=True)
        ready = dict(action='READY', option=1, missingSpec='', allGroupsVisible=True, allSelected=True,
                     selectedQty=1, noExtras=True)
        for bad in (dict(endCheck=False), dict(atBottom=True), dict(groupCount=3)):
            self.assertFalse(self.vision('sku_view', 1, dict(picker, **bad), ready, 1)['ok'])
        self.assertIn('你来判断规格组是否已经看全', self.vision('sku_view', 1, picker, dict(ready, allGroupsVisible=False), 1)
                      and self.ark.answer.call_args.args[0]['instructions'])
        for bad in (dict(allGroupsVisible=False), dict(selectedQty=2), dict(allSelected=False),
                    dict(noExtras=False), dict(option=0)):
            self.assertNotIn('groupVerified', self.vision('sku_view', 1, picker, dict(ready, **bad), 1)['result'])
        self.assertTrue(self.vision('sku_view', 1, picker, ready, 1)['result']['groupVerified'])
        ctx.update(panelPages=1)
        result = dict(mapping, optionIds=[1], equivalent=True, item=ctx['title'], shop=ctx['shop'])
        self.assertTrue(self.vision('panel', 1, ctx, result, 2)['ok'])

    def test_rank_prefers_official_or_self_operated_stores_among_possible_matches(self):
        self.style_candidate(flow=1, scan=1)
        ranks = [c.args[0] for c in self.ark.answer.call_args_list if c.args[0].get('role', '').endswith('rank')
                 or '候选' in c.args[0]['instructions'] and 'items' in c.args[0]['schema']['properties']]
        self.assertTrue(ranks)
        self.assertIn('京东自营', ranks[-1]['instructions'])
        self.assertIn('主图上印的文字', ranks[-1]['instructions'])

    def test_image_rank_retries_once_when_every_card_was_skipped_then_inspects_without_tapping(self):
        self.assertEqual(1, self.admit(pickerReadBudget=4, cartFlow=1, panelScan=1, imageMatch=1)['imageMatch'])
        self.token.update(cartVision=1)
        row = dict(mode='cartSku', qty=1, title='运动鞋', shop='鞋店', rowSpec='IM4136-405 43')
        product = dict(name=row['title'], item=row['title'], shop=row['shop'], specs=['IM4136-405', '43'],
                       unit='双', reason='绿色43码已选', modelKnown=True, missingSpec='',
                       origin='selected', query=row['title'], styleConfirmed=True)
        selected = self.vision('selection', 0, dict(row, panelPages=2), product, 3)['result']
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=51900, firstAt=1))['ok'])
        cards = dict(source=selected, cards=[dict(id=1, title='运动鞋', shop='旗舰店')])
        marked = dict(cards, refineArticle='IM4136-405')
        skip = dict(id=1, match='skip', needsEvidence=False, evidence='仅展示另一代鞋款', reason='其他型号')
        self.assertEqual({'refineArticle': 'IM4136-405'},
                         self.vision('rank', 1, marked, dict(items=[skip]))['result'])
        self.assertFalse(self.session.candidates)
        self.assertFalse(self.vision('rank', 1, marked, dict(items=[skip]))['ok'])
        rank = dict(items=[dict(skip, match='same', reason='同款', evidence='商品图片和型号对应')])
        self.assertTrue(self.vision('rank', 1, cards, rank)['ok'])

        ctx = dict(id=1, choices=['INSPECT', 'REOBSERVE', 'SKIP'], sheet=True, inline=False, entry='sheet',
                   attempt=1, visible=['图集', '尺码'], toolbar=True, sought=False, detailPicker=True)
        out = io.BytesIO()
        Image.new('RGB', (300, 45)).save(out, format='JPEG')
        strip = base64.b64encode(out.getvalue()).decode()

        def inspect(reply):
            self.ark.answer.return_value = dict(ok=True, content=json.dumps(reply))
            return self.session.call('compare_vision', dict(self.token, stage='sku_entry', revision=1,
                                     context=ctx, crops=[self.image, self.image, strip]))['result']

        detail = dict(action='INSPECT', verdict='MATCH', surface='DETAIL')
        self.assertEqual(detail, inspect(detail))
        self.assertNotIn('OPEN_ADD_PICKER', self.ark.answer.call_args.args[0]['instructions'])
        picker = dict(detail, surface='PICKER')
        self.assertEqual(picker, inspect(picker))
        for bad in (dict(detail, verdict='UNKNOWN'), dict(detail, action='OPEN_ADD_PICKER'),
                    dict(detail, surface='UNKNOWN'), dict(action='INSPECT', verdict='MATCH')):
            self.assertEqual('REOBSERVE', inspect(bad)['action'])
        self.assertIsNone(self.session.panel_ready)
        self.assertIsNone(self.session.plan)
        self.assertFalse(self.session.issued)

    def test_article_retry_discards_old_ids_once_and_wrong_colour_stock_never_advances(self):
        self.assertTrue(self.admit(pickerReadBudget=4, cartFlow=1, panelScan=1)['ok'])
        self.token.update(cartVision=1)
        row = dict(mode='cartSku', qty=1, title='君王紫跑鞋', shop='鞋店', rowSpec='IM4136-501 39')
        product = dict(name=row['title'], item=row['title'], shop=row['shop'], specs=['IM4136-501', '39'],
                       unit='双', reason='君王紫39码已选', modelKnown=True, missingSpec='',
                       origin='selected', query=row['title'], styleConfirmed=True)
        selection = self.vision('selection', 0, dict(row, panelPages=2), product, 3)['result']
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        cards = dict(source=selection, cards=[dict(id=1, title='跑鞋', shop='旗舰店')])
        rank = dict(items=[dict(id=1, match='near', needsEvidence=True, evidence='同系列', reason='款号待核')])
        marked = dict(cards, refineArticle='IM4136-501')
        self.assertFalse(self.vision('rank', 1, dict(cards, refineArticle='IM4136-100'), rank)['ok'])
        self.assertEqual({'refineArticle': 'IM4136-501'}, self.vision('rank', 1, marked, rank)['result'])
        self.assertFalse(self.session.candidates)
        self.assertFalse(self.vision('rank', 1, marked, rank)['ok'])
        self.assertTrue(self.vision('rank', 1, cards, rank)['ok'])
        panel = dict(id=1, visible=[], options=['39'], picked=[], panelPages=2, atBottom=True,
                     targetArticle='IM4136-501')
        for action in ('OUT', 'READY'):
            wrong = dict(action=action, option=0, missingSpec='', selectedArticle='IM4136-100')
            self.assertEqual('REOBSERVE', self.vision('sku_view', 1, panel, wrong)['result']['action'])
            self.assertIsNone(self.session.panel_ready)
        correct = dict(wrong, action='READY', option=1, selectedArticle='IM4136-501')
        self.assertEqual('IM4136-501', self.vision('sku_view', 1, panel, correct)['result']['verifiedArticle'])

    def test_scan_binds_completed_pages_to_both_plan_and_final_audit(self):
        self.assertFalse(self.admit(panelScan=1, pickerReadBudget=4)['ok'])
        self.assertFalse(self.admit(panelScan=True, cartFlow=1, pickerReadBudget=4)['ok'])
        ctx, mapping = self.style_candidate(flow=1, scan=1)
        self.assertEqual(18, self.status()['pickerReadBudget'])
        self.assertEqual(1, self.status()['panelScan'])
        entry = dict(id=1, choices=['OPEN_ADD_PICKER', 'SKIP'], sheet=False, inline=False,
                     entry='plain', attempt=1, visible=[], toolbar=False, sought=False, detailPicker=True)
        match = dict(action='OPEN_ADD_PICKER', verdict='MATCH')
        for wrong in ('FIND_SPEC', 'OPEN_SPEC', 'INSPECT'):
            self.assertFalse(self.vision('sku_entry', 1, dict(entry, choices=entry['choices']+[wrong]), match, 2)['ok'])
        self.assertEqual(match, self.vision('sku_entry', 1, entry, match, 2)['result'])
        picker = dict(id=1, visible=[], options=['EU43'], picked=[], panelPages=2, atBottom=False)
        ready = dict(action='READY', option=1, missingSpec='')
        for bad in (dict(panelPages=True), dict(panelPages=11), dict(atBottom=1), dict(panelPages=1)):
            self.assertFalse(self.vision('sku_view', 1, dict(picker, **bad), ready, 2)['ok'])
        self.assertTrue(self.vision('sku_view', 1, picker, ready, 2)['ok'])
        ctx.update(panelPages=2)
        result = dict(mapping, optionIds=[1], equivalent=True, item=ctx['title'], shop=ctx['shop'])
        self.assertFalse(self.vision('panel', 1, ctx, result, 3)['ok'])
        self.assertTrue(self.vision('sku_view', 1, dict(picker, atBottom=True), ready, 2)['ok'])
        self.assertIn('第1至2图', self.ark.answer.call_args.args[0]['instructions'])
        self.assertFalse(self.vision('panel', 1, dict(ctx, panelPages=1), result, 2)['ok'])
        plan = self.vision('panel', 1, ctx, result, 3)['result']
        data = dict(source=ctx['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1, panelPages=2)
        audit = dict(mapping, qty=1, confirmed=True, missingSpec='', alreadyInCart=False)
        self.assertFalse(self.vision('preadd', 1, data, audit, 2)['ok'])
        self.assertFalse(self.vision('preadd', 1, dict(data, panelPages=1), audit, 2)['ok'])
        self.assertFalse(self.session.call('compare_vision', dict(self.token, stage='preadd', revision=1,
                         context=data, crops=[self.image, self.image+'AAAA', self.image]))['ok'])
        reply = self.vision('preadd', 1, data, audit, 3)
        self.assertTrue(reply['result']['confirmed'])
        self.assertIn('第2至3图', self.ark.answer.call_args.args[0]['instructions'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertTrue(self.control('resume', 3)['ok'])
        self.assertFalse(self.vision('preadd', 3, data, audit, 3)['ok'])
        self.assertTrue(self.vision('sku_view', 3, picker, ready, 2)['ok'])
        self.assertFalse(self.vision('panel', 3, ctx, result, 3)['ok'])
        self.assertTrue(self.vision('sku_view', 3, dict(picker, atBottom=True), ready, 2)['ok'])
        self.assertTrue(self.vision('panel', 3, ctx, result, 3)['ok'])

    def image_candidate(self, specs, missing='', source='tb', target='jd', **features):
        self.assertEqual(1, self.admit(source=source, target=target, pickerReadBudget=4, cartFlow=1,
                                       panelScan=1, imageMatch=1, **features)['imageMatch'])
        self.token.update(cartVision=1)
        row, product = self.source()
        row.update(rowSpec=' '.join(specs), panelPages=1)
        product.update(specs=specs, missingSpec=missing, styleConfirmed=False)
        selection = self.vision('selection', 0, row, product)['result']
        self.assertTrue(self.control('target', 1, checkpoint=dict(step='OPEN', seq=1, firstCents=5000, firstAt=1))['ok'])
        card = dict(title='X201 跑鞋', shop='运动旗舰店')
        pick = dict(id=1, match='near', needsEvidence=True, evidence='同系列', reason='封面不代表全款')
        rank = self.vision('rank', 1, dict(source=selection, cards=[dict(id=1, **card)]), dict(items=[pick]))
        self.assertIn('封面', self.ark.answer.call_args.args[0]['instructions'])
        return dict(source=selection, candidate=rank['result']['items'][0], controls=[dict(id=1)],
                    panelPages=1, **card)

    @staticmethod
    def visual_turn():
        context = dict(id=1, visible=[], options=[], picked=[], panelPages=1, atBottom=False,
                       visionPicker=1, previousTap='', stalled=False)
        output = dict(action='PICK', target='42.5', box=[150, 540, 300, 610], confirmed=True,
                      selected=['绿黑 IM4136-405', '42'], kind='OPTION', stock='UNKNOWN',
                      allSelected=False, noExtras=False, selectedQty=0, evidence='当前已选42，旁边半码可选',
                      missingSpec='')
        return context, output

    def test_vision_picker_is_negotiated_only_with_images_and_cold_resume_retains_no_evidence(self):
        opts = dict(pickerReadBudget=4, cartFlow=1, panelScan=1)
        self.assertFalse(self.admit(**opts, visionPicker=1)['ok'])
        for invalid in (True, -1, '1', 2):
            self.assertFalse(self.admit(**opts, imageMatch=1, visionPicker=invalid)['ok'])
        self.image_candidate(['黑色'], visionPicker=1)
        context, output = self.visual_turn()
        reply = self.vision('sku_view', 1, context, output)
        self.assertEqual((1, 1, 18), (reply['visionPicker'], reply['pickerReads'], reply['pickerReadBudget']))
        self.assertEqual(1, self.status()['visionPicker'])
        self.assertNotIn('IM4136', self.session.ledger.path.read_text())
        self.reset()
        recovery = self.control('recover', 2, instance='2'*32)
        self.assertEqual((1, 1, 'off', False), (recovery['visionPicker'], recovery['pickerReads'],
                                              recovery['add'], recovery['check']))
        self.assertIsNone(self.session.visual_tap)
        self.assertIsNone(self.session.visual_ready)

    def test_old_image_picker_does_not_offer_box_actions(self):
        self.image_candidate(['黑色'])
        context, output = self.visual_turn()
        self.assertTrue(self.status()['imageMatch'])
        self.assertNotIn('visionPicker', self.status())
        self.assertFalse(self.vision('sku_view', 1, context, output)['ok'])

    def start_tap_review(self, **change):
        panel = self.image_candidate(['绿黑', '42.5'], visionPicker=1)
        context, output = self.visual_turn()
        context.update(tapReview=1, recheck='')
        output.pop('confirmed')
        output.update(tapState='NONE', sheetOpen=True, **change)
        first = self.vision('sku_view', 1, context, output)
        self.assertEqual(1, first['tapReview'])
        self.assertEqual(output['action'], first['result']['action'])
        self.assertEqual(set(output), set(self.ark.answer.call_args.args[0]['schema']['required']))
        context.update(previousTap=output['target'])
        return panel, context, output

    def split_turn(self):
        self.image_candidate(['绿黑', '42.5'], visionPicker=1)
        context, output = self.visual_turn()
        context.update(tapReview=1, recheck='', splitPicker=1)
        touch = {k: output[k] for k in ('kind', 'box', 'target')}
        assessment = {k: output[k] for k in ('selected', 'stock', 'allSelected', 'selectedQty', 'noExtras', 'evidence')}
        view = dict(action='SCROLL', touch=[], assessment=[], sheetOpen=True, tapState='NONE', missingSpec='')
        return context, view, touch, assessment

    def test_absent_is_negotiated_and_only_skips_this_candidate(self):
        context, view, _, _ = self.split_turn()
        group = dict(specIndex=2, first='40', last='46', complete=True, noHidden=True,
                     stable=True, targetMissing=True, evidence='尺码组标题至下方数量之间列全，未列目标半码')
        absent = dict(view, action='ABSENT', absence=[group])
        legacy = self.vision('sku_view', 1, context, absent)
        self.assertEqual(1, legacy['pickerAlternatives'])
        self.assertEqual('REOBSERVE', legacy['result']['action'])
        old = self.ark.answer.call_args.args[0]['schema']['properties']
        self.assertNotIn('ABSENT', old['action']['enum'])
        self.assertNotIn('absence', old)
        for bad in (True, 0, 2, '1'):
            self.assertFalse(self.vision('sku_view', 1, dict(context, pickerAlternatives=bad, blockedScroll=''),
                                         absent)['ok'])
        context.update(pickerAlternatives=1, blockedScroll='')
        self.assertFalse(self.vision('sku_view', 1, dict(context, blockedScroll=True), absent)['ok'])
        result = self.vision('sku_view', 1, context, absent)
        self.assertEqual(dict(action='ABSENT', confirmed=True), result['result'])
        self.assertEqual('ABSENT', result['pickerTrace']['rawAction'])
        self.assertTrue(result['pickerTrace']['sheetOpen'])
        schema = self.ark.answer.call_args.args[0]['schema']
        self.assertEqual(set(absent), set(schema['required']))
        self.assertEqual(set(group), set(schema['properties']['absence']['items']['required']))
        self.assertIsNone(self.session.visual_ready)
        self.assertIsNone(self.session.panel_ready)
        self.assertFalse(self.control('prepare', 1, kind='add', candidate=1, operation='d'*32, qty=1,
                                      target='jd', audit='c'*32)['ok'])
        self.assertTrue(self.control('skip', 2)['ok'])

    def test_absent_requires_full_visible_stable_group_and_a_known_source_spec(self):
        context, view, touch, assessment = self.split_turn()
        context.update(pickerAlternatives=1, blockedScroll='')
        group = dict(specIndex=2, first='40', last='46', complete=True, noHidden=True,
                     stable=True, targetMissing=True, evidence='上下边界清楚，已列全')
        absent = dict(view, action='ABSENT', absence=[group])
        bad = [dict(absent, absence=[dict(group, **change)]) for change in
               (dict(specIndex=True), dict(specIndex=3), dict(complete=False), dict(noHidden=False),
                dict(stable=False), dict(targetMissing=False), dict(first=''), dict(last='42.5'),
                dict(evidence=' '))]
        bad.extend([dict(absent, sheetOpen=False), dict(absent, touch=[touch]), dict(absent, assessment=[assessment]),
                    dict(absent, absence=[]), dict(absent, action='OUT'), dict(absent, action='SCROLL')])
        for value in bad:
            self.assertEqual('REOBSERVE', self.vision('sku_view', 1, context, value)['result']['action'], value)
            self.assertIsNone(self.session.visual_ready)
        pick = dict(view, action='PICK', touch=[touch], assessment=[assessment], absence=[])
        self.assertEqual('PICK', self.vision('sku_view', 1, context, pick)['result']['action'])
        prior = dict(context, previousTap=touch['target'])
        for state in ('MISSED', 'UNCLEAR'):
            reply = self.vision('sku_view', 1, prior, dict(absent, tapState=state), 3)
            self.assertEqual(dict(action='REOBSERVE', confirmed=False), reply['result'])
            self.assertTrue(self.session.visual_tap.awaiting)

    def test_repeated_scroll_excludes_only_the_tried_directions_and_never_implies_absence(self):
        context, view, _, _ = self.split_turn()
        context.update(pickerAlternatives=1, blockedScroll='SCROLL', panelPages=3)
        view.update(absence=[])
        for blocked in ('SCROLL', 'BACKWARD', 'BOTH'):
            context.update(blockedScroll=blocked)
            for motion in ('SCROLL', 'BACKWARD'):
                reply = self.vision('sku_view', 1, context, dict(view, action=motion), 4)
                allowed = self.ark.answer.call_args.args[0]['schema']['properties']['action']['enum']
                self.assertIn('ABSENT', allowed)
                if blocked in (motion, 'BOTH'):
                    self.assertNotIn(motion, allowed)
                    self.assertEqual('REOBSERVE', reply['result']['action'])
                else:
                    self.assertIn(motion, allowed)
                    self.assertEqual(motion, reply['result']['action'])
                self.assertIsNone(self.session.visual_ready)

    def test_split_motion_has_no_touch_or_selection_and_cannot_prepare_an_add(self):
        context, view, touch, assessment = self.split_turn()
        for bad in (True, 2, '1'):
            self.assertFalse(self.vision('sku_view', 1, dict(context, splitPicker=bad), view)['ok'])
        self.assertFalse(self.vision('sku_view', 1, dict(self.visual_turn()[0], splitPicker=1), view)['ok'])
        for direction in ('SCROLL', 'BACKWARD'):
            for extra in ([], [touch], [dict(touch, target='加入购物车', box=[-1])]):
                reply = self.vision('sku_view', 1, context, dict(view, action=direction, touch=extra))
                self.assertEqual(1, reply['splitPicker'])
                self.assertEqual(dict(action=direction, confirmed=True), reply['result'])
                self.assertEqual(bool(extra), reply['pickerTrace'].get('extraTouch', False))
                self.assertNotIn('加入购物车', str(reply))
                self.assertEqual('', self.session.visual_tap.offered)
                self.assertIsNone(self.session.visual_ready)
                self.assertIsNone(self.session.panel_ready)
        schema = self.ark.answer.call_args.args[0]['schema']
        self.assertEqual(set(view), set(schema['required']))
        self.assertFalse(schema['additionalProperties'])
        for field, item in (('touch', touch), ('assessment', assessment)):
            part = schema['properties'][field]
            self.assertEqual(1, part['maxItems'])
            self.assertEqual(set(item), set(part['items']['required']))
        for extra in ({}, dict(touch=[touch], assessment=[assessment])):
            direction = dict(action='SCROLL', sheetOpen=True, tapState='NONE', missingSpec='', **extra)
            reply = self.vision('sku_view', 1, context, direction)
            self.assertEqual(dict(action='SCROLL', confirmed=True), reply['result'])
            self.assertEqual(bool(extra), reply['pickerTrace'].get('extraAssessment', False))
            self.assertIsNone(self.session.visual_ready)
        self.assertFalse(self.control('prepare', 1, kind='add', candidate=1, operation='d'*32, qty=1,
                                      target='jd', audit='c'*32)['ok'])

    def test_split_only_accepts_scoped_actions_and_real_tap_regions(self):
        context, view, touch, assessment = self.split_turn()
        pick = dict(view, action='PICK', touch=[touch], assessment=[assessment])
        for bad in (dict(view, sheetOpen=False), dict(view, action='ADD'), dict(view, tapState='APPLIED'),
                    dict(view, retap=True), dict(view, confirmed=True), dict(view, missingSpec=1),
                    dict(pick, touch=[]), dict(pick, touch=[touch]*2), dict(pick, assessment=[]),
                    dict(pick, touch=[dict(touch, box=[0, 0, 1])]), dict(pick, touch=[dict(touch, target='数量')]),
                    dict(pick, touch=[dict(touch, kind='DISCLOSURE')]), dict(pick, action='EXPAND'),
                    dict(pick, assessment=[dict(assessment, stock='TARGET_OUT')])):
            result = self.vision('sku_view', 1, context, bad)['result']
            self.assertEqual(dict(action='REOBSERVE', confirmed=True), result, bad)
            self.assertIsNone(self.session.visual_tap)
            self.assertIsNone(self.session.visual_ready)
        reply = self.vision('sku_view', 1, context, pick)
        self.assertEqual(dict(action='PICK', confirmed=True, target=touch['target'], box=touch['box']), reply['result'])

    def test_split_motion_cannot_bypass_previous_tap_or_authorize_a_second_retry(self):
        context, view, touch, assessment = self.split_turn()
        pick = dict(view, action='PICK', touch=[touch], assessment=[assessment])
        self.assertEqual('PICK', self.vision('sku_view', 1, context, pick)['result']['action'])
        prior = dict(context, previousTap=touch['target'])
        self.assertFalse(self.vision('sku_view', 1, prior, dict(view, tapState='APPLIED'))['ok'])
        for state in ('UNCLEAR', 'MISSED', 'NONE'):
            reply = self.vision('sku_view', 1, prior, dict(view, tapState=state), 3)
            self.assertEqual(dict(action='REOBSERVE', confirmed=False), reply['result'])
            self.assertTrue(self.session.visual_tap.awaiting)
            self.assertFalse(self.vision('sku_view', 1, context, view)['ok'])
        miss = dict(pick, tapState='MISSED')
        self.assertTrue(self.vision('sku_view', 1, prior, miss, 3)['result']['retap'])
        self.assertEqual('REOBSERVE', self.vision('sku_view', 1, prior, miss, 3)['result']['action'])
        reply = self.vision('sku_view', 1, prior, dict(view, tapState='APPLIED'), 3)
        self.assertEqual(dict(action='SCROLL', confirmed=True), reply['result'])
        self.assertEqual('', self.session.visual_tap.offered)
        self.assertIsNone(self.session.visual_ready)

    def test_split_ready_and_out_still_require_independent_evidence(self):
        context, view, touch, assessment = self.split_turn()
        proof = dict(assessment, selected=['绿黑', '42.5'], stock='AVAILABLE', selectedQty=1,
                     allSelected=True, noExtras=True, evidence='已选绿黑和42.5，数量一')
        ready = dict(view, action='READY', assessment=[proof])
        for bad in (dict(view, action='READY'), dict(ready, touch=[touch]), dict(ready, action='OUT'),
                    dict(ready, assessment=[proof]*2), dict(ready, assessment=[dict(proof, selected=[])]),
                    dict(ready, assessment=[dict(proof, evidence='')]), dict(ready, assessment=[dict(proof, selectedQty=2)]),
                    dict(ready, assessment=[dict(proof, noExtras=False)]), dict(ready, assessment=[dict(proof, allSelected=False)])):
            self.assertEqual('REOBSERVE', self.vision('sku_view', 1, context, bad)['result']['action'])
            self.assertIsNone(self.session.panel_ready)
        out = dict(view, action='OUT', assessment=[dict(assessment, stock='TARGET_OUT', evidence='目标不可选')])
        self.assertEqual(dict(action='OUT', confirmed=True), self.vision('sku_view', 1, context, out)['result'])
        self.assertIsNone(self.session.visual_ready)
        self.assertEqual(dict(action='READY', selected=proof['selected'], confirmed=True),
                         self.vision('sku_view', 1, context, ready)['result'])
        self.assertIsNotNone(self.session.visual_ready)
        self.assertFalse(self.control('prepare', 1, kind='add', candidate=1, operation='d'*32, qty=1,
                                      target='jd', audit='c'*32)['ok'])
        self.assertEqual('SCROLL', self.vision('sku_view', 1, context, view)['result']['action'])
        self.assertIsNone(self.session.visual_ready)
        self.assertIsNone(self.session.panel_ready)

    def test_review_phone_gets_padded_motion_without_model_coordinates(self):
        context, _, _, _ = self.split_turn()
        context.pop('splitPicker')
        _, flat = self.visual_turn()
        flat.pop('confirmed')
        flat.update(kind='NONE', sheetOpen=True, tapState='NONE')
        for direction in ('SCROLL', 'BACKWARD'):
            for target, box in (('向下查看', [0]*4), ('', [60, 200, 780, 900]), ('', [0]*3)):
                move = dict(flat, action=direction, target=target, box=box)
                reply = self.vision('sku_view', 1, context, move)
                self.assertEqual(dict(action=direction, target='', box=[0]*4, selected=[], confirmed=True), reply['result'])
                self.assertTrue(reply['pickerTrace']['extraTouch'])
                self.assertIsNone(self.session.visual_ready)
        for bad in (dict(move, kind='OPTION'), dict(move, sheetOpen=False), dict(move, tapState='APPLIED')):
            self.assertEqual('REOBSERVE', self.vision('sku_view', 1, context, bad)['result']['action'])

    def test_tap_evidence_is_bound_but_not_used_as_a_ready_page(self):
        panel, context, output = self.start_tap_review(target='绿黑')
        count = self.ark.answer.call_count
        pick = dict(output, tapState='APPLIED', target='42.5')
        self.assertFalse(self.vision('sku_view', 1, context, pick)['ok'])
        self.assertFalse(self.session.call('compare_vision', dict(self.token, stage='sku_view', revision=1,
                         context=context, crops=[self.image, self.image+'AAAA', self.image]))['ok'])
        self.assertEqual(count, self.ark.answer.call_count)
        reply = self.vision('sku_view', 1, context, pick, 3)
        self.assertTrue(reply['result']['confirmed'])
        self.assertEqual('42.5', reply['result']['target'])
        self.assertTrue(reply['pickerTrace']['sheetOpen'])
        turn = self.ark.answer.call_args.args[0]
        self.assertEqual(3, len(turn['images']))
        self.assertIn('第二张只用于对比', turn['instructions'])
        self.assertNotIn('confirmed=', turn['instructions'])
        selected = ['绿黑', '42.5']
        ready = dict(output, action='READY', tapState='APPLIED', target='', box=[0]*4, selected=selected,
                     kind='NONE', stock='AVAILABLE', selectedQty=1, noExtras=True, allSelected=True)
        reply = self.vision('sku_view', 1, dict(context, previousTap='42.5'), ready, 3)
        self.assertEqual('READY', reply['result']['action'])
        self.assertIsNotNone(self.session.visual_ready)
        self.assertFalse(self.control('prepare', 1, kind='add', candidate=1, operation='d'*32, qty=1,
                                      target='jd', audit='c'*32)['ok'])
        panel.update(visible=[], controls=[dict(id=i, label=x, selected=True) for i, x in enumerate(selected, 1)])
        count = self.ark.answer.call_count
        self.vision('panel', 1, panel, {}, 3)
        self.assertEqual(count, self.ark.answer.call_count)
        self.vision('panel', 1, panel, {}, 2)
        self.assertEqual(count+1, self.ark.answer.call_count)

    def test_only_a_proven_miss_can_retry_the_same_choice_once(self):
        _, context, output = self.start_tap_review()
        miss = dict(output, tapState='MISSED', box=[155, 535, 280, 605])
        for invalid in (dict(miss, sheetOpen=False), dict(miss, target='43'), dict(miss, selected=['42.5']), dict(miss, allSelected=True),
                        dict(miss, tapState='NONE'), dict(miss, stock='TARGET_OUT')):
            reply = self.vision('sku_view', 1, context, invalid, 3)
            self.assertEqual('REOBSERVE', reply['result']['action'])
            self.assertFalse(reply['result']['confirmed'])
        retry = self.vision('sku_view', 1, context, miss, 3)
        self.assertTrue(retry['result']['retap'])
        self.assertFalse(retry['result']['confirmed'])
        self.assertEqual(miss['box'], retry['result']['box'])
        again = self.vision('sku_view', 1, context, miss, 3)
        self.assertEqual('REOBSERVE', again['result']['action'])
        self.assertEqual('retap', again['pickerTrace']['field'])

    def test_expand_and_uncertainty_never_authorize_a_retry(self):
        _, context, output = self.start_tap_review(action='EXPAND', kind='DISCLOSURE', target='展开款式')
        for state in ('UNCLEAR', 'MISSED'):
            reply = self.vision('sku_view', 1, context, dict(output, action='PICK', kind='OPTION', tapState=state), 3)
            self.assertEqual('REOBSERVE', reply['result']['action'])
            self.assertFalse(reply['result']['confirmed'])
            self.assertEqual(state, reply['pickerTrace']['tapState'])
        reply = self.vision('sku_view', 1, context, dict(output, tapState='APPLIED', box=[-1]*4), 3)
        self.assertEqual('REOBSERVE', reply['result']['action'])
        self.assertEqual(dict(rawAction='EXPAND', tapState='APPLIED', rawConfirmed=None,
                              reason='format', field='box'), reply['pickerTrace'])
        self.assertNotIn(output['evidence'], str(reply))

    def test_visual_request_scope_images_and_provider_schema(self):
        self.image_candidate(['绿黑', '42.5'], visionPicker=1)
        context, output = self.visual_turn()
        for bad in (dict(visionPicker=True), dict(atBottom=True), dict(stalled=1), dict(previousTap='42'),
                    dict(endCheck=True), dict(visible=['尺码']), dict(picked=['黑']), dict(options=['42.5']),
                    dict(panelPages=11), dict(id=2), dict(previousTap=None)):
            self.assertFalse(self.vision('sku_view', 1, dict(context, **bad), output)['ok'], bad)
        self.assertFalse(self.vision('sku_view', 1, context, output, 1)['ok'])
        self.assertFalse(self.session.call('compare_vision', dict(self.token, stage='sku_view', revision=1,
                         context=context, crops=[self.image+'AAAA', self.image]))['ok'])
        self.assertEqual(0, self.session.picker_reads)
        reply = self.vision('sku_view', 1, dict(context, panelPages=10), output, 11)
        self.assertEqual(dict(action='PICK', target='42.5', box=output['box'], confirmed=True,
                              selected=output['selected']), reply['result'])
        turn = self.ark.answer.call_args.args[0]
        self.assertEqual(11, len(turn['images']))
        self.assertEqual(set(output), set(turn['schema']['required']))
        self.assertFalse(turn['schema']['additionalProperties'])
        self.assertIn('最后一张是当前图', turn['instructions'])
        self.assertNotIn('options 只对应末图', turn['instructions'])
        self.assertLessEqual(turn['request_budget_ms'], 24000)
        self.assertTrue(turn['direct_image_result'])

    def test_visual_invalid_controls_and_unverified_results_only_request_fresh_image(self):
        self.image_candidate(['绿黑', '42.5'], visionPicker=1)
        context, pick = self.visual_turn()
        out = dict(pick, action='OUT', target='', box=[0]*4, kind='NONE')
        ready = dict(out, action='READY', noExtras=True, selectedQty=1, allSelected=True, stock='AVAILABLE')
        for bad in (dict(pick, box=[0, 0, True, 10]), dict(pick, box=[0, 0, 1001, 99]),
                    dict(pick, box=[10, 22, 10, 42]), dict(pick, box=[1, 2, 3]),
                    dict(pick, kind='DISCLOSURE'), dict(pick, action='ADD'), dict(pick, target='加入购物车'),
                    dict(pick, target='数量＋'), dict(pick, target='附加服务'), dict(pick, target=''),
                    dict(pick, stock='TARGET_OUT'), dict(pick, target='加 入 购物车'),
                    dict(pick, selected=['x']*13), dict(pick, selected=['x'*49]), dict(pick, selected=[' ']),
                    dict(pick, confirmed=1), dict(pick, action='EXPAND'), out, dict(out, box=pick['box']),
                    dict(ready, selected=[]), dict(ready, stock='TARGET_OUT'), dict(ready, noExtras=False),
                    dict(ready, selectedQty=2), dict(ready, allSelected=False), dict(ready, evidence='')):
            reply = self.vision('sku_view', 1, context, bad)
            self.assertEqual(dict(action='REOBSERVE', target='', box=[0]*4, selected=[], confirmed=True),
                             reply['result'], bad)
            self.assertIsNone(self.session.panel_ready)
        self.assertEqual('OUT', self.vision('sku_view', 1, context, dict(out, stock='TARGET_OUT'))['result']['action'])

    def test_visual_rechecks_actual_tap_before_next_action_and_recovers_lost_reply(self):
        self.image_candidate(['绿黑', '42.5'], source='jd', target='tb', visionPicker=1)
        context, pick = self.visual_turn()
        expand = dict(pick, action='EXPAND', kind='DISCLOSURE', target='展开尺码')
        scroll = dict(pick, action='SCROLL', kind='NONE', target='', box=[0]*4)
        self.assertEqual('EXPAND', self.vision('sku_view', 1, context, expand)['result']['action'])
        self.assertFalse(self.vision('sku_view', 1, context, pick)['ok'])
        # The phone reports a definite local refusal, so the model can try the new image again.
        self.assertEqual('EXPAND', self.vision('sku_view', 1, dict(context, stalled=True), expand)['result']['action'])
        context.update(previousTap=expand['target'])
        self.assertFalse(self.vision('sku_view', 1, dict(context, previousTap='42'), pick)['ok'])
        self.assertFalse(self.vision('sku_view', 1, dict(context, panelPages=2), pick, 3)['ok'])
        self.ark.answer.return_value = dict(ok=False, error='timeout')
        failed = self.session.call('compare_vision', dict(self.token, stage='sku_view', revision=1,
                                   context=context, crops=[self.image]*2))
        self.assertEqual('provider', failed['issue'])
        self.assertFalse(self.vision('sku_view', 1, dict(context, previousTap='', stalled=True), pick)['ok'])
        for action in (pick, expand, scroll, dict(scroll, action='OUT', stock='TARGET_OUT'),
                       dict(scroll, action='READY', stock='AVAILABLE', selectedQty=1, noExtras=True, allSelected=True)):
            retry = self.vision('sku_view', 1, context, dict(action, confirmed=False))['result']
            self.assertEqual(('REOBSERVE', False, [0]*4), (retry['action'], retry['confirmed'], retry['box']))
            self.assertIsNone(self.session.panel_ready)
        self.assertEqual('PICK', self.vision('sku_view', 1, context, pick)['result']['action'])
        # A lost reply cannot be treated as a successful second tap.
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertTrue(self.control('resume', 3)['ok'])
        self.assertEqual('PICK', self.vision('sku_view', 3, context, pick)['result']['action'])
        self.assertEqual('SCROLL', self.vision('sku_view', 3, dict(context, previousTap=pick['target']),
                                               scroll)['result']['action'])
        self.assertEqual('BACKWARD', self.vision('sku_view', 3, dict(context, previousTap='', panelPages=2),
                                                 dict(scroll, action='BACKWARD'), 3)['result']['action'])

    def test_visual_ready_binds_all_images_and_controls_before_independent_preadd(self):
        self.check_visual_preadd(split=False)

    def test_split_ready_binds_all_images_and_controls_before_independent_preadd(self):
        self.check_visual_preadd(split=True)

    def prepare_visual_add(self, split=True):
        context = self.image_candidate(['黑色'], '尺码', visionPicker=1)
        selected = ['曜石黑', '42.5 码']
        controls = [dict(id=i, label=label, selected=True) for i, label in enumerate(selected, 1)]
        context.update(visible=[], controls=controls, panelPages=2)
        picker, output = self.visual_turn()
        picker['panelPages'] = 2
        ready = dict(output, action='READY', kind='NONE', target='', box=[0]*4, selected=selected,
                     evidence='两项已选，数量1，未选附加服务', stock='AVAILABLE', noExtras=True,
                     selectedQty=1, allSelected=True, missingSpec='尺码')
        if split:
            picker.update(tapReview=1, recheck='', splitPicker=1)
            proof = {k: ready[k] for k in ('selected', 'stock', 'allSelected', 'selectedQty', 'noExtras', 'evidence')}
            ready = dict(action='READY', touch=[], assessment=[proof], tapState='NONE', sheetOpen=True, missingSpec='尺码')
        mapping = dict(match='near', specs=['曜石黑', 'EU42.5'], identity='same', missingSpec='',
                       evidence='两项均高亮', reason='来源没有尺码',
                       dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='黑色色卡')])
        panel = dict(mapping, equivalent=False, optionIds=[1, 2], item=context['title'], shop=context['shop'],
                     nextAction='EVALUATE')
        def plan(data, images, result=panel):
            self.ark.answer.return_value = dict(ok=True, content=json.dumps(result))
            return self.session.call('compare_vision', dict(self.token, stage='panel', revision=1, toolPlan=1,
                                     allowRead=False, context=data, crops=images))

        images = [self.image]*3
        self.assertFalse(plan(context, images)['ok'])
        self.assertEqual(selected, self.vision('sku_view', 1, picker, ready, 3)['result']['selected'])
        self.assertFalse(self.control('prepare', 1, kind='add', candidate=1, operation='d'*32, qty=1,
                                      target='jd', audit='c'*32)['ok'])
        for altered in (controls[:1], controls[::-1], [dict(controls[0], id=True), controls[1]],
                        [dict(controls[0], selected=1), controls[1]], [controls[0], dict(controls[1], label='42')]):
            self.assertFalse(plan(dict(context, controls=altered), images)['ok'])
        for i in range(3):
            changed = images.copy()
            changed[i] += 'AAAA'
            self.assertFalse(plan(context, changed)['ok'])
        self.assertTrue(plan(context, images, dict(panel, optionIds=[3]))['retryPanel'])
        accepted = plan(context, images)['result']
        self.assertIn('已选项索引', self.ark.answer.call_args.args[0]['instructions'])
        self.assertEqual(('near', '来源未提供尺码', False),
                         (accepted['match'], accepted['specGap'], accepted['needsEvidence']))
        data = dict(source=context['source'], plan=accepted, candidate=1, qty=1, selected=selected, panelPages=2)
        audit = dict(mapping, qty=1, confirmed=True, alreadyInCart=False, samePlan=True, planEvidence='两项仍高亮')
        self.assertFalse(self.vision('preadd', 1, dict(data, selected=['黑色', '42']), audit, 3)['ok'])
        self.assertFalse(self.vision('preadd', 1, data, dict(audit, samePlan=False), 3)['result']['confirmed'])
        self.assertFalse(self.vision('preadd', 1, data, dict(audit, qty=2), 3)['result']['confirmed'])
        self.ark.answer.return_value = dict(ok=True, content=json.dumps(audit))
        def review(images):
            return self.session.call('compare_vision', dict(self.token, stage='preadd', revision=1,
                                                           context=data, crops=images))

        self.assertFalse(review([self.image, self.image+'AAAA', self.image])['ok'])
        refreshed = review([self.image, self.image, self.image+'AAAA'])
        self.assertTrue(refreshed['result']['confirmed'])
        op = dict(kind='add', operation='e'*32, candidate=1, target='jd', qty=1, audit=refreshed['requestId'])
        prior = self.session.call_limit
        self.assertTrue(self.control('prepare', 1, **op)['ok'])
        self.assertEqual(prior + 5, self.session.call_limit)
        self.assertFalse(self.control('prepare', 1, **op)['ok'])
        return context, mapping, op

    def check_visual_preadd(self, split):
        context, mapping, op = self.prepare_visual_add(split)
        self.assertTrue(self.control('receipt', 1, **op, outcome='observed')['ok'])
        row = dict(mapping, item=context['title'], shop=context['shop'], equivalent=False, origin='selected',
                   samePlan=True, planEvidence='同店同品，尺码与核价计划一致')
        cart = dict(mode='cartSku', source=context['source'], qty=1, panelPages=1)
        self.assertFalse(self.vision('cart_match', 1, cart, dict(row, samePlan=False), 3)['ok'])
        matched = self.vision('cart_match', 1, cart, row, 3)['result']
        self.assertEqual(('near', '来源未提供尺码'), (matched['match'], matched['specGap']))

    def test_post_add_requires_real_pending_operation_and_preserves_receipt(self):
        _, _, op = self.prepare_visual_add()
        self.assertEqual(1, self.session._admission()['postAddVision'])
        limit = self.session.call_limit
        self.assertEqual((limit-3, limit-2), (self.session.stage_limit('after_add'), self.session.stage_limit('cart_row')))
        data = dict(operation=op['operation'], attempt=1, choices=['WAIT', 'STOP', 'DISMISS_SUCCESS'])
        answer = dict(action='DISMISS_SUCCESS')
        before = self.session.count
        for change in (dict(operation='d'*32), dict(operation=1), dict(attempt=0), dict(attempt=True),
                       dict(attempt=4), dict(x=123), dict(choices=['WAIT']), dict(choices=['STOP']),
                       dict(choices=['WAIT', 'STOP', 'ADD']), dict(choices=['WAIT', 'STOP', 'STOP'])):
            self.assertFalse(self.vision('after_add', 1, dict(data, **change), answer)['ok'])
        for count in (0, 1, 3):
            self.assertFalse(self.vision('after_add', 1, data, answer, count)['ok'])
        journal = self.session._journal()
        for change in (dict(task='b'*32), dict(kind='check'), dict(target='tb'), dict(pending='')):
            with mock.patch.object(self.session, '_journal', return_value=dict(journal, **change)):
                self.assertFalse(self.vision('after_add', 1, data, answer)['ok'])
        for capability in (0, True):
            with mock.patch.dict(self.token, cartVision=capability):
                self.assertFalse(self.vision('after_add', 1, data, answer)['ok'])
        self.assertEqual(before, self.session.count)
        self.assertEqual(answer, self.vision('after_add', 1, data, answer)['result'])
        sent = self.ark.answer.call_args.args[0]
        self.assertNotIn('operation', sent['input'])
        self.assertEqual(2, len(sent['images']))
        self.assertEqual(data['choices'], sent['schema']['properties']['action']['enum'])
        self.assertIn('去购物车结算', sent['instructions'])
        self.assertEqual(op['operation'], self.status()['pending']['operation'])
        cart = dict(data, attempt=2, choices=['WAIT', 'STOP', 'IN_CART'])
        self.assertEqual('IN_CART', self.vision('after_add', 1, cart, dict(action='IN_CART'))['result']['action'])
        self.assertTrue(self.control('receipt', 1, **op, outcome='observed')['ok'])
        self.assertFalse(self.vision('after_add', 1, data, answer)['ok'])
        self.assertFalse(self.control('prepare', 1, **op)['ok'])

    def test_post_add_is_bounded_across_resume_and_never_grants_an_unoffered_action(self):
        _, _, op = self.prepare_visual_add()
        data = dict(operation=op['operation'], attempt=1, choices=['WAIT', 'STOP'])
        for bad in (dict(action='OPEN_CART'), dict(action='WAIT', x=0)):
            self.assertEqual(dict(action='STOP'), self.vision('after_add', 1, data, bad)['result'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertTrue(self.control('resume', 3)['ok'])
        data.update(attempt=3, choices=['WAIT', 'STOP', 'OPEN_CART'])
        self.assertEqual('OPEN_CART', self.vision('after_add', 3, data, dict(action='OPEN_CART'))['result']['action'])
        self.assertFalse(self.vision('after_add', 3, data, dict(action='WAIT'))['ok'])
        self.reset()
        self.assertEqual(3, self.session.after_add_turns)
        self.assertFalse(self.status()['canRecover'])
        self.assertEqual(op['operation'], self.status()['pending']['operation'])

    def test_post_add_rows_only_offer_next_when_scrollable_and_bind_four_unique_ids(self):
        ctx, _, op = self.prepare_visual_add()
        cells = [dict(id=i, x=100, y=200, kind='unchecked' if i == 1 else 'text', text=text)
                 for i, text in enumerate(('', ctx['title'], '曜石黑 EU42.5', ctx['shop']), 1)]
        data = dict(attempt=1, cells=cells, operation=op['operation'], canScroll=True)
        move = dict(action='NEXT', mark=0, title=0, spec=0, shop=0)
        self.assertFalse(self.vision('cart_row', 1, dict(cells=cells, attempt=1, canScroll=True), move, 1)['ok'])
        for bad in (dict(operation='f'*32), dict(canScroll=1), dict(attempt=4), dict(qty=1)):
            self.assertFalse(self.vision('cart_row', 1, dict(data, **bad), move, 1)['ok'])
        self.assertEqual(move, self.vision('cart_row', 1, data, move, 1)['result'])
        sent = self.ark.answer.call_args.args[0]
        self.assertNotIn('operation', sent['input'])
        self.assertIn('NEXT', sent['schema']['properties']['action']['enum'])
        self.assertEqual('STOP', self.vision('cart_row', 1, dict(data, canScroll=False), move, 1)['result']['action'])
        self.assertNotIn('NEXT', self.ark.answer.call_args.args[0]['schema']['properties']['action']['enum'])
        found = dict(action='FOUND', mark=1, title=2, spec=3, shop=4)
        self.assertEqual(found, self.vision('cart_row', 1, dict(data, attempt=3), found, 1)['result'])
        self.assertFalse(self.vision('cart_row', 1, data, found, 1)['ok'])
        self.assertFalse(self.control('prepare', 1, **op)['ok'])

    def test_image_observe_matches_current_picture_in_either_order_without_literal_article_veto(self):
        context = self.image_candidate(['IM4136-405', '43'])
        picker = dict(id=1, visible=[], options=['43'], picked=[], panelPages=1, atBottom=False,
                      targetArticle='IM4136-405')
        choice = dict(action='PICK', option=1, missingSpec='', selectedArticle='IM4136-603', articleAbsent=False)
        self.assertFalse(self.vision('sku_view', 1, picker, choice, 1)['ok'])
        other = io.BytesIO()
        Image.new('RGB', (45, 60), 'blue').save(other, format='JPEG')
        wrong = base64.b64encode(other.getvalue()).decode()
        self.assertFalse(self.session.call('compare_vision', dict(self.token, stage='sku_view', revision=1,
                         context=picker, crops=[wrong, self.image]))['ok'])
        self.assertEqual({'action': 'PICK', 'option': 1}, self.vision('sku_view', 1, picker, choice, 2)['result'])
        rules = self.ark.answer.call_args.args[0]['instructions']
        self.assertIn('首图为来源购物车', rules)
        self.assertIn('不限定规格顺序', rules)
        self.assertNotIn('先款式颜色再尺码', rules)
        picker.update(options=['405'], picked=['43'])
        self.assertEqual('PICK', self.vision('sku_view', 1, picker, choice, 2)['result']['action'])
        picker.update(atBottom=True)
        ready = dict(choice, action='READY', selectedArticle='405')
        self.assertEqual('READY', self.vision('sku_view', 1, picker, ready, 2)['result']['action'])
        # The image and size chart show the same fit under different sizing systems.
        mapping = dict(match='same', specs=['405', '42.5'], identity='same', missingSpec='',
                       evidence='配色编号、尺码表对应同一脚长', reason='选中同款同脚长',
                       dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='同一配色编号'),
                                   dict(sourceIndex=2, targetIndex=2, verdict='equal', evidence='两个尺码表均对应相同脚长')])
        panel = dict(mapping, equivalent=True, optionIds=[1], item=context['title'], shop=context['shop'])
        with mock.patch('dealpilot_algorithm.floating_compare._contradiction', side_effect=AssertionError):
            plan = self.vision('panel', 1, context, panel)['result']
            self.assertEqual(('same', True, False), (plan['match'], plan['equivalent'], plan['needsEvidence']))
            data = dict(source=context['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1, panelPages=1)
            audit = dict(mapping, specs=['绿色 405', 'EU42.5'], qty=1, confirmed=True, alreadyInCart=False,
                         samePlan=True, planEvidence='两项高亮位置及脚长与计划一致')
            self.assertTrue(self.vision('preadd', 1, data, audit)['result']['confirmed'])

    def test_image_missing_source_keeps_actual_plan_and_single_write_then_verifies_cart(self):
        context = self.image_candidate(['黑色'], '尺码', 'jd', 'tb')
        self.assertEqual('来源未提供尺码', context['source']['specGap'])
        picker = dict(id=1, visible=[], options=['黑色'], picked=[], panelPages=1, atBottom=False)
        choice = dict(action='PICK', option=1, missingSpec='尺码')
        self.assertEqual('PICK', self.vision('sku_view', 1, picker, choice, 2)['result']['action'])
        picker.update(atBottom=True, options=['43'])
        self.assertEqual('READY', self.vision('sku_view', 1, picker, dict(choice, action='READY'), 2)['result']['action'])
        mapping = dict(match='near', specs=['曜石黑', 'EU43'], identity='same', missingSpec='尺码',
                       evidence='两项有勾选', reason='来源没有尺码',
                       dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='黑色色卡')])
        panel = dict(mapping, equivalent=False, optionIds=[1], item=context['title'], shop=context['shop'])
        plan = self.vision('panel', 1, context, panel)['result']
        self.assertEqual(('near', False, False), (plan['match'], plan['equivalent'], plan['needsEvidence']))
        self.assertEqual(['曜石黑', 'EU43'], plan['specs'])
        data = dict(source=context['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1, panelPages=1)
        proof = dict(samePlan=True, planEvidence='同店同品，黑色和43选中')
        audit = dict(mapping, qty=1, confirmed=True, alreadyInCart=False, **proof)
        op = dict(kind='add', operation='b'*32, candidate=1, target='tb', qty=1)
        for bad in (dict(samePlan=False, specs=['曜石黑', 'EU42']), dict(planEvidence=''), dict(qty=2),
                    dict(confirmed=False), dict(alreadyInCart=True), dict(dimensions=[])):
            answer = self.vision('preadd', 1, data, dict(audit, **bad))
            self.assertFalse(self.control('prepare', 1, **op, audit=answer['requestId'])['ok'])
        result = self.vision('preadd', 1, data, audit)
        self.assertTrue(result['result']['confirmed'])
        self.assertTrue(self.control('prepare', 1, **op, audit=result['requestId'])['ok'])
        self.assertFalse(self.control('prepare', 1, **op, audit=result['requestId'])['ok'])
        self.assertTrue(self.control('receipt', 1, **op, outcome='observed')['ok'])
        cart = dict(mode='cartSku', source=context['source'], qty=1, panelPages=1, plan={'item': '另一件'})
        row = dict(mapping, item=context['title'], shop=context['shop'], equivalent=False, origin='selected', **proof)
        self.assertFalse(self.vision('cart_match', 1, cart, dict(row, samePlan=False), 3)['ok'])
        self.assertIsNone(self.session.checked_cart)
        matched = self.vision('cart_match', 1, cart, row, 3)['result']
        self.assertEqual(plan, self.ark.answer.call_args.args[0]['input']['plan'])
        self.assertEqual(('near', False, '来源未提供尺码'), (matched['match'], matched['equivalent'], matched['specGap']))

    def test_image_target_absence_needs_evidence_and_cannot_mask_unknown_or_stock_conflict(self):
        context = self.image_candidate(['黑色', '宽楦'])
        picker = dict(id=1, visible=[], options=['黑色'], picked=[], panelPages=1, atBottom=True)
        ready = dict(action='READY', option=1, missingSpec='')
        self.assertEqual('READY', self.vision('sku_view', 1, picker, ready, 2)['result']['action'])
        pair = dict(sourceIndex=2, targetIndex=0, verdict='different', evidence='展开后仅颜色组，未提供楦宽')
        color = dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='黑色色卡')
        mapping = dict(match='near', specs=['黑色'], identity='same', missingSpec='', evidence='黑色选中',
                       reason='目标未提供宽楦项目', dimensions=[color, pair])
        panel = dict(mapping, equivalent=False, optionIds=[1], item=context['title'], shop=context['shop'])
        for bad in (dict(pair, verdict='unknown'), dict(pair, evidence=''), dict(pair, verdict='equal')):
            self.assertTrue(self.vision('panel', 1, context, dict(panel, dimensions=[color, bad]))['result']['needsEvidence'])
        skip = dict(panel, match='skip', dimensions=[color, dict(pair, verdict='conflict', evidence='明确无货')])
        self.assertEqual('skip', self.vision('panel', 1, context, skip)['result']['match'])
        self.assertIsNone(self.session.plan)
        plan = self.vision('panel', 1, context, panel)['result']
        self.assertEqual(('near', False, '目标未列出宽楦'), (plan['match'], plan['needsEvidence'], plan['specGap']))
        data = dict(source=context['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1, panelPages=1)
        audit = dict(mapping, qty=1, confirmed=True, alreadyInCart=False, samePlan=True, planEvidence='黑色已选')
        result = self.vision('preadd', 1, data, audit)['result']
        self.assertTrue(result['confirmed'])
        self.assertEqual(plan['specGap'], result['specGap'])

    def test_image_match_accepts_literal_plus_in_a_single_selected_bundle(self):
        context = dict(source=dict(specs=['饮水机与滤芯套装'], modelKnown=True, qty=1),
                       controls=[dict(id=1)])
        result = dict(match='same', item='饮水机', shop='电器旗舰店', optionIds=[1], equivalent=True,
                      specs=['饮水机 ＋ 滤芯'], identity='same', reason='同一套装', evidence='图片和已选行',
                      dimensions=[dict(sourceIndex=1, targetIndex=1, verdict='equal', evidence='单一套装卡片已选')])
        bound = cart_selection.validate_image_match('panel', result, context, allow_gaps=True,
                                                    gap='', source_missing=False)
        self.assertEqual(['饮水机 ＋ 滤芯'], bound['specs'])
        self.assertTrue(bound['equivalent'])

    def test_same_only_does_not_authorize_a_direct_add_while_rank_still_needs_evidence(self):
        self.image_candidate(['黑色', '42'])
        self.session.add = 'same'
        self.session.ranked[1].update(match='same', needsEvidence=True)
        entry = dict(id=1, choices=['OPEN_ADD_PICKER', 'SKIP'], sheet=False, inline=False,
                     entry='plain', attempt=1, visible=[], toolbar=False, sought=False, detailPicker=True)
        pick = dict(action='OPEN_ADD_PICKER', verdict='MATCH')
        self.assertFalse(self.vision('sku_entry', 1, entry, pick)['ok'])
        self.assertFalse(self.session.issued)

    def test_image_rank_preserves_model_order_and_rejects_forged_card(self):
        cards = dict(cards=[dict(id=1), dict(id=2)])
        first = dict(id=2, match='near', needsEvidence=True, evidence='多款可选', reason='旗舰店可查完整规格')
        second = dict(id=1, match='same', needsEvidence=False, evidence='套装一致', reason='另一候选')
        ranked = cart_selection.validate_image_rank(dict(items=[first, second]), cards)
        self.assertEqual([first, second], ranked['items'])
        for invalid in (1, 3):
            with self.assertRaises(ValueError):
                cart_selection.validate_image_rank(dict(items=[dict(first, id=invalid), second]), cards)

    def test_image_capability_survives_restart_without_restoring_a_write(self):
        self.assertTrue(self.admit(pickerReadBudget=4, cartFlow=1, panelScan=1, imageMatch=1)['ok'])
        self.reset()
        response = self.control('recover', 1, instance='2'*32)
        self.assertEqual((1, 'off', False), (response['imageMatch'], response['add'], response['check']))
        self.assertIsNone(self.session.panel_ready)
        self.assertIsNone(self.session.audit)

    def test_image_capability_does_not_expand_same_only_authorization(self):
        self.assertFalse(self.admit(imageMatch=1)['ok'])
        self.assertFalse(self.admit(pickerReadBudget=4, cartFlow=1, panelScan=1, imageMatch=True)['ok'])
        self.assertEqual(1, self.admit(pickerReadBudget=4, cartFlow=1, panelScan=1, imageMatch=1, add='same')['imageMatch'])
        self.token.update(cartVision=1)
        row, product = self.source()
        result = self.vision('selection', 0, dict(row, panelPages=1), dict(product, missingSpec='尺码'))
        self.assertTrue(result['retrySelection'])
        self.assertIsNone(self.session.source_selection)

    def test_cart_flow_missing_size_requires_fresh_evidence_for_the_same_row(self):
        self.assertFalse(self.admit(cartFlow=1)['ok'])
        self.assertFalse(self.admit(cartFlow=True, pickerReadBudget=4)['ok'])
        self.assertEqual(1, self.admit(cartFlow=1, pickerReadBudget=4)['cartFlow'])
        self.token.update(cartVision=1)
        row, product = self.source()
        first = self.vision('selection', 0, dict(row, rowOnly=True, selected=['黑色']),
                            dict(product, missingSpec='尺码'))
        self.assertTrue(first['retrySelection'])
        self.assertEqual('尺码', first['missingSpec'])
        self.assertIsNone(self.session.source_selection)
        self.assertFalse(self.control('target', 1)['ok'])
        second = dict(product, specs=['黑色', '43'], missingSpec='')
        self.assertFalse(self.vision('selection', 0, dict(row, shop='别的店'), second)['ok'])
        read = self.vision('selection', 0, dict(row, selected=['黑色', '43']), second)
        self.assertEqual(['黑色', '43'], read['result']['specs'])
        self.assertNotIn('missingSpec', read['result'])

    def test_reserved_cart_turns_and_bound_target_ids(self):
        ctx, mapping = self.style_candidate(flow=1)
        self.assertEqual((11, 12, 13, 14, 15, 16), tuple(self.session.stage_limit(stage) for stage in
                         ('rank', 'panel', 'preadd', 'cart_row', 'cart_locate', 'cart_match')))
        picker = dict(id=1, visible=[], options=['EU43'], picked=[])
        result = self.vision('sku_view', 1, picker, dict(action='READY', option=1, missingSpec='尺码'), 1)
        self.assertEqual('MISSING', result['result']['action'])
        self.assertIn('missingSpec', self.ark.answer.call_args.args[0]['schema']['required'])
        cells = [dict(id=i, x=100, y=200, kind='unchecked' if i == 1 else 'text', text=text)
                 for i, text in enumerate(('', ctx['title'], '曜石黑 EU43', ctx['shop']), 1)]
        scene = dict(attempt=1, cells=cells)
        found = dict(action='FOUND', mark=1, title=2, spec=3, shop=4)
        self.assertFalse(self.vision('cart_row', 1, scene, found, 1)['ok'])
        plan = self.vision('panel', 1, ctx, dict(mapping, optionIds=[1], equivalent=True,
                           item=ctx['title'], shop=ctx['shop']))['result']
        self.assertEqual(found, self.vision('cart_row', 1, scene, found, 1)['result'])
        self.assertEqual(plan['specs'], self.ark.answer.call_args.args[0]['input']['target']['specs'])
        for bad in (dict(found, mark=2), dict(found, qty=1), dict(found, shop=0)):
            self.assertEqual('REOBSERVE', self.vision('cart_row', 1, scene, bad, 1)['result']['action'])
        self.assertTrue(self.control('pause', 2)['ok'])
        self.assertEqual(1, self.control('resume', 3)['cartFlow'])
        self.assertEqual(17, self.session.call_limit)

    def test_final_live_audit_only_grants_one_add_for_a_complete_new_sku(self):
        ctx, mapping = self.style_candidate(source='jd', target='tb', flow=1)
        plan = self.vision('panel', 1, ctx, dict(mapping, optionIds=[1], equivalent=True,
                           item=ctx['title'], shop=ctx['shop']))['result']
        data = dict(source=ctx['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1)
        op = dict(kind='add', operation='a'*32, candidate=1, target='tb', qty=1)
        value = dict(mapping, qty=1, confirmed=True, missingSpec='', alreadyInCart=False)
        for bad in (dict(value, missingSpec='尺码'), dict(value, alreadyInCart=True)):
            audit = self.vision('preadd', 1, data, bad)
            self.assertFalse(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
        audit = self.vision('preadd', 1, data, value)
        self.assertTrue(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
        self.assertFalse(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])

    def test_model_less_style_keeps_real_identity_through_matching_add_and_cart_price_read(self):
        ctx, mapping = self.style_candidate()
        picker = dict(id=1, visible=[], options=['EU43'], picked=[])
        self.vision('sku_view', 1, picker, dict(action='READY', option=1), 1)
        plan = self.vision('panel', 1, ctx, dict(mapping, optionIds=[1], equivalent=True,
                           item=ctx['title'], shop=ctx['shop']))['result']
        self.assertEqual(('same', False), (plan['match'], plan['needsEvidence']))
        self.assertFalse(self.ark.answer.call_args.args[0]['input']['source']['modelKnown'])
        self.assertFalse(self.session.source_selection['modelKnown'])
        self.assertIn('具体商品', self.ark.answer.call_args.args[0]['instructions'])
        data = dict(source=ctx['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1)
        op = dict(kind='add', operation='a'*32, candidate=1, target='jd', qty=1)
        self.assertFalse(self.control('prepare', 1, **op)['ok'])
        for bad in (dict(mapping, identity='unknown'), dict(mapping, dimensions=mapping['dimensions'][:1])):
            audit = self.vision('preadd', 1, data, dict(bad, qty=1, confirmed=True))
            self.assertFalse(audit['result']['confirmed'])
            self.assertFalse(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
        audit = self.vision('preadd', 1, data, dict(mapping, qty=1, confirmed=True))
        self.assertTrue(audit['result']['confirmed'])
        self.assertTrue(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
        self.assertFalse(self.control('prepare', 1, **op, audit=audit['requestId'])['ok'])
        receipt = self.control('receipt', 1, **op, outcome='observed')
        self.assertEqual(receipt, self.control('receipt', 1, **op, outcome='observed'))
        target = dict(mode='cartSku', source=ctx['source'], qty=1)
        checked = self.vision('cart_match', 1, target, dict(mapping, origin='selected', equivalent=True,
                              item=ctx['title'], shop=ctx['shop']), 3)['result']
        self.assertTrue(checked['equivalent'])
        self.assertFalse(checked['needsEvidence'])

    def test_style_near_remains_subject_to_explicit_authorization_and_conflicts(self):
        for scope, allowed in (('same', False), ('near', True)):
            ctx, mapping = self.style_candidate('jd', 'tb', add=scope)
            result = dict(mapping, match='near', reason='内衬材质有差异')
            result['dimensions'][0].update(verdict='different')
            panel = dict(result, optionIds=[1], equivalent=False, item=ctx['title'], shop=ctx['shop'])
            conflict = self.vision('panel', 1, ctx, dict(panel, identity='conflict'))['result']
            self.assertEqual('skip', conflict['match'])
            self.assertIsNone(self.session.plan)
            plan = self.vision('panel', 1, ctx, panel)['result']
            self.assertEqual(('near', False), (plan['match'], plan['needsEvidence']))
            audit_data = dict(source=ctx['source'], plan=plan, qty=1, selected=plan['specs'], candidate=1)
            audit = self.vision('preadd', 1, audit_data, dict(result, qty=1, confirmed=True))
            op = dict(kind='add', operation='a'*32, candidate=1, target='tb', qty=1, audit=audit['requestId'])
            self.assertEqual(allowed, self.control('prepare', 1, **op)['ok'])
            self.assertTrue(self.control('stop', 2)['ok'])
            self.token.update(task='b'*32)

    def test_missing_style_evidence_cannot_be_added_to_source_by_client(self):
        ctx, mapping = self.style_candidate(confirmed=False)
        panel = dict(mapping, optionIds=[1], equivalent=True, item=ctx['title'], shop=ctx['shop'])
        forged = dict(ctx, source=dict(ctx['source'], styleConfirmed=True))
        self.assertEqual('selection', self.vision('panel', 1, forged, panel)['error'])
        plan = self.vision('panel', 1, ctx, panel)['result']
        self.assertTrue(plan['needsEvidence'])
        op = dict(kind='check', operation='b'*32, candidate=1, target='jd', qty=1)
        self.assertEqual('scope', self.control('prepare', 1, **op)['error'])

    def mapped_plan(self, verdict='equal'):
        self.assertTrue(self.admit()['ok'])
        source = self.vision('selection', 0, *self.source())['result']
        quote = dict(step='OPEN', seq=1, firstCents=5000, firstAt=1)
        self.assertTrue(self.control('target', 1, checkpoint=quote)['ok'])
        cards = [dict(id=1, title='X201', shop='')]
        ranked = dict(items=[dict(id=1, match='near', reason='配色待核', evidence='X201', needsEvidence=True)])
        candidate = self.vision('rank', 1, dict(source=source, cards=cards), ranked)['result']['items'][0]
        detail = dict(source=source, candidate=candidate, controls=[dict(id=1)], title='X201', shop='')
        mapping = dict(match='same', specs=['曜石黑'], identity='same', evidence='款号 X201', reason='选中黑色款',
                       dimensions=[dict(sourceIndex=1, targetIndex=1, verdict=verdict, evidence='配色图对应')])
        panel = dict(mapping, equivalent=True, optionIds=[1], shop='', item='X201')
        plan = self.vision('panel', 1, detail, panel)['result']
        audit_data = dict(source=source, plan=plan, qty=1, selected=['曜石黑'], candidate=1)
        audit = self.vision('preadd', 1, audit_data, dict(mapping, qty=1, confirmed=True))
        self.assertEqual(4, audit['calls'])
        self.operation = dict(kind='add', operation='e'*32, candidate=1, target='jd', qty=1, audit=audit['requestId'])
        return plan, audit['result']

    def test_unresolved_mapping_cannot_be_used_to_write_even_with_near_permission(self):
        plan, audit = self.mapped_plan('unknown')
        self.assertTrue(plan['needsEvidence'])
        self.assertEqual('near', plan['match'])
        self.assertFalse(audit['confirmed'])
        for kind in ('add', 'check'):
            self.assertEqual('scope', self.control('prepare', 1, **dict(self.operation, kind=kind))['error'])
        self.assertFalse(self.status()['written'])

    def test_equivalent_cross_shop_item_and_repeat_receipts(self):
        plan, audit = self.mapped_plan()
        self.assertEqual('same', plan['match'])
        self.assertTrue(audit['confirmed'])
        self.assertTrue(self.control('prepare', 1, **self.operation)['ok'])
        self.assertFalse(self.control('prepare', 1, **self.operation)['ok'])
        reply = self.control('receipt', 1, **self.operation, outcome='observed')
        self.assertTrue(reply['ok'])
        self.assertEqual(reply, self.control('receipt', 1, **self.operation, outcome='observed'))
        self.assertFalse(self.control('receipt', 1, **self.operation, outcome='failed')['ok'])
        self.assertTrue(self.status()['written'])
        self.assertIsNone(self.status()['pending'])
        self.assertTrue(self.control('stop', 2)['ok'])
        self.reset()
        self.assertEqual(reply, self.control('receipt', 1, **self.operation, outcome='observed'))

    def test_crash_after_permit_requires_cart_review_instead_of_repeating_write(self):
        self.mapped_plan()
        self.assertTrue(self.control('prepare', 1, **self.operation)['ok'])
        self.reset()
        status = self.status()
        self.assertTrue(status['written'])
        self.assertFalse(status['canRecover'])
        self.assertEqual('e'*32, status['pending']['operation'])
        self.assertFalse(self.control('recover', 2, instance='2'*32)['ok'])
        self.assertTrue(self.control('stop', 2, instance='2'*32)['ok'])
        self.assertEqual('pending', self.admit(task='b'*32)['error'])
        self.assertTrue(self.admit(task='b'*32, reviewed='e'*32)['ok'])
        self.assertFalse(self.status()['written'])

    def test_late_model_cannot_advance_an_expired_lease(self):
        began = threading.Event()
        done = threading.Event()
        row, selected = self.source()
        self.admit()

        def slow_model(_):
            began.set()
            done.wait(3)
            return dict(ok=True, content=json.dumps(selected))

        self.ark.answer.side_effect = slow_model
        with ThreadPoolExecutor(1) as pool:
            old = pool.submit(self.vision, 'selection', 0, row, selected)
            self.assertTrue(began.wait(2))
            self.clock = 16
            self.assertTrue(self.control('recover', 1, instance='2'*32)['ok'])
            done.set()
            self.assertEqual('stale', old.result()['error'])
        self.assertEqual('selection', self.session.phase)
        self.assertEqual(1, self.status()['calls'])
