import base64
import copy
import json
import sys
import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / 'app/src/main/python'),
    str(ROOT / 'kernel/DealPilot-Backend'),
    str(ROOT / 'kernel/DealPilot-Algorithm'),
]
import adb
import guided_pages as pages
from event_device import targets_for_state
from mobile_host import _device_type, mobile_runtime_type, _overlay_task
from runtime import Runtime
from store import Store


TITLE = '示例商品 Pro 手机'
JD = 'com.jingdong.app.mall'
TB = 'com.taobao.taobao'


def node(ref, text, y=300, parent=None, resource='', clickable=True, **fields):
    return {
        'ref': ref,
        'text': text,
        'value': text,
        'resourceId': resource,
        'className': 'android.widget.TextView',
        'clickable': clickable,
        'editable': False,
        'parentRef': parent,
        'enabled': True,
        'bounds': {'left': 12, 'right': 490, 'top': y, 'bottom': y + 38},
        **fields,
    }


def read_offer_screens(role, task_id, request, **kwargs):
    """Fake offer_reader: one row per OCR line that states an offer term, citing that line."""
    import guided_pages
    from guided_offer_proof import parse_amounts

    def value(text, role):
        return next((a['value'] for a in parse_amounts(text) if a['role'] == role), None)
    offers = [{'label': line['text'], 'type': '', 'kind': 'OTHER', 'amount_minor': value(line['text'], 'DISCOUNT'),
               'threshold_minor': value(line['text'], 'THRESHOLD'),
               'percent_off': None, 'scope': 'UNKNOWN', 'state': 'UNKNOWN', 'stacking': 'UNKNOWN', 'condition': None,
               'applied': 'UNKNOWN', 'source_text': line['text'], 'line_ids': [line['id']]}
              for frame in request['frames'] for line in frame['lines'] if guided_pages.TERM.search(line['text'])]
    return {'status': 'SUCCESS', 'data': {'offers': offers, 'display_prices': [], 'unknowns': []}}


class ShoppingBridge:
    def __init__(self, platform=TB):
        self.platform = platform
        self.page = 'app'
        self.query = ''
        self.operations = []
        self.calls = []
        self.pictures = []
        self.unsafe = False
        self.fail_picture = False
        self.other_checked = False
        self.hold_panel = False
        self.submitted_query = None
        self.result_caption = None
        self.result_delay = 0
        self.scoped_hint = ''
        self.reject_input = []
        self.views = {}
        self.routes = {}
        self.actions = []
        self.image = None
        self.frame_text = {}
        self.metadata = {}
        self.picture_metadata = {}
        self.fail_dispatch = {}
        self.receipt_text = None
        self.shown_tasks = []

    def state(self):
        if self.page == 'loading':
            if self.result_delay <= 0:
                self.page = 'results'
            else:
                self.result_delay -= 1
        panel = [node('p', '优惠明细'), node('close', '关闭', 100), node('offer', '满300减20优惠券，可领取', 420),
                 node('end', '没有更多优惠', 710)]
        cart = [
            node('all', '全选', 900),
            node('row', TITLE, 310),
            node('check', '已选中,复选框', 325, 'row', checked=True),
            node('spec', '规格：512 GB', 360, 'row'),
            node('qty', '商品数量1件', 410, 'row'),
            node('gap', '还差20元可再减10元', 470, 'row'),
            node('total', '合计：¥280.00', 875),
            node('pay', '结算(2)' if self.other_checked else '结算(1)', 940),
        ]
        detail = [
            node('product', TITLE, 210, resource='shop:id/item_title'),
            node('offer', '查看优惠并领取' if self.unsafe else '查看优惠', 420),
            node('footer', '店铺', 810),
            node('service', '客服', 860),
            node('cart', '购物车', 915),
            node('add', '加入购物车', 960),
        ]
        available = {
            'app': [],
            'home': [
                node('home', '首页', 910),
                node('cart', '购物车', 920),
                node('mine', '我的' if self.platform == JD else '我的淘宝', 940),
                node('search', '搜索框', 40, resource='shop:id/search'),
            ],
            'input': [
                node('back', '返回', 12),
                node('field', self.query, 70, editable=True, focused=True, resource='shop:id/search'),
                node('submit', '搜索', 130),
            ],
            'results': [
                node('caption', self.query if self.result_caption is None else self.result_caption,
                     50, resource='shop:id/searchEdit'),
                node('order', '综合', 165),
                node('filter', '筛选', 215),
                node('price', '¥300', 410),
            ],
            'detail': detail,
            'panel': panel,
            'cart': cart,
            'receipt': [node('receipt', '已加入购物车'), node('choice', '已选：512 GB', 470),
                        node('count', '数量：1', 520), node('go', '去购物车', 710)],
            'partial': [t for t in cart if t['ref'] not in {'spec', 'total', 'row'}],
            'missing_total': [t for t in cart if t['ref'] != 'total'],
            'blocked': [node('challenge', '请完成安全验证')],
            'foreign': [node('private', '私人内容')],
            'loading': [],
        }
        available.update(self.views)
        if self.scoped_hint and self.page == 'results':
            available['results'].append(node('scope', self.scoped_hint, 80))
        return {
            'protocol': 1,
            'observerEpoch': 'boot',
            'windowId': 3,
            'screenReady': True,
            'width': 500,
            'height': 1000,
            'stateVersion': 1,
            'packageName': {'app': 'com.dealpilot.mobile', 'foreign': 'org.other.app'}.get(
                self.page, self.platform
            ),
            'targets': available[self.page],
            'windows': [],
            'cartSignature': 'cart-state',
            'nativeTaskOwnsDevice': False,
            **self.metadata.get(self.page, {}),
        }

    def request(self, method, payload):
        data = json.loads(payload)
        self.calls.append(method)
        if method == 'info':
            answer = {'accessibility': True, 'configured': True, 'model': 'offline'}
        elif method == 'owner':
            answer = {'ok': True}
        elif method == 'show_task':
            self.shown_tasks.append((data['task_id'], self.page))
            answer = {'ok': True}
        elif method in {'state', 'guided_state', 'guided_picture'}:
            answer = {'ok': True, 'consistent': True, 'state': self.state()}
            if method == 'state' and data.get('window_only'):
                answer['state']['targets'] = []
            if method == 'guided_picture':
                if data.get('surface')=='offer_readonly':
                    # Simulate the dedicated native capture receipt, separately
                    # from the normal viewer captures used by older fixtures.
                    answer.update(window_consistent=True,layout_stable=True)
                answer['state'].update(self.picture_metadata.get(self.page, {}))
                self.pictures.append(self.page)
                self.frame_text[data['path']] = [n for n in self.state()['targets'] if n.get('text')]
                if self.image and not self.fail_picture:
                    self.image(self.page, data['path'])
                elif not self.fail_picture:
                    Path(data['path']).write_bytes(base64.b64decode(
                        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+cL1sAAAAASUVORK5CYII='))
            if method == 'guided_picture' and self.fail_picture:
                answer = {'ok': False, 'error': 'unavailable'}
        elif method in {'execute', 'add_selected_sku'}:
            action = data['action']
            args = data['args']
            intent = args.get('native_intent') or action
            self.operations.append(intent)
            self.actions.append((self.page, intent, (data.get('target') or {}).get('text')))
            if intent in self.fail_dispatch:
                return json.dumps(self.fail_dispatch[intent])
            if intent == 'ADD_SELECTED_SKU':
                assert method == 'add_selected_sku' and args['selected_sku_authorized']
                assert args['selected_sku_frame']
                if self.receipt_text:
                    target = self.routes.get((self.page, intent), self.page)
                    self.metadata.setdefault(target, {})['selectedAddReceipt'] = {
                        'handoff': args['selected_sku_handoff'], 'text': self.receipt_text}
            if intent == 'TYPE_SEARCH' and self.reject_input:
                return json.dumps({'ok': False, 'sent': self.reject_input.pop(0), 'error': 'target_changed'})
            if (self.page, intent) in self.routes:
                self.page = self.routes[self.page, intent]
            elif action == 'open_app':
                self.page = 'home'
            elif action == 'open_link':
                self.page = 'detail'
            elif intent == 'OPEN_SEARCH':
                self.page = 'input'
            elif intent == 'TYPE_SEARCH':
                self.query = args['text']
            elif intent == 'SUBMIT_SEARCH':
                self.submitted_query = self.query
                self.page = 'loading' if self.result_delay else 'results'
            elif intent == 'OPEN_DISCOUNT_PANEL' and not self.hold_panel:
                self.page = 'panel'
            elif intent == 'CLOSE_OFFER_VIEW':
                self.page = 'detail'
            elif intent == 'OPEN_CART':
                self.page = 'cart'
            answer = {'ok': True, 'sent': True}
        else:
            raise AssertionError('Unexpected device operation: ' + method)
        return json.dumps(answer)


class GuidedFlowTests(unittest.TestCase):
    def test_live_jd_home_recommendation_icon_does_not_stop_search(self):
        state=json.loads((ROOT/'tests/fixtures/jd-home-045.json').read_text())
        self.bridge.views['home']=state['targets']
        self.bridge.metadata['home']={k:state[k] for k in ('width','height','selectedSkuAdd')}
        self.task('JD',text='华为手机')
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:4],['open_app','OPEN_SEARCH','TYPE_SEARCH','SUBMIT_SEARCH'])
        self.assertNotIn('ADD_SELECTED_SKU',self.bridge.operations)

    def test_each_search_resume_can_return_to_shop_without_replaying_search(self):
        self.bridge.views['home'] = []
        self.task('JD')
        self.wait('search', 'ERROR')
        self.bridge.page = 'app'
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('search', 'ERROR')
        self.bridge.views.pop('home')
        self.bridge.page = 'app'
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('pick')
        self.assertEqual(self.bridge.operations.count('RESUME_SHOP'), 2)
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)

    def popup_home(self):
        # Shape of the recorded 2026-11-25 Taobao 限时福利 poplayer, scaled to 500x1000.
        rows = [node('home', '首页', 910), node('cart', '购物车', 920), node('mine', '我的淘宝', 940),
                node('search', '搜索框', 40, resource='shop:id/search'),
                node('pop', '限时福利砸中你', resource='com.taobao.taobao:id/poplayer_native_state_id',
                     bounds={'left': 53, 'top': 274, 'right': 447, 'bottom': 706}),
                node('popclose', '关闭按钮', bounds={'left': 226, 'top': 732, 'right': 274, 'bottom': 776})]
        return rows

    def test_home_popup_is_closed_before_the_search_bar_is_tapped(self):
        self.bridge.views['popup_home'] = self.popup_home()
        self.bridge.routes[('app', 'open_app')] = 'popup_home'
        self.bridge.routes[('popup_home', 'OPEN_SEARCH')] = 'popup_home'
        self.bridge.routes[('popup_home', 'CLOSE_POPUP')] = 'home'
        self.task()
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:5], ['open_app', 'CLOSE_POPUP', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertEqual(self.bridge.actions[1], ('popup_home', 'CLOSE_POPUP', '关闭按钮'))
        popup = next(e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_POPUP')
        self.assertIn('限时福利砸中你', popup['data']['texts'])

    def test_search_tap_swallowed_by_a_new_popup_is_sent_once_more_after_closing_it(self):
        self.bridge.views['popup_home'] = self.popup_home()
        self.bridge.views['home_again'] = [n for n in self.popup_home() if n['ref'] not in {'pop', 'popclose'}]
        # The popup appears as the search bar is tapped; the tap goes into it.
        self.bridge.routes[('home', 'OPEN_SEARCH')] = 'popup_home'
        self.bridge.routes[('popup_home', 'CLOSE_POPUP')] = 'home_again'
        self.task()
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:6],
                         ['open_app', 'OPEN_SEARCH', 'CLOSE_POPUP', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])

    def test_a_popup_that_will_not_close_stops_for_the_user_after_two_closes(self):
        self.bridge.views['popup_home'] = self.popup_home()
        self.bridge.routes[('app', 'open_app')] = 'popup_home'
        self.bridge.routes[('popup_home', 'CLOSE_POPUP')] = 'popup_home'
        self.task()
        until = time.monotonic() + 3
        while time.monotonic() < until and self.store.get_task(self.id)['status'] not in {'ERROR', 'PAUSED'}:
            time.sleep(.02)
        task = self.store.get_task(self.id)
        self.assertEqual(self.bridge.operations, ['open_app', 'CLOSE_POPUP', 'CLOSE_POPUP'])
        self.assertIn('弹窗挡住了搜索栏', task.get('error') or '')

    def test_a_refused_close_reads_the_page_again_without_waiting_for_the_popup_to_vanish(self):
        self.bridge.views['popup_home'] = self.popup_home()
        self.bridge.routes[('app', 'open_app')] = 'popup_home'
        self.bridge.fail_dispatch['CLOSE_POPUP'] = {'ok': False, 'sent': False, 'error': 'guided_page_changed'}
        waits = []
        original = self.runtime._guide_after
        def after(*args, **kwargs):
            waits.append(args)
            return original(*args, **kwargs)
        self.runtime._guide_after = after
        self.task()
        until = time.monotonic() + 3
        while time.monotonic() < until and self.store.get_task(self.id)['status'] not in {'ERROR', 'PAUSED'}:
            time.sleep(.02)
        self.assertEqual(self.bridge.operations, ['open_app', 'CLOSE_POPUP', 'CLOSE_POPUP'])
        # Only the app launch waited for a page; neither unsent close did.
        self.assertEqual(len(waits), 1)

    def test_jd_dynamic_search_bar_reaches_results(self):
        from test_guided_search import jd_home
        self.bridge.views['home'] = jd_home()
        self.task('JD', text='华为手机')
        self.wait('pick')
        self.assertEqual(self.bridge.operations[:4], ['open_app','OPEN_SEARCH','TYPE_SEARCH','SUBMIT_SEARCH'])
        self.assertTrue(any(e['kind']=='GUIDED_SEARCH_SURFACE' for e in self.store.events(self.id)))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'tasks', Path(self.tmp.name) / 'library')
        self.bridge = ShoppingBridge()
        self.engine = Mock()
        self.engine.status.return_value = {'active_roles': []}
        self.engine.research_sources.return_value = [{'url': 'https://brand.example/line', 'title': '品牌系列'}]
        self.demand = Mock(return_value={
            'status': 'SUCCESS', 'evidence_refs': ['https://brand.example/line'],
            'data': {'product_goal': TITLE, 'search_query': TITLE, 'source_platform': 'UNKNOWN',
                     'requirements': [], 'unknowns': []}})
        self.page_reader = Mock(return_value={
            'status': 'SUCCESS',
            'data': {
                'page': {'platform': 'TAOBAO_FAMILY', 'page_type': 'OFFER_PANEL'},
                'discount': {'offers': [{'source_text': '满300减20'}]},
            },
        })
        self.cart_reviewer = Mock(return_value={'data': {'target_identity_supported': True,
            'configuration_supported': True, 'quantity_supported': True}})
        self.semantic_end_pages=set()
        self.offer_reader = Mock(side_effect=read_offer_screens)
        self.engine.call.side_effect = lambda role, *args, **kwargs: (
            self.semantic_reader if role=='page_info' and args[1].get('subtask')=='READONLY_OFFER_BROWSE'
            else self.offer_reader if role == 'offer_reader'
            else self.demand if role == 'demand' else self.cart_reviewer if role == 'evidence_reviewer' else self.page_reader)(role, *args, **kwargs)
        device = _device_type(adb, targets_for_state)(self.store.data_dir, self.bridge)
        self.runtime = mobile_runtime_type(Runtime, self.bridge)(
            self.store,
            self.store.data_dir,
            device=device,
            text_reader=Mock(),
            engine=self.engine,
            execution_profile='pc_fused_v1',
        )
        self.runtime.text_reader.read.return_value = {'records': [{'text':'满300减20优惠券，可领取', 'bounds':[12,420,490,458]}]}
        self.runtime._pause = lambda *args: None

    def semantic_reader(self,role,task_id,request,**kwargs):
        # Only explicitly configured synthetic end pages have a complete model
        # response. Every other screen remains unknown, including old mocks.
        if self.bridge.page not in self.semantic_end_pages:return {}
        from test_offer_semantic_071 import answer
        return answer(request['frame_ref'])

    def semantic_end(self,*names):
        from PIL import Image
        import hashlib
        self.semantic_end_pages.update(names)
        self.bridge.image=lambda page,path:Image.new('RGB',(500,1000),tuple(hashlib.sha256(page.encode()).digest()[:3])).save(path)

    def tearDown(self):
        self.runtime.close()
        self.store.close()
        self.tmp.cleanup()

    def task(self, platform='TAOBAO_FAMILY', url='', text=TITLE, images=None, confirm=True):
        self.bridge.platform = JD if platform == 'JD' else TB
        self.id = self.store.create_task({'text': text, 'url': url, 'quantity': 1,
                                          'images': images or [], 'source_platform': platform})[
            'id'
        ]
        self.runtime.submit(self.id)
        if confirm:
            self.confirm_review()

    def confirm_review(self):
        task = self.wait('confirm_demand')
        choice = 'confirm_link' if task['manual_request']['review']['url'] else 'confirm_search'
        return self.choose(task, choice)

    def reading(self, section):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            context = self.store.get_task(self.id)['context']
            item = context.get('guided_readings', {}).get('source', {}).get(section, {})
            if item.get('state') in {'read', 'partial', 'unreadable', 'empty'}:
                return item
            time.sleep(.01)
        self.fail('reading did not finish: ' + section)

    def wait(self, step, status='HUMAN_WAIT'):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            task = self.store.get_task(self.id)
            # Existing scenarios exercise downstream offer/add recovery. Drive
            # the newly required human handoff explicitly when their assertion
            # is after it; test_user_cart separately asserts the pause itself.
            if (step != 'cart_select' and task['status'] == 'HUMAN_WAIT'
                    and task['context']['guided']['step'] == 'cart_select'
                    and task['manual_request']['title'] == '请勾选准备结算的商品'):
                self.choose(task, 'confirm_cart')
                continue
            if task['status'] == status and task['context']['guided']['step'] == step:
                return task
            if task['status'] == 'ERROR':
                if status == 'ERROR':
                    return task
                self.fail(task['error'])
            time.sleep(0.01)
        self.fail(str((task['status'], task['error'], task['context']['guided'], self.bridge.operations)))

    def choose(self, task, choice, **extra):
        invite = task['manual_request'] or task['context']['guided']['result_actions']
        return self.runtime.control(
            self.id, {'action': 'guided_step', 'choice': choice, 'handoff_id': invite['id'], **extra}
        )

    def test_taobao_search_and_selection_have_no_frames_or_model_candidates(self):
        self.task()
        pick = self.wait('pick')
        self.assertEqual(self.bridge.operations, ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertIn('搜索完成', pick['manual_request']['instructions'])
        self.demand.assert_called_once()
        # A named product needs no web search; only "current model" requests do.
        self.assertFalse(self.demand.call_args.args[2]['web_search'])
        self.page_reader.assert_not_called()
        count = self.bridge.calls.count('guided_state')
        for visible in ('detail', 'results', 'detail'):
            self.bridge.page = visible
            self.runtime.status()
        self.assertEqual(self.bridge.calls.count('guided_state'), count)
        with self.assertRaises(RuntimeError):
            self.runtime.observe(self.id)
        with self.assertRaises(ValueError):
            self.choose(pick, 'detail', actor='automation')
        self.choose(pick, 'detail')
        add = self.wait('add')
        with self.assertRaises(ValueError):
            self.choose(pick, 'detail')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
        self.assertIn('可领取', self.reading('offers')['note'])
        self.bridge.page = 'detail'
        self.choose(add, 'open_cart')
        done = self.wait('result', 'COMPLETED')
        facts = done['context']['guided']['cart']
        self.assertEqual(
            (facts['quantity'], facts['basket_total_minor']), (1, 28000)
        )
        self.assertEqual(facts['selected_items'][0]['spec'], '规格：512 GB')
        self.assertIn('待结算商品', done['result']['summary'])
        self.assertEqual(done['context']['guided']['cart_signature'], 'cart-state')
        self.assertIsNone(_overlay_task(done))
        # Completion is now committed before returning to DP. Wait for the
        # separate foreground handoff rather than racing the completed checkpoint.
        deadline = time.monotonic() + 3
        while not any(e['kind'] == 'GUIDED_RETURN_APP' for e in self.store.events(self.id)) and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.bridge.shown_tasks, [(self.id, 'cart')])
        self.assertIn('GUIDED_RETURN_APP', [e['kind'] for e in self.store.events(self.id)])
        # The drawer fits on screen: its end is proven, so no end-audit pictures.
        self.assertEqual(self.bridge.pictures, ['detail', 'panel', 'detail', 'cart', 'cart'])
        self.assertNotEqual(done['context']['guided']['add_evidence']['frame_ref'],
                            done['context']['guided_readings']['source']['detail']['ref'])
        self.assertNotIn('observe', self.bridge.calls)
        self.bridge.other_checked = True
        self.choose(done, 'refresh')
        newer = self.wait('result', 'COMPLETED')
        self.assertIsNone(newer['context']['guided']['cart']['target_total_minor'])
        self.assertEqual(self.bridge.operations.count('OPEN_CART'), 1)

    def test_jd_direct_link_does_not_search_or_ask_to_select_again(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.assertEqual(self.bridge.operations, ['open_link', 'OPEN_DISCOUNT_PANEL', 'CLOSE_OFFER_VIEW'])
        self.assertEqual(self.bridge.page, 'detail')
        self.demand.assert_called_once()
        self.bridge.page = 'cart'
        self.choose(add, 'read_cart')
        self.wait('result', 'COMPLETED')
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_jd_waits_for_research_then_types_model_query_before_handoff(self):
        entered, release = threading.Event(), threading.Event()
        research = copy.deepcopy(self.demand.return_value)
        research['data']['search_query'] = '轻薄笔记本 32GB'
        def resolve(*args, **kwargs):
            entered.set()
            release.wait(2)
            return research
        self.demand.side_effect = resolve
        self.bridge.result_delay = 4
        self.task('JD', text='京东办公电脑', confirm=False)
        try:
            self.assertTrue(entered.wait(1))
            task = self.store.get_task(self.id)
            self.assertEqual((task['phase'], task['context']['guided']['step']), ('DEMAND', 'demand'))
            self.assertIsNone(task.get('manual_request'))
            self.assertEqual(self.bridge.operations, [])
        finally:
            release.set()
        review = self.wait('confirm_demand')
        self.assertEqual(review['manual_request']['type'], 'guided_demand')
        self.assertEqual(review['manual_request']['review']['query'], research['data']['search_query'])
        self.assertNotIn('guided_state', self.bridge.calls)
        self.assertEqual(self.bridge.operations, [])
        self.confirm_review()
        pick = self.wait('pick')
        self.assertEqual(self.bridge.operations, ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.assertEqual(self.bridge.submitted_query, research['data']['search_query'])
        # The worker saves HUMAN_WAIT and then appends its handoff event under
        # this condition. Wait for that transition to finish before auditing
        # event order; a state-only poll can otherwise observe the middle.
        with self.runtime._condition:
            events = [e['kind'] for e in self.store.events(self.id)]
        self.assertLess(events.index('GUIDED_RESULTS_VERIFIED'), max(i for i, e in enumerate(events) if e == 'GUIDED_HANDOFF'))
        self.assertTrue(pick['context']['guided']['result_ref'])
        self.assertEqual(self.bridge.calls.count('guided_picture'), 0)

    def test_research_failure_never_opens_shopping_or_hands_off(self):
        self.demand.side_effect = RuntimeError('千问 HTTP 503')
        self.task(text='耳机', confirm=False)
        task = self.wait('demand', 'ERROR')
        self.assertIn('千问 HTTP 503', task['error'])
        self.assertIsNone(task['manual_request'])
        self.assertEqual(self.bridge.operations, [])

    def test_image_only_requirement_supplies_its_attachment_before_search(self):
        reference = str(Path(self.tmp.name) / 'uploaded.png')
        self.task(text='', images=[{'path': reference}])
        self.wait('pick')
        self.assertEqual(self.demand.call_args.kwargs['images'], [reference])
        self.assertEqual(self.bridge.submitted_query, TITLE)
        self.assertNotIn('guided_picture', self.bridge.calls)

    def test_unrelated_app_never_receives_input_and_retry_starts_ai_search(self):
        self.bridge.page = 'foreign'
        self.task()
        failed = self.wait('search', 'ERROR')
        self.assertIsNone(failed['manual_request'])
        self.assertEqual(self.bridge.operations, [])
        self.bridge.page = 'app'
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('pick')
        self.assertEqual(self.bridge.submitted_query, TITLE)
        self.demand.assert_called_once()

    def test_uncited_latest_product_waits_for_the_user_to_check_the_model(self):
        # Nothing is typed before confirmation; an uncited current-model term is
        # shown with a check note instead of ending the task.
        self.engine.research_sources.return_value = []
        self.task(text='最新款笔记本', confirm=False)
        task = self.wait('confirm_demand')
        self.assertIn('核对搜索词里的型号', ' '.join(task['context']['demand']['unknowns']))
        ready = next(e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_DEMAND_READY')
        self.assertEqual(ready['message'], '型号未能联网核实，请核对后开始')
        self.assertEqual(self.bridge.operations, [])

    def test_current_on_sale_requirement_searches_and_flags_missing_sources(self):
        self.engine.research_sources.return_value = []
        self.task(text='当前在售的轻薄本', confirm=False)
        task = self.wait('confirm_demand')
        self.assertTrue(self.demand.call_args.args[2]['web_search'])
        self.assertTrue(self.demand.call_args.args[2]['fast_search_term'])
        self.assertEqual(task['context']['current_product_resolution']['sources'], [])
        self.assertEqual(self.bridge.operations, [])

    def test_named_product_does_not_reuse_old_research_or_claim_web_verification(self):
        self.task(text='小米18 Pro', confirm=False)
        task = self.wait('confirm_demand')
        self.assertFalse(self.demand.call_args.args[2]['web_search'])
        self.engine.research_sources.assert_not_called()
        self.assertEqual(task['context']['current_product_resolution']['sources'], [])
        ready = next(e for e in self.store.events(self.id) if e['kind'] == 'GUIDED_DEMAND_READY')
        self.assertEqual(ready['message'], '需求已整理，请核对后开始')

    def test_stale_results_stay_in_search_and_resume_verifies_without_resubmitting(self):
        self.bridge.result_caption = '上次的搜索词'
        self.task()
        failed = self.wait('search', 'ERROR')
        self.assertIsNone(failed['manual_request'])
        self.assertNotIn('pick', [e['data'].get('step') for e in self.store.events(self.id) if e['kind'] == 'GUIDED_HANDOFF'])
        self.bridge.result_caption = TITLE
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('pick')
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)
        self.demand.assert_called_once()

    def test_local_results_for_the_same_query_are_not_a_product_selection_handoff(self):
        self.bridge.scoped_hint = '小时达搜索'
        self.task('JD')
        self.assertIsNone(self.wait('search', 'ERROR')['manual_request'])
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)

    def test_unsent_search_input_has_bounded_retries_per_explicit_resume(self):
        self.bridge.reject_input = [False, False, False, False]
        self.task()
        failed = self.wait('search', 'ERROR')
        self.assertIn('输入未发出',failed['error'])
        self.assertEqual(self.bridge.operations.count('TYPE_SEARCH'), 3)
        self.assertNotIn('SUBMIT_SEARCH', self.bridge.operations)
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('pick')
        self.assertEqual(self.bridge.operations.count('TYPE_SEARCH'), 5)
        self.assertEqual(self.bridge.operations.count('SUBMIT_SEARCH'), 1)

    def test_uncertain_sent_input_is_never_replayed(self):
        self.bridge.reject_input = [True]
        self.task()
        self.wait('search', 'ERROR')
        self.runtime.control(self.id, {'action': 'resume'})
        self.wait('search', 'ERROR')
        self.assertEqual(self.bridge.operations.count('TYPE_SEARCH'), 1)

    def test_empty_results_are_not_offered_for_selection(self):
        self.bridge.scoped_hint = '没有找到相关商品'
        self.task()
        task = self.wait('search', 'ERROR')
        self.assertIn('未返回匹配商品', task['error'])
        self.assertIsNone(task['manual_request'])

    def test_another_platform_is_opt_in_and_retains_first_report(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.page = 'cart'
        self.choose(add, 'read_cart')
        done = self.wait('result', 'COMPLETED')
        first = copy.deepcopy(done['result']['platform_reports']['source'])
        context = self.store.get_task(self.id)['context']
        context['guided']['reading_epoch'] = 'source-epoch'
        self.store.update_task(self.id, {'context': context})
        self.bridge.page = 'app'
        self.bridge.platform = TB
        self.choose(done, 'compare')
        second = self.wait('pick')
        self.assertEqual(second['platform'], 'TAOBAO_FAMILY')
        # Not a pause: the source side's background readings keep their epoch.
        self.assertEqual(second['context']['guided']['reading_epoch'], 'source-epoch')
        # The confirmed search term plus the bought spec, not the source listing title.
        self.assertEqual(self.bridge.query, second['context']['guided']['query'])
        self.assertTrue(self.bridge.query.endswith('512 GB'))
        first['cart_observing']=False
        first['purchase']['baseline']['observing']=False
        self.assertEqual(second['context']['platform_reports']['source'], first)
        self.demand.assert_called_once()
        self.assertEqual(self.bridge.pictures, ['detail', 'panel', 'cart', 'cart'])

    def test_resume_after_interrupted_picture_requires_new_invitation(self):
        self.task()
        pick = self.wait('pick')
        self.runtime.control(self.id, {'action': 'pause'})
        context = self.store.get_task(self.id)['context']
        context['guided']['step'] = 'picture_offers'
        self.store.update_task(self.id, {'context': context, 'manual_request': None})
        self.runtime.control(self.id, {'action': 'resume'})
        restored = self.wait('offers_wait')
        self.assertNotEqual(restored['manual_request']['id'], pick['manual_request']['id'])
        self.assertNotIn('guided_picture', self.bridge.calls)

    def test_ambiguous_and_unchanged_offer_controls_never_replay(self):
        self.task('JD')
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.hold_panel = True
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        self.assertIn('未核实到展开的优惠明细', waiting['manual_request']['instructions'])
        self.choose(waiting, 'picture_offers')
        self.wait('offers_wait')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)

    def test_claim_only_and_protected_pages_never_trigger_capture_or_claim(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.unsafe = True
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        self.assertNotIn('OPEN_DISCOUNT_PANEL', self.bridge.operations)
        self.bridge.page = 'blocked'
        self.choose(waiting, 'picture_offers')
        blocked = self.wait('blocked')
        self.assertTrue(all(page == 'detail' for page in self.bridge.pictures))
        self.runtime.control(self.id, {'action': 'pause'})
        with self.assertRaises(ValueError):
            self.choose(blocked, 'recover')

    def test_failed_picture_retries_fresh_capture_with_a_bound(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'panel'
        self.bridge.fail_picture = True
        self.choose(pick, 'detail')
        waiting = self.wait('offers_wait')
        self.bridge.page = 'panel'
        self.choose(waiting, 'picture_offers')
        again = self.wait('offers_wait')
        self.bridge.page = 'panel'
        self.choose(again, 'picture_offers')
        self.wait('offers_wait')
        self.assertEqual(self.bridge.calls.count('guided_picture'), 9)  # Three per explicit handoff.
        self.demand.assert_called_once()
        self.page_reader.assert_not_called()

    def test_model_reads_overlap_navigation_and_cart_handoff(self):
        # The product page's title is in the accessibility tree: only the offer image needs the model.
        started = {stage: threading.Event() for stage in ('DETAIL_OFFER_ENTRY', 'READ_OFFERS')}
        release = threading.Event()

        def slow(role, task_id, request, **kwargs):
            ref = request['input_refs'][0]
            stage = request['subtask']
            started[stage].set()
            release.wait(5)
            if stage == 'DETAIL_OFFER_ENTRY':
                return {'data': {'page': {'platform': 'TAOBAO_FAMILY', 'page_type': 'PRODUCT_DETAIL'},
                                 'details': {'identity_supported': True, 'product_title': TITLE, 'shop': '示例店'}}}
            return {'data': {'page': {'platform': 'TAOBAO_FAMILY', 'page_type': 'OFFER_PANEL'},
                             'discount': {'offers': [{'source_text': '满400减40', 'evidence_ref': ref}]}}}

        def slow_screens(role, task_id, request, **kwargs):
            # 0.6.0: the offer screens of one scan are read together in one text call.
            started['READ_OFFERS'].set()
            release.wait(5)
            return read_offer_screens(role, task_id, request)

        self.runtime.text_reader.read.return_value = {'records': [{'text':'满400减40'}]}
        self.page_reader.side_effect = slow
        self.offer_reader.side_effect = slow_screens
        self.bridge.page = 'detail'
        self.bridge.views['detail'] = self.bridge.state()['targets'] + [node('shopname', '示例旗舰店', 260)]
        self.bridge.page = 'app'
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        try:
            self.choose(pick, 'detail')
            add = self.wait('add')
            self.assertTrue(started['READ_OFFERS'].wait(1))
            self.assertFalse(started['DETAIL_OFFER_ENTRY'].is_set())
            # End-audit uses a fresh dedicated image; legacy close rebinds a
            # separate ordinary image. Neither is another offer-reading job.
            self.assertEqual(self.bridge.pictures, ['detail', 'panel'])
            self.assertEqual(add['context']['guided_readings']['source']['offers']['state'], 'pending')
            self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)
            self.bridge.page = 'receipt'
            self.choose(add, 'open_cart')
            done = self.wait('result', 'COMPLETED')
            self.assertEqual(self.bridge.pictures, ['detail', 'panel', 'receipt', 'cart', 'cart'])
            proof = done['context']['guided']['add_evidence']
            self.assertEqual((proof['spec'], proof['quantity'], proof['receipt']), ('已选：512 GB', 1, '已加入购物车'))
        finally:
            release.set()
        self.reading('offers')
        self.reading('detail')
        task = self.store.get_task(self.id)
        self.assertIn('满400减40', task['result']['summary'])
        self.assertEqual(task['result']['platform_reports']['source']['detail_facts']['shop'], '示例旗舰店')
        self.assertEqual(task['context']['guided']['cart']['basket_total_minor'], 28000)

    def test_revision_replaces_invitation_and_requires_fresh_confirmation(self):
        self.task(confirm=False)
        first = self.wait('confirm_demand')
        with self.assertRaises(ValueError):
            self.choose(first, 'confirm_search', actor='cart_observer')
        with self.assertRaises(ValueError):
            self.choose(first, 'revise_demand', note=' ')
        self.demand.return_value['data'].update(search_query='示例 512GB', source_platform='JD')
        self.choose(first, 'revise_demand', note='改在京东搜 512GB')
        second = self.wait('confirm_demand')
        self.assertEqual(second['manual_request']['review']['query'], '示例 512GB')
        self.assertEqual(second['manual_request']['platform'], 'JD')
        self.assertEqual(self.demand.call_args.args[2]['human_clarifications'][-1]['note'], '改在京东搜 512GB')
        self.assertEqual(self.bridge.operations, [])
        with self.assertRaises(ValueError):
            self.choose(first, 'confirm_search')
        self.bridge.platform = JD
        self.choose(second, 'confirm_search')
        self.wait('pick')
        self.assertEqual(self.bridge.submitted_query, '示例 512GB')


    def test_saved_cart_image_can_finish_price_after_the_phone_changes(self):
        entered,release=threading.Event(),threading.Event()
        invite=self.selected_panel(after='missing_total');self.choose(invite,'add_selected')
        waiting=self.wait('cart_select');self.reading('offers')
        def delayed_ocr(frame):
            entered.set();release.wait(3)
            return {'records':[{'text':'合计：¥280.00','bounds':[20,871,250,896]},
                               {'text':'结算(1)','bounds':[300,930,490,970]}]}
        self.runtime.text_reader.read.side_effect=delayed_ocr
        try:
            self.choose(waiting,'confirm_cart');self.assertTrue(entered.wait(1));self.bridge.page='foreign'
        finally: release.set()
        done=self.wait('result','COMPLETED')
        self.assertEqual(done['context']['guided']['cart']['basket_total_minor'],28000)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertIsNone(done['context']['guided']['cart']['target_total_minor'])

    def test_late_offer_result_stays_with_its_original_platform(self):
        started, release = threading.Event(), threading.Event()
        def delayed(role, task_id, request, **kwargs):
            started.set()
            release.wait(3)
            return read_offer_screens(role, task_id, request)
        self.runtime.text_reader.read.return_value = {'records': [{'text':'满900减90'}]}
        self.offer_reader.side_effect = delayed
        self.task('JD', 'https://item.jd.com/123456.html')
        try:
            add = self.wait('add')
            self.assertTrue(started.wait(1))
            self.bridge.page = 'cart'
            self.choose(add, 'read_cart')
            done = self.wait('result', 'COMPLETED')
            self.bridge.platform, self.bridge.page = TB, 'app'
            self.choose(done, 'compare')
            self.wait('pick')
        finally:
            release.set()
        self.reading('offers')
        task = self.store.get_task(self.id)
        self.assertIn('满900减90', str(task['context']['platform_reports']['source']['offers']))
        self.assertNotIn('满900减90', str(task['context']['guided']))

    def test_tour_collects_nested_viewers_without_scrolling_product_detail(self):
        self.semantic_end('last')
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        detail = self.bridge.state()['targets']
        self.bridge.views['before_entry'] = [n for n in detail if n['ref'] != 'offer']
        def sheet(heading, term, *more):
            return [node('head', heading, 160), node('close', '关闭', 90), node('term', term, 320),
                    node('claim', '立即领取红包', 550), *more]
        self.bridge.views.update({
            'first': sheet('优惠明细', '店铺券满300减20', node('link', '红包详情', 420)),
            'packet': sheet('红包详情', '红包满100减8', node('end', '已经到底了', 860)),
            'middle': sheet('优惠明细', '政府补贴减50元'),
            'last': sheet('优惠明细', '店铺券满500减40', node('end', '没有更多优惠', 880))})
        self.bridge.routes.update({
            ('before_entry', 'FIND_OFFER_ENTRY'): 'detail',
            ('detail', 'OPEN_DISCOUNT_PANEL'): 'first',
            ('first', 'OPEN_OFFER_SECTION'): 'packet',
            ('packet', 'CLOSE_OFFER_VIEW'): 'first',
            ('first', 'SCROLL_OFFER_CONTENT'): 'middle',
            ('middle', 'SCROLL_OFFER_CONTENT'): 'last'})
        self.runtime.text_reader.read.side_effect = lambda frame: {'records': self.bridge.frame_text.get(frame['screenshot_path'], [])}
        self.bridge.page = 'detail'
        slow, release = threading.Event(), threading.Event()
        def delayed(role, task_id, request, **kwargs):
            # One background text read covers all four saved screens of the scan.
            if not slow.is_set():
                slow.set()
                self.assertEqual(len(request['frames']), 4)
                release.wait(4)
            return {}
        self.offer_reader.side_effect = delayed
        try:
            self.choose(pick, 'detail')
            add = self.wait('add')
            self.assertTrue(slow.wait(1))
            guide = add['context']['guided']
            evidence = guide['offer_evidence']
            self.assertEqual(len(evidence), 4)
            self.assertEqual(len({e['ref'] for e in evidence}), 4)
            self.assertIn('红包详情', evidence[1]['route'])
            self.assertEqual(guide['offer_coverage'], 'partial')
            self.assertIn('其他已存页面完整性未逐页核实',guide['offer_coverage_note'])
            self.assertEqual([b['id'] for b in add['manual_request']['buttons']], ['add_selected', 'finish'])
            self.assertTrue(all((self.store.data_dir/'tasks'/self.id/Path(e['url']).name).is_file() for e in evidence))
            self.assertEqual(self.bridge.operations.count('FIND_OFFER_ENTRY'), 0)
            self.assertEqual(self.bridge.operations.count('SCROLL_OFFER_CONTENT'), 2)
            self.assertFalse(any(t and '领取' in t for _, _, t in self.bridge.actions))
            self.bridge.page = 'receipt'
            self.choose(add, 'open_cart')
            done = self.wait('result', 'COMPLETED')
            self.assertEqual(done['context']['guided']['cart']['basket_total_minor'], 28000)
            phone_calls = sum(c in {'execute','guided_state','guided_picture','observe'} for c in self.bridge.calls)
        finally:
            release.set()
        for key in self.store.get_task(self.id)['context']['guided_readings']['source']:
            if key.startswith('offers'):
                self.reading(key)
        report = self.store.get_task(self.id)['result']['platform_reports']['source']
        rows = {o['text']: o['evidence_refs'] for o in report['offers']}
        self.assertEqual(rows['红包满100减8'], [evidence[1]['ref']])
        self.assertEqual(rows['政府补贴减50元'], [evidence[2]['ref']])
        self.assertEqual(len(report['offer_evidence']), 4)
        self.assertEqual(sum(c in {'execute','guided_state','guided_picture','observe'} for c in self.bridge.calls), phone_calls)

    def test_inline_breakdown_with_purchase_bar_is_saved_and_static_scroll_stops(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.bridge.views['inline'] = self.bridge.state()['targets'] + [
            node('more', '更多优惠', 310), node('applied', '已享优惠详情', 370),
            node('rule', '满500减50优惠券，可叠加', 490)]
        self.bridge.page = 'inline'
        self.choose(pick, 'detail')
        add = self.wait('add')
        self.assertNotIn('OPEN_DISCOUNT_PANEL', self.bridge.operations)
        self.assertEqual(self.bridge.operations.count('SCROLL_OFFER_CONTENT'), 0)
        self.assertEqual(len(add['context']['guided']['offer_evidence']), 1)
        self.assertIn('未能继续向下浏览', add['context']['guided']['offer_coverage_note'])
        self.assertNotIn('已浏览至页底', add['context']['guided']['offer_coverage_note'])

    def test_visual_only_webview_changes_are_saved_even_with_an_unchanged_tree(self):
        from PIL import Image
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'panel'
        sparse = [n for n in self.bridge.state()['targets'] if n['ref'] != 'end']
        self.bridge.views.update(sparse=sparse, second=sparse, last=sparse+[node('end', '已到底部', 880)])
        self.bridge.routes.update({('sparse','SCROLL_OFFER_CONTENT'):'second', ('second','SCROLL_OFFER_CONTENT'):'last'})
        self.semantic_end_pages.add('last')
        self.bridge.image = lambda page, path: Image.new('L',(500,1000), {'sparse':40,'second':160,'last':220}[page]).save(path)
        self.bridge.page = 'sparse'
        self.choose(pick, 'detail')
        guide = self.wait('add')['context']['guided']
        self.assertEqual(len(guide['offer_evidence']), 3)
        self.assertEqual(guide['offer_coverage'], 'partial')
        self.assertIn('其他已存页面完整性未逐页核实',guide['offer_coverage_note'])

    def test_protected_screen_interrupts_mid_tour_and_preserves_first_frame(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'panel'
        self.bridge.views['scroll'] = [n for n in self.bridge.state()['targets'] if n['ref'] != 'end']
        self.bridge.routes['scroll','SCROLL_OFFER_CONTENT'] = 'blocked'
        self.bridge.page = 'scroll'
        self.choose(pick, 'detail')
        guide = self.wait('blocked')['context']['guided']
        self.assertEqual(len(guide['offer_evidence']), 1)
        self.assertEqual(self.bridge.pictures, ['scroll'])

    def test_previous_cart_button_navigates_once_even_if_cart_does_not_open(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.page = 'detail'
        self.bridge.routes['detail','OPEN_CART'] = 'detail'
        self.choose(add, 'read_cart')
        waiting = self.wait('cart_wait')
        self.assertEqual([b['id'] for b in waiting['manual_request']['buttons']], ['picture_cart', 'finish'])
        for _ in range(2):
            self.choose(waiting, 'picture_cart')
            waiting = self.wait('cart_wait')
        self.assertEqual(self.bridge.operations.count('OPEN_CART'), 1)
        self.assertFalse(waiting['context']['guided'].get('cart_ref'))
        self.bridge.page = 'cart'
        self.choose(waiting, 'picture_cart')
        self.wait('result', 'COMPLETED')
        self.assertEqual(self.bridge.operations.count('OPEN_CART'), 1)

    def test_verified_home_cart_fallback_is_used_after_receipt_without_destination(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.page = 'receipt'
        self.bridge.views['no_entry'] = [n for n in self.bridge.state()['targets'] if n['ref'] != 'go']
        self.bridge.page = 'no_entry'
        self.choose(add, 'open_cart')
        fact = self.wait('result', 'COMPLETED')['context']['guided']
        self.assertEqual(self.bridge.operations[-2:], ['CART_HOME', 'OPEN_CART'])
        self.assertTrue(fact['add_evidence']['receipt'])

    def test_unsent_home_trip_to_the_cart_is_retried(self):
        # 0.6.0 JD: CART_HOME came back page_state_changed / not sent and the user
        # had to open the cart by hand.
        class Once(dict):
            def __getitem__(self, key):
                return self.pop(key)
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.page = 'receipt'
        self.bridge.views['no_entry'] = [n for n in self.bridge.state()['targets'] if n['ref'] != 'go']
        self.bridge.page = 'no_entry'
        self.bridge.fail_dispatch = Once(CART_HOME={'ok': False, 'sent': False, 'error': 'page_state_changed'})
        self.choose(add, 'open_cart')
        self.wait('result', 'COMPLETED')
        self.assertEqual(self.bridge.operations[-3:], ['CART_HOME', 'CART_HOME', 'OPEN_CART'])

    def test_unsent_cart_tab_tap_on_a_rebuilding_home_is_retried(self):
        # 0.6.1 JD: after CART_HOME the tab bar was rebuilding; OPEN_CART came back
        # target_changed and then guided_target_unavailable (both unsent).
        class Twice(dict):
            def __init__(self, **kw):
                super().__init__(**kw); self.left = 2
            def __contains__(self, key):
                return super().__contains__(key) and self.left > 0
            def __getitem__(self, key):
                self.left -= 1
                return super().__getitem__(key) if self.left else {'ok': False, 'sent': False, 'error': 'guided_target_unavailable'}
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.page = 'receipt'
        self.bridge.views['no_entry'] = [n for n in self.bridge.state()['targets'] if n['ref'] != 'go']
        self.bridge.page = 'no_entry'
        self.bridge.fail_dispatch = Twice(OPEN_CART={'ok': False, 'sent': False, 'error': 'target_changed'})
        self.choose(add, 'open_cart')
        self.wait('result', 'COMPLETED')
        self.assertEqual(self.bridge.operations[-4:], ['CART_HOME', 'OPEN_CART', 'OPEN_CART', 'OPEN_CART'])

    def test_retry_after_verification_keeps_the_visible_results_of_the_submitted_search(self):
        # 0.6.0 JD: a verification page followed the submitted search; after the
        # user cleared it the retry reopened the app and searched again.
        from guided_retry import retry_capability
        self.bridge.routes['input', 'SUBMIT_SEARCH'] = 'blocked'
        self.task()
        failed = self.wait('search', 'ERROR')
        self.assertEqual(self.bridge.operations, ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])
        self.bridge.submitted_query = failed['context']['guided']['query']
        self.bridge.page = 'results'
        self.runtime.control(self.id, {'action': 'retry_step', 'token': retry_capability(failed)['token']})
        self.wait('pick')
        self.assertEqual(self.bridge.operations, ['open_app', 'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'])

    def test_scan_stays_in_opened_viewer_without_following_background_links(self):
        self.semantic_end('red')
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        detail = [n for n in self.bridge.state()['targets'] if n['ref'] != 'offer']
        self.bridge.views['two'] = detail + [node('red','红包详情', 430),node('aid','政府补贴详情',530)]
        def panel(name, term):
            return [node('name',name,120),node('close','关闭',85),node('term',term,380),node('end','已到底部',820)]
        self.bridge.views['red'] = panel('红包详情','红包满100减8')
        self.bridge.views['aid'] = panel('政府补贴详情','政府补贴减100元')
        self.bridge.routes.update({('two','OPEN_DISCOUNT_PANEL'):'red', ('red','CLOSE_OFFER_VIEW'):'two_after',
                                   ('two_after','OPEN_DISCOUNT_PANEL'):'aid'})
        self.bridge.views['two_after'] = self.bridge.views['two']
        self.bridge.page = 'two'
        self.choose(pick,'detail')
        guide = self.wait('add')['context']['guided']
        self.assertEqual([e['route'] for e in guide['offer_evidence']], ['红包详情'])
        self.assertEqual(guide['offer_coverage'], 'complete')


    def test_taobao_add_receipt_and_cart_window_without_select_all_reach_quote(self):
        self.task()
        pick = self.wait('pick')
        self.bridge.page = 'detail'
        self.choose(pick, 'detail')
        add = self.wait('add')
        self.bridge.page = 'cart'
        self.bridge.views['new_cart'] = [n for n in self.bridge.state()['targets'] if n['ref'] not in {'all','pay'}]
        self.bridge.views['new_cart'].append(node('count','已选1件',915))
        self.bridge.metadata['new_cart'] = {'windowId': 19, 'cartPageEvidence': 'cart_activity',
            'cartActivityClass': 'com.taobao.android.trade.cart.CartActivity'}
        self.bridge.routes['detail','OPEN_CART'] = 'new_cart'
        self.bridge.page = 'detail'
        self.runtime.text_reader.read.return_value = {'records':[{'text':'加购成功','bounds':[375,110,445,160]}]}
        self.choose(add, 'open_cart')
        done = self.wait('result','COMPLETED')
        self.reading('add')
        self.assertEqual(self.store.get_task(self.id)['context']['guided']['add_evidence']['receipt'],'加购成功')
        self.assertEqual(done['context']['guided']['cart']['basket_total_minor'], 28000)
        self.assertEqual(self.bridge.operations.count('OPEN_CART'),1)
        checks = [e['data'] for e in self.store.events(self.id) if e['kind']=='GUIDED_CART_CHECK']
        self.assertEqual(checks[-1]['arrival_evidence'],'cart_activity')
        self.assertTrue(any(check['window_changed'] for check in checks))
        self.assertTrue(checks[-1]['frame_ref'])

    def selected_panel(self, after='receipt', spec='512 GB', extra=()):
        self.task('JD', 'https://item.jd.com/123456.html')
        invitation = self.wait('add')
        self.bridge.views['chosen'] = [node('product', TITLE, 170, resource='shop:id/item_title'),
            node('spec', '已选：' + spec, 330), node('qty', '数量：1', 450), node('add', '加入购物车', 900), *extra]
        self.bridge.metadata['chosen'] = {'selectedSkuAdd': {'targetRef':'add', 'spec':spec, 'quantity':1}}
        self.bridge.routes['chosen', 'ADD_SELECTED_SKU'] = after
        self.bridge.page = 'chosen'
        return invitation

    def test_old_blocked_not_sent_add_resumes_original_authorization_before_cart(self):
        invite=self.selected_panel(after='cart')
        self.bridge.fail_dispatch['ADD_SELECTED_SKU']={'ok':False,'sent':False,'error':'capture_window_obscured'}
        self.choose(invite,'add_selected')
        task=self.wait('add_selected','ERROR')
        # Install the legacy fixture atomically with respect to background
        # reading projection, just as production task controls do.
        with self.runtime._condition:
            task=self.store.get_task(self.id)
            context=task['context']; guide=context['guided']
            original=guide['selected_add_handoff']
            guide.update(step='blocked',resume_step='read_cart')
            self.store.update_task(self.id,{'context':context,'status':'PAUSED','manual_request':{
                'id':'legacy-blocked','type':'guided_shop','buttons':[{'id':'recover','label':'恢复'}]}})
            self.bridge.fail_dispatch.clear()
            self.runtime.control(self.id,{'action':'resume'})
        task=self.wait('result','COMPLETED')
        self.assertEqual(task['context']['guided']['selected_add_handoff'],original)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),2)
        self.assertEqual(task['context']['guided']['add_evidence']['dispatch'],'sent')

    def test_detail_entry_opens_sheet_then_adds_and_checks_cart_without_handoff(self):
        invite = self.selected_panel(after='cart')
        self.bridge.metadata['detail'] = {'selectedSkuAdd': {'targetRef':'add','operation':'entry'}}
        self.bridge.routes['detail','ADD_SELECTED_SKU'] = 'chosen'
        self.bridge.page = 'detail'
        self.choose(invite,'add_selected')
        guide = self.wait('result','COMPLETED')['context']['guided']
        self.assertEqual([x['operation'] for x in guide['selected_transitions']], ['entry','add'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),2)
        self.assertEqual(guide['cart']['basket_total_minor'],28000)
        self.assertEqual(guide['add_evidence']['spec'],'512 GB')

    def test_plain_sku_confirmation_without_receipt_inspects_cart_without_adding_again(self):
        invite = self.selected_panel(after='cart')
        self.bridge.views['confirm'] = [node('heading','套餐',500),node('confirm','确定',900)]
        self.bridge.metadata['confirm'] = {'selectedSkuAdd': {'targetRef':'confirm','operation':'confirm','spec':'512 GB','quantity':1}}
        self.bridge.metadata['detail'] = {'selectedSkuAdd': {'targetRef':'add','operation':'entry'}}
        self.bridge.routes['confirm','ADD_SELECTED_SKU'] = 'detail'
        self.bridge.routes['detail','ADD_SELECTED_SKU'] = 'chosen'
        self.bridge.page = 'confirm'
        self.choose(invite,'add_selected')
        guide = self.wait('result','COMPLETED')['context']['guided']
        self.assertEqual([x['operation'] for x in guide['selected_transitions']], ['confirm'])
        self.assertEqual(guide['add_evidence']['selection_frame_ref'],guide['selected_transitions'][0]['frame_ref'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_opaque_confirmation_without_receipt_never_replays_detail_add(self):
        invite = self.selected_panel(after='cart')
        for name, operation, label in [('confirm','confirm','确定'),('detail','entry','加入购物车'),('chosen','add','确定')]:
            self.bridge.views[name] = []
            self.bridge.metadata[name] = {}
            self.bridge.picture_metadata[name] = {'selectedSkuAdd':{'targetRef':'visual:selected-add','visual':True,
                'text':label,'bounds':[180,900,320,950],'operation':operation}}
        self.bridge.routes['confirm','ADD_SELECTED_SKU']='detail'
        self.bridge.routes['detail','ADD_SELECTED_SKU']='chosen'
        self.bridge.page='confirm'
        self.choose(invite,'add_selected')
        guide=self.wait('result','COMPLETED')['context']['guided']
        self.assertEqual(len(set(t['frame_ref'] for t in guide['selected_transitions'])),1)
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_detail_entry_that_adds_directly_does_not_click_again(self):
        invite = self.selected_panel(after='receipt')
        self.bridge.metadata['chosen']['selectedSkuAdd']['operation']='entry'
        self.choose(invite,'add_selected')
        self.wait('result','COMPLETED')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_uncertain_entry_never_advances_to_another_add(self):
        invite = self.selected_panel()
        self.bridge.metadata['chosen']['selectedSkuAdd']['operation']='entry'
        self.bridge.fail_dispatch['ADD_SELECTED_SKU']={'ok':False,'sent':True,'error':'timeout'}
        self.bridge.fail_dispatch['OPEN_CART']={'ok':False,'sent':False,'error':'target_changed'}
        self.choose(invite,'add_selected')
        self.wait('open_cart','ERROR')
        self.bridge.fail_dispatch.clear()
        self.bridge.page='cart'
        self.runtime.control(self.id,{'action':'resume'})
        self.wait('result','COMPLETED')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_explicit_add_preserves_selected_frame_and_receipt_then_prices_exact_cart_row(self):
        invite = self.selected_panel()
        self.choose(invite, 'add_selected')
        done = self.wait('result', 'COMPLETED')
        guide = done['context']['guided']
        evidence = guide['add_evidence']
        self.assertEqual((evidence['spec'], evidence['quantity'], evidence['dispatch']), ('512 GB',1,'sent'))
        self.assertEqual((evidence['receipt'], evidence['cart_quantity']), ('已加入购物车',1))
        self.assertTrue(all((self.store.data_dir/'tasks'/self.id/('screen-'+ref+'.png')).is_file() for ref in
            (evidence['selection_frame_ref'], evidence['receipt_frame_ref'], guide['cart_frame_ref'])))
        self.assertEqual(guide['cart']['basket_total_minor'],28000)
        with self.assertRaises(ValueError):
            self.choose(invite, 'add_selected')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertEqual(self.bridge.operations.count('OPEN_CART'),1)




    def test_existing_matching_cart_row_can_be_priced_without_proving_a_new_add(self):
        invite = self.selected_panel(after='cart')
        self.choose(invite, 'add_selected')
        guide = self.wait('result', 'COMPLETED')['context']['guided']
        self.assertEqual(guide['add_evidence']['cart_quantity'],1)
        self.assertIsNone(guide['add_evidence']['receipt'])
        self.assertEqual(guide['cart']['basket_total_minor'],28000)
        self.assertNotIn('OPEN_CART', self.bridge.operations)

    def test_an_uncertain_add_stops_without_manual_shopping_and_resume_never_readds(self):
        invite = self.selected_panel(after='detail')
        self.bridge.fail_dispatch['ADD_SELECTED_SKU'] = {'ok':False,'sent':True,'error':'android_receipt_unavailable'}
        self.choose(invite, 'add_selected')
        failed = self.wait('open_cart', 'ERROR')
        self.assertIsNone(failed['manual_request'])
        self.bridge.page = 'cart'
        self.runtime.control(self.id, {'action':'resume'})
        guide = self.wait('result','COMPLETED')['context']['guided']
        self.assertEqual(guide['add_evidence']['dispatch'], 'uncertain')
        self.assertIsNone(guide['add_evidence']['receipt'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_native_toast_survives_navigation_error_and_resume_only_opens_cart(self):
        invite = self.selected_panel(after='detail')
        self.bridge.receipt_text = '加购成功'
        self.bridge.fail_dispatch['OPEN_CART'] = {'ok':False,'sent':False,'error':'prohibited_commerce_action'}
        self.choose(invite, 'add_selected')
        failed = self.wait('open_cart','ERROR')
        self.assertIsNone(failed['manual_request'])
        self.assertEqual(failed['context']['guided']['add_evidence']['receipt_source'],'platform_event')
        self.bridge.fail_dispatch.clear()
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('result','COMPLETED')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)
        self.assertEqual(self.bridge.operations.count('OPEN_CART'),2)

    def test_missing_selection_image_retries_automatically_without_asking_user_to_add(self):
        invite = self.selected_panel()
        self.bridge.fail_picture = True
        self.choose(invite, 'add_selected')
        failed = self.wait('add_selected','ERROR')
        self.assertIsNone(failed['manual_request'])
        self.assertEqual(self.bridge.pictures.count('chosen'), 3)
        self.assertNotIn('ADD_SELECTED_SKU',self.bridge.operations)
        self.bridge.fail_picture = False
        self.runtime.control(self.id, {'action':'resume'})
        self.wait('result','COMPLETED')
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'),1)

    def test_cart_quantity_delta_needs_the_same_selected_sku_and_an_explicit_prior_count(self):
        invite = self.selected_panel(after='detail', extra=[node('before','该规格购物车已有0件',510)])
        self.choose(invite, 'add_selected')
        evidence = self.wait('result','COMPLETED')['context']['guided']['add_evidence']
        self.assertEqual(evidence['receipt_source'],'cart_quantity')
        self.assertEqual(evidence['cart_quantity'],1)
        self.assertTrue(pages.same_spec('规格：黑色 512 GB','512GB 黑色'))
        self.assertFalse(pages.same_spec('12GB / 512GB','512 GB / 12 GB'))

    def test_cart_activity_with_no_price_or_marked_row_is_arrived_but_unquoted(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.views['cart_shell'] = [node('root','购物车',80)]
        self.bridge.metadata['cart_shell'] = {'windowId': 12, 'cartPageEvidence': 'cart_activity',
            'cartActivityClass': 'com.jd.lib.cart.ShoppingCartNewActivity'}
        self.bridge.page = 'cart_shell'
        self.choose(add,'open_cart')
        waiting=self.wait('cart_select');self.choose(waiting,'confirm_cart')
        review = self.wait('cart_select')
        self.assertIn('尚未读全',review['manual_request']['title'])
        self.assertIsNone(review['context']['guided']['cart']['target_total_minor'])
        self.assertEqual(self.bridge.pictures[-1],'cart_shell')
        self.assertNotIn('OPEN_CART',self.bridge.operations)

    def test_changed_shop_window_requires_local_cart_picture_before_handoff(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.views['web'] = []
        self.bridge.metadata['web'] = {'windowId': 14, 'cartDestinationCandidate': True}
        self.bridge.routes['receipt','OPEN_CART'] = 'web'
        self.runtime.text_reader.read.return_value = {'records':[
            {'text':'购物车','bounds':[32,40,160,100]}, {'text':'合计：¥280','bounds':[42,850,240,920]},
            {'text':'去结算','bounds':[350,882,470,925]}]}
        self.bridge.page = 'receipt'
        self.choose(add,'open_cart')
        waiting=self.wait('cart_select');self.choose(waiting,'confirm_cart')
        review = self.wait('cart_select')
        self.assertTrue(review['context']['guided']['cart_frame_ref'])
        self.assertIsNone(review['context']['guided']['cart']['target_total_minor'])
        self.assertEqual(self.bridge.pictures.count('web'),2)  # Two quote captures; no model offer-entry inspection.
        self.assertEqual(self.bridge.operations.count('OPEN_CART'),1)
        checks = [e['data'] for e in self.store.events(self.id) if e['kind']=='GUIDED_CART_CHECK']
        self.assertEqual(checks[-1]['arrival_evidence'],'cart_screenshot')

    def test_manual_read_can_verify_a_sparse_cart_after_the_navigation_marker_expires(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.views['web'] = []
        self.bridge.metadata['web'] = {'windowId': 28, 'cartDestinationCandidate': True}
        self.bridge.routes['receipt', 'OPEN_CART'] = 'web'
        self.bridge.page = 'receipt'
        self.choose(add, 'open_cart')
        wait = self.wait('cart_wait')
        self.bridge.metadata['web'].pop('cartDestinationCandidate')
        for _ in range(2):
            self.choose(wait, 'picture_cart')
            wait = self.wait('cart_wait')
        self.choose(wait, 'picture_cart')
        wait = self.wait('cart_wait')
        self.assertIn('已核对 3 次', wait['manual_request']['instructions'])
        self.assertEqual(self.bridge.pictures.count('web'), 3)
        self.bridge.metadata['web']['windowId'] = 29
        self.runtime.text_reader.read.return_value = {'records': [
            {'text': '购物车', 'bounds': [32,40,160,100]}, {'text': '购物车还是空的', 'bounds': [120,350,350,430]}]}
        self.choose(wait, 'picture_cart')
        waiting=self.wait('cart_select');self.choose(waiting,'confirm_cart')
        review = self.wait('cart_select')
        self.assertTrue(review['context']['guided']['cart_frame_ref'])
        self.assertIsNone(review['context']['guided']['cart']['target_total_minor'])
        self.assertEqual(self.bridge.operations.count('OPEN_CART'), 1)

    def test_unverified_new_window_image_is_retained_as_diagnostic_and_invitation_is_migrated(self):
        self.task('JD', 'https://item.jd.com/123456.html')
        add = self.wait('add')
        self.bridge.views['web'] = []
        self.bridge.metadata['web'] = {'windowId': 28, 'cartDestinationCandidate': True}
        self.bridge.routes['receipt','OPEN_CART'] = 'web'
        self.bridge.page='receipt'
        pictures = set((self.store.data_dir/'tasks'/self.id).glob('screen-*.png'))
        self.choose(add,'open_cart')
        wait = self.wait('cart_wait')
        self.assertEqual(len(set((self.store.data_dir/'tasks'/self.id).glob('screen-*.png'))-pictures),2)
        self.assertTrue(wait['context']['guided']['cart_diagnostics'])
        self.assertFalse(wait['context']['guided'].get('cart_ref'))
        self.runtime.control(self.id, {'action':'pause'})
        manual = dict(wait['manual_request'], buttons=[{'id':'open_cart','label':'我已加购，去购物车核价'},{'id':'finish','label':'保留已有结果'}])
        self.store.update_task(self.id, {'manual_request':manual})
        self.runtime.control(self.id, {'action':'resume'})
        restored = self.wait('cart_wait')
        self.assertEqual(restored['manual_request']['buttons'][0]['id'],'picture_cart')
        self.assertNotEqual(restored['manual_request']['id'], manual['id'])
        self.bridge.page='cart'
        self.choose(restored,'picture_cart')
        self.wait('result','COMPLETED')
        self.assertEqual(self.bridge.operations.count('OPEN_CART'),1)


    def test_offer_close_failure_keeps_the_user_at_a_return_handoff(self):
        self.bridge.routes['panel', 'CLOSE_OFFER_VIEW'] = 'panel'
        self.task('JD', 'https://item.jd.com/123456.html')
        blocked = self.wait('detail_return')
        self.assertNotIn('add_selected', [b['id'] for b in blocked['manual_request']['buttons']])
        self.assertEqual(self.bridge.operations.count('CLOSE_OFFER_VIEW'), 1)
        self.bridge.page = 'detail'
        self.choose(blocked, 'detail_ready')
        self.wait('add')
        self.assertEqual(self.bridge.operations.count('OPEN_DISCOUNT_PANEL'), 1)

    def test_partial_cart_title_and_missing_spec_use_the_saved_selection(self):
        invite = self.selected_panel(after='cart')
        self.bridge.page = 'cart'
        original = self.bridge.state()['targets']
        self.bridge.views['cart'] = [dict(n, text='示例商品 Pro…') if n['ref']=='row' else n
                                     for n in original if n['ref'] != 'spec']
        self.bridge.page = 'chosen'
        self.choose(invite, 'add_selected')
        guide = self.wait('result', 'COMPLETED')['context']['guided']
        self.assertIsNone(guide['cart']['spec'])
        self.assertEqual(guide['add_evidence']['spec'], '512 GB')
        self.assertEqual(guide['cart']['basket_total_minor'], 28000)
        self.assertEqual(guide['add_evidence']['cart_quantity'], 1)
        self.assertIsNone(guide['add_evidence']['receipt'])
        self.assertNotIn('规格待核', guide['message'])
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'), 1)

    def test_unreadable_sku_values_do_not_block_add_and_are_read_in_cart(self):
        invite = self.selected_panel(after='cart')
        self.bridge.metadata['chosen']['selectedSkuAdd'] = {'targetRef': 'add'}
        self.choose(invite, 'add_selected')
        done = self.wait('result', 'COMPLETED')
        guide = done['context']['guided']
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'), 1)
        self.assertTrue(guide['add_evidence']['selection_frame_ref'])
        self.assertEqual(guide['cart']['spec'], '规格：512 GB')
        self.assertEqual(guide['cart']['quantity'], 1)
        self.cart_reviewer.assert_not_called()
        self.assertIsNone(done['manual_request'])

    def test_opaque_sku_sheet_uses_native_image_bound_add_target(self):
        invite = self.selected_panel(after='cart')
        self.bridge.views['chosen'] = [node('web', '', 100)]
        self.bridge.metadata['chosen'].clear()
        self.bridge.picture_metadata['chosen'] = {'selectedSkuAdd': {
            'targetRef': 'visual:selected-add', 'visual': True,
            'text': '加入购物车', 'bounds': [180, 900, 320, 950]}}
        self.choose(invite, 'add_selected')
        guide = self.wait('result', 'COMPLETED')['context']['guided']
        self.assertEqual(self.bridge.operations.count('ADD_SELECTED_SKU'), 1)
        self.assertEqual(guide['cart']['basket_total_minor'], 28000)
        self.assertTrue(guide['add_evidence']['selection_frame_ref'])

    def test_cart_image_review_uses_user_selected_quantity_instead_of_initial_input(self):
        invite = self.selected_panel(after='cart')
        self.bridge.metadata['chosen']['selectedSkuAdd'] = {'targetRef': 'add'}
        self.bridge.page = 'cart'
        self.bridge.views['cart'] = [dict(n, text='商品数量 2件') if n['ref'] == 'qty' else n
                                      for n in self.bridge.state()['targets']]
        self.bridge.page = 'chosen'
        self.choose(invite, 'add_selected')
        facts = self.wait('result', 'COMPLETED')['context']['guided']['cart']
        self.assertEqual(facts['selected_items'][0]['quantity'], 2)
        self.assertEqual(facts['basket_total_minor'], facts['cart_total_minor'])
        self.assertIsNone(facts['target_total_minor'])


    def test_selection_picture_is_saved_when_native_sku_metadata_is_missing(self):
        invite = self.selected_panel()
        self.bridge.metadata['chosen'].clear()
        self.choose(invite, 'add_selected')
        add = self.wait('add_selected','ERROR')
        self.assertIsNone(add['manual_request'])
        proof = add['context']['guided']['selection_observation']
        self.assertTrue(proof['frame_ref'])
        self.assertEqual(proof['spec'], '已选：512 GB')
        self.assertEqual(proof['quantity'], 1)
        self.assertIn('加购按钮', add['error'])
        self.assertNotIn('ADD_SELECTED_SKU', self.bridge.operations)

    def test_cart_coupon_tour_saves_both_screens_closes_and_never_claims(self):
        invite = self.selected_panel(after='cart')
        self.bridge.page = 'cart'
        self.bridge.views['cart'] = self.bridge.state()['targets'] + [node('offer', '优惠明细', 650)]
        self.bridge.views['cart_offer'] = [node('head', '优惠明细', 160), node('close', '关闭', 90),
            node('term', '已抵扣20元', 320), node('red', '红包详情', 420), node('end', '已到底部', 760)]
        self.bridge.views['red'] = [node('head', '红包详情', 160), node('close', '关闭', 90),
            node('term', '红包满100减8，未领取', 320), node('claim', '领取红包', 510), node('end', '已到底部', 760)]
        self.bridge.routes.update({('cart','OPEN_DISCOUNT_PANEL'):'cart_offer',
            ('cart_offer','OPEN_OFFER_SECTION'):'red', ('red','CLOSE_OFFER_VIEW'):'cart_offer',
            ('cart_offer','CLOSE_OFFER_VIEW'):'cart'})
        self.bridge.page = 'chosen'
        self.choose(invite, 'add_selected')
        guide = self.wait('result','COMPLETED')['context']['guided']
        self.assertEqual(self.bridge.page, 'cart')
        self.assertEqual(len([e for e in guide['offer_evidence'] if e['route'].startswith('购物车 /')]), 2)
        self.assertEqual(guide['cart_offer_coverage'], 'partial')
        self.assertIn('其他已存页面完整性未逐页核实',guide['cart_offer_note'])
        self.assertEqual(guide['cart']['basket_total_minor'], 28000)
        self.assertFalse(any(t and '领取' in t for _, _, t in self.bridge.actions))

    def test_failed_item_detail_read_releases_the_pending_state(self):
        invite=self.selected_panel(after='no_rows')
        self.bridge.views['no_rows']=[node('all','全选',900),node('pay','结算(1)',940)]
        self.bridge.metadata['no_rows']={'cartActivityClass':'com.jd.lib.cart.ShoppingCartNewActivity'}
        self.choose(invite,'add_selected');waiting=self.wait('cart_select');self.reading('offers')
        self.page_reader.side_effect=RuntimeError('model unavailable')
        self.choose(waiting,'confirm_cart');waiting=self.wait('cart_select')
        self.assertIn('待结算合计',waiting['manual_request']['instructions'])
        self.assertEqual(waiting['context']['guided']['cart']['item_detail_error'],'RuntimeError')
        self.assertIsNone(waiting.get('result'))


class CartEvidenceTests(unittest.TestCase):
    def test_previous_cart_offer_reading_cannot_update_a_new_cart_quote(self):
        from guided_readings import offer_summary
        readings = {'offers:old': {'ref':'old','state':'read','facts':{'offers':[{'text':'已抵扣20元'}]}},
                    'offers:new': {'ref':'new','state':'read','facts':{'offers':[{'text':'满300减20，未领取'}]}}}
        target = {'cart_offer_scope':'cart:new', 'offer_evidence':[{'ref':'old','scope':'cart:old'}, {'ref':'new','scope':'cart:new'}]}
        summary = offer_summary(readings,target)
        self.assertEqual([o['text'] for o in summary['offers']], ['满300减20，未领取'])
        target['cart_offer_scope'] = 'cart:third'
        self.assertEqual(offer_summary(readings,target)['offers'], [])

    def test_cart_name_fragments_need_meaningful_overlap_and_no_explicit_model_conflict(self):
        self.assertTrue(pages.cart_name_matches('Apple 苹果 MacBook Pro 14英寸 M5 笔记本电脑', 'MacBook Pro 14英寸…'))
        self.assertTrue(pages.cart_name_matches('官方旗舰店 示例商品 Pro 手机 2026 新款', '示例商品 Pro 手机…'))
        self.assertFalse(pages.cart_name_matches('Apple iPhone 17 Pro 512GB', 'Apple iPhone 18 Pro'))
        self.assertFalse(pages.cart_name_matches('苹果手机 iPhone 17', '苹果手机壳'))

    def test_missing_cart_spec_and_subset_spec_do_not_block_but_explicit_conflict_does(self):
        bridge = ShoppingBridge(); bridge.page = 'cart'
        raw = bridge.state()
        for spec in (None, '规格：512GB'):
            nodes = [n for n in raw['targets'] if n['ref'] != 'spec']
            if spec:
                nodes.append(node('spec', spec, 360, 'row'))
            frame = {'width':500,'height':1000,'targets':targets_for_state({**raw,'targets':nodes})}
            facts = pages.cart_facts(frame, TITLE, 1, '黑色 512GB')
            self.assertEqual(pages.missing_cart(facts), [])
            self.assertEqual(facts['target_total_minor'],28000)
        self.assertTrue(pages.spec_conflict('256GB','512GB'))
        self.assertFalse(pages.spec_conflict('512GB','12GB / 512GB'))
        self.assertTrue(pages.spec_conflict('512GB / 12GB','12GB / 512GB'))

    def test_handoff_spec_disambiguates_siblings_but_duplicate_skus_and_wrong_quantity_block(self):
        bridge = ShoppingBridge(); bridge.page = 'cart'
        raw = bridge.state()
        raw['targets'] += [node('row2',TITLE,600),node('qty2','商品数量1件',700,'row2'),node('spec2','规格：256GB',650,'row2')]
        frame = {'width':500,'height':1000,'targets':targets_for_state(raw)}
        facts = pages.cart_facts(frame,TITLE,1,'512GB')
        self.assertEqual(facts['matching_rows'],1)
        self.assertEqual(facts['target_total_minor'],28000)
        next(n for n in raw['targets'] if n['ref']=='spec2')['text']='规格：512GB'
        frame['targets']=targets_for_state(raw)
        facts=pages.cart_facts(frame,TITLE,1,'512GB')
        self.assertEqual(facts['matching_rows'],2)
        self.assertIsNone(facts['target_total_minor'])
        raw['targets'] = [n for n in raw['targets'] if n['ref'] not in {'row2','qty2','spec2'}]
        frame['targets'] = targets_for_state(raw)
        facts = pages.cart_facts(frame,TITLE,2,'512GB')
        self.assertIn('所选数量 2',pages.missing_cart(facts))
        self.assertIsNone(facts['target_total_minor'])

    def test_offer_status_never_subtracts_a_conditional_coupon_from_the_cart(self):
        self.assertEqual(pages.offer_application('满300减20，未领取'),'conditional')
        self.assertEqual(pages.offer_application('满300减20，已抵扣20元'),'applied')
        self.assertEqual(pages.offer_application('已领取20元红包'),'observed')

    def test_local_text_only_binds_an_explicit_viewer_to_a_unique_small_button(self):
        raw = ShoppingBridge().state()
        raw.update(targets=[node('view','',430,bounds={'left':270,'top':424,'right':420,'bottom':475})])
        observation = {'width':500,'height':1000,'targets':targets_for_state(raw)}
        word = {'text':'优惠详情','bounds':[280,433,390,470]}
        self.assertEqual(pages.offer_text_action(observation,[word])['target_id'], 'view')
        self.assertIsNone(pages.offer_text_action(observation,[dict(word,text='查看优惠并领取')]))
        raw['targets'].append(node('claim','领取',435))
        observation['targets'] = targets_for_state(raw)
        self.assertIsNone(pages.offer_text_action(observation,[word]))

    def test_nonclickable_taobao_chevron_needs_a_captured_detail_and_a_separate_discount(self):
        def target(ref, label, bounds, parent='list'):
            left, top, right, bottom = bounds
            return {'id': ref, 'text': label, 'bounds': bounds, 'parent_id': parent, 'enabled': True,
                    'clickable': False, 'center': [(left + right) // 2, (top + bottom) // 2]}
        entry = target('arrow', '큚 查看优惠', [1170, 1751, 1225, 1806])
        frame = {'width': 1280, 'height': 2772, 'targets': [entry, target('strip', '', [202, 1738, 1150, 1820]),
                  target('amount', '券满1000减500', [202, 1751, 505, 1806], 'strip')]}
        self.assertIsNone(pages.offer_action(frame, False))
        self.assertTrue(pages.offer_action(frame, True)['visual_entry'])
        frame['targets'][2]['bounds'] = [202, 1900, 505, 1930]
        self.assertIsNone(pages.offer_action(frame, True))
        entry.update(text='查看优惠并领取')
        self.assertIsNone(pages.offer_action(frame, True))

    def test_other_shop_gap_and_duplicate_sku_do_not_produce_a_deal(self):
        bridge = ShoppingBridge()
        bridge.page = 'cart'
        state = bridge.state()
        state['targets'] = [t for t in state['targets'] if t['ref'] != 'gap'] + [
            node('other', '另一家店纸巾', 520),
            node('other-gap', '还差10元可再减20元', 580, 'other'),
        ]
        frame = {'width': 500, 'height': 1000, 'targets': targets_for_state(state)}
        self.assertIsNone(pages.cart_facts(frame, TITLE, 1)['threshold'])
        state['targets'].append(node('duplicate', TITLE, 620))
        frame['targets'] = targets_for_state(state)
        facts = pages.cart_facts(frame, TITLE, 1)
        self.assertIsNone(facts['target_total_minor'])
        self.assertEqual(facts['cart_total_minor'], 28000)

    def test_threshold_in_another_shop_under_the_same_list_is_ignored(self):
        bridge = ShoppingBridge()
        bridge.page = 'cart'
        state = bridge.state()
        nodes = [item for item in state['targets'] if item['ref'] != 'gap']
        next(item for item in nodes if item['ref'] == 'row')['parentRef'] = 'list'
        nodes += [node('list','',120),node('shop-b','其他店铺',520,'list'),
                  node('foreign-gap','本组还差20元可再减30元',590,'shop-b')]
        frame = {'width':500,'height':1000,'targets':targets_for_state({**state,'targets':nodes})}
        self.assertIsNone(pages.cart_facts(frame,TITLE,1)['threshold'])

def setUpModule():
    # These regressions cover the agent-add handoff, kept for older invitations.
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = True


def tearDownModule():
    import guided_shopping
    guided_shopping.AGENT_ADDS_TO_CART = False
