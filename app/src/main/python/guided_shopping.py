"""Mobile shopping handoffs. Each transition consumes one task-scoped invitation."""
import copy
import hashlib
import json
import re
import time
import uuid
from datetime import date

from adb import PLATFORM_PACKAGES
from dealpilot_algorithm.recovery import MAX_ATTEMPTS, submitted_product_link
from dealpilot_algorithm.workflow import _needs_current_product
import guided_pages as pages
import guided_cart_image as cart_image
import guided_cart_isolation as cart_isolation
from guided_readings import HandoffReadings, review_selected_cart
from guided_offer_scan import OfferScan, surface_name
import native_navigation as nav
import guided_search as search
import guided_user_cart as user_cart
import guided_preferences


LABELS = {
    'confirm_search': '确认，开始站内搜索',
    'confirm_link': '确认，打开商品链接并查优惠',
    'revise_demand': '修改需求，重新识别',
    'detail': '我已进详情，查优惠',
    'read_offers': '我已手动展开，读取',
    'detail_ready': '已回到商品，继续选规格',
    'skip_offers': '跳过优惠，继续加购',
    'add_selected': '选好了，加购并打开购物车',
    'confirm_cart': '已选好，开始核价',
    'stop_observing': '结束购物车观测',
    'open_cart': '我已加购，去购物车核价',
    'read_cart': '已在购物车，核价',
    'verify_cart': '打开购物车核实',
    'reread_cart': '重新读取购物车',
    'picture_offers': '重试查优惠',
    'picture_cart': '我已在购物车，读取当前页',
    'finish': '保留已有结果',
    'compare': '查看另一平台',
    'refresh': '更新购物车',
    'follow': '我去凑单，变更后更新',
    'recover': '已处理，回到任务',
}
APP = 'com.dealpilot.mobile'
SEARCH_INPUTS = {'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'}
# A shop popup over the search page is closed at most this many times per search.
POPUP_CLOSE_LIMIT = 2
STEPS = {
    'demand': 1, 'confirm_demand': 1, 'search': 2, 'pick': 3,
    'detail': 4, 'read_offers': 4, 'offers_wait': 4, 'picture_offers': 4, 'detail_ready': 4, 'detail_return': 4,
    'add': 5, 'add_selected': 5, 'skip_offers': 5, 'open_cart': 6, 'read_cart': 6, 'reread_cart': 6,
    'cart_wait': 6, 'cart_select': 6, 'cart_review': 6, 'cart_reading': 6, 'picture_cart': 6, 'refresh': 6,
    'result': 7, 'finish': 7, 'follow': 7, 'cart_follow': 7,
}


def buttons(choices):
    return [{'id': key, 'label': LABELS[key]} for key in choices]


SPEC_NOISE = re.compile(r'标配|套餐|礼包|赠品|官方|保障|延保|服务|碎屏|分期|以旧换新|晒单|数量')


def chosen_spec(guide):
    """The one spec the user bought on the finished side, from its cart or add evidence."""
    cart = guide.get('cart') or {}
    items = [i for i in cart.get('selected_items') or [] if i.get('title')]
    if len(items) > 1:
        return None
    spec = ((items[0].get('spec') if items else None) or cart.get('expected_spec') or cart.get('spec')
            or (guide.get('add_evidence') or {}).get('spec'))
    return re.sub(r'^(?:已选|规格|型号)[:：]\s*', '', spec).strip() if isinstance(spec, str) else None


def compare_query(guide):
    """Other platform's search: the confirmed search term plus the bought spec.

    0.5.72 typed the Taobao listing title (store name, ad words) into JD's search.
    Package/service options are not product identity and are left out.
    """
    query = re.sub(r'\s+', ' ', str(guide.get('query') or '')).strip()
    seen = re.sub(r'\s+', '', query).lower()
    parts = []
    for part in re.split(r'[、,，;；/|]+', chosen_spec(guide) or ''):
        part = re.sub(r'\s+', ' ', part).strip()
        key = re.sub(r'\s+', '', part).lower()
        if key and not SPEC_NOISE.search(part) and key not in seen and part not in parts:
            parts.append(part)
    while parts and len(query + ' ' + ' '.join(parts)) > 40:
        parts.pop()
    # 0.5.100: the spec "小米手环11 NFC版、银色" already names the model; it replaces
    # the shorter search term "小米手环" instead of following it.
    if seen and any(seen in re.sub(r'\s+', '', p).lower() for p in parts):
        return ' '.join(parts)
    return ' '.join([query, *parts]) if query else None


COMPARE_SPEC_WAIT = 20  # s; 0.5.100's Taobao cart rows took 21 s from capture
SEARCH_NOT_RUN = '尚未完成火山 web_search'
# Stops whose cause the workflow already states with its saved evidence.
KNOWN_STOP = re.compile(r'搜索「.*」中断|弹窗挡住了搜索栏|需求未完成，尚未开始站内搜索|尚未形成可输入的商品搜索词|'
                        r'未返回匹配商品|当前在其他应用|页面反复跳转|屏幕辅助未开启|登录、验证或操作受限')


def cart_open_attempted(guide):
    previous = guide.get('cart_retry_token') or guide.get('cart_ref')
    key = 'OPEN_CART' + (':' + previous if previous else '')
    return any(k == key or k.startswith(key + ':retry:') for k in guide.get('dispatches', []))


def comparison_finished(context):
    """Reports are written only when a platform finishes, including explicit partial results."""
    reports = context.get('platform_reports') or {}
    return all(isinstance(reports.get(side), dict) and reports[side].get('platform')
               for side in ('source', 'target'))


def platform_result_saved(context):
    side = (context.get('runtime') or {}).get('side', 'SOURCE').lower()
    report = (context.get('platform_reports') or {}).get(side)
    return isinstance(report, dict) and bool(report.get('platform'))


def stop_comparison_observation(context):
    guide = context['guided']
    guide.update(cart_observing=False, cart_observation_requested=False, automatic_cart=False)
    guide.pop('observer_invitation', None)
    for report in (context.get('platform_reports') or {}).values():
        report['cart_observing'] = False
        baseline = (report.get('purchase') or {}).get('baseline')
        if isinstance(baseline, dict):
            baseline['observing'] = False
    baseline = (guide.get('purchase') or {}).get('baseline')
    if isinstance(baseline, dict):
        baseline['observing'] = False


def picture_key(observation):
    data = [
        observation.get('package'),
        (observation.get('native_state') or {}).get('windowId'),
        (observation.get('native_state') or {}).get('observerEpoch'),
        observation.get('width'), observation.get('height'),
        [(t.get('text'), t.get('bounds'), t.get('checked')) for t in observation.get('targets', [])],
    ]
    state = observation.get('native_state') or {}
    if state.get('cartActivityClass') or state.get('cartPageEvidence'):
        data.extend([state.get('cartActivityClass'), state.get('cartPageEvidence')])
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def offer_readonly_handoff(guide):
    """Observation permission follows the current offer-reading handoff, not a page template."""
    token=guide.get('command_id')
    if not isinstance(token,str) or not re.fullmatch(r'[a-f0-9]{32}',token):return None
    if guide.get('step') in {'detail','read_offers','picture_offers'}:return token
    if (guide.get('step') in {'open_cart','read_cart','reread_cart','picture_cart','refresh'}
            and guide.get('cart_ref') and guide.get('cart_capture_binding')):return token
    return None



RECENCY = re.compile(r'今年|本年度|这一代|最近发布|刚出|新出|上新|\d{4}\s*(?:年)?款|当前在售|在售')


def needs_web_search(text, temporal, has_link):
    """Web search only resolves what is current; it never names a fixed model."""
    return not has_link and bool(temporal or RECENCY.search(str(text or '')))


# The user selects the spec and taps Add in the shopping app; the agent only
# reads the cart the user selected. The agent-add path stays for old handoffs.
AGENT_ADDS_TO_CART = False

from conversation_intent import ComparisonNotReady, ConversationRuntime

class GuidedShopping(ConversationRuntime, HandoffReadings):
    def _guide_current(self, task_id, generation):
        from runtime import _Interrupted
        try:
            self._check(task_id, generation)
            return True
        except _Interrupted:
            return False

    def _guide_restore(self, task):
        guide = task['context']['guided']
        if guide.get('selected_add_handoff'):
            guide['cart_selection_owner'] = 'user'
        # A quick pause/resume must not revive an old model request.
        guide['reading_epoch'] = uuid.uuid4().hex
        if guide.get('cart_ref'):
            from dealpilot_algorithm.purchase import purchase_report
            guide['quote_pending']=True
            guide['purchase']=purchase_report(guide)
        guide['resume_attempt_id'] = uuid.uuid4().hex
        # A new popup after an explicit resume gets its own bounded closes.
        guide.pop('popup_closes', None)
        guide.pop('search_home_attempts', None)
        self.store.update_task(task['id'], {'context':task['context']})
        if guide.get('cart_isolation'):
            guide.setdefault('cart_isolation_history',[]).append(guide.pop('cart_isolation'))
        last = guide.get('last_search_action') or {}
        if (guide.get('step') == 'search' and last.get('intent') in SEARCH_INPUTS
                and last.get('sent') is False):
            intent = last['intent']
            guide['dispatches'] = [k for k in guide['dispatches'] if k != intent]
            guide.setdefault('search_attempts', {}).pop(intent, None)
            guide['search_retry_id'] = uuid.uuid4().hex
            self.store.update_task(task['id'], {'context':task['context']})
        # 0.5.34 used the same invitation for incomplete searches and real results.
        # On explicit resume, retire only the former; keep all previously sent actions.
        invitation = task.get('manual_request') or {}
        if ((AGENT_ADDS_TO_CART or guide.get('selected_add_handoff'))
                and guide['step'] == 'add' and invitation and not guide.get('selection_attempts')
                and not (guide.get('add_evidence') or {}).get('dispatch')):
            ids = [item['id'] for item in invitation.get('buttons', [])]
            if 'open_cart' in ids and 'add_selected' not in ids:
                hint = '请选择规格和数量后交接。助手保存规格并加购、打开购物车后，由你勾选准备结算的商品，再开始核价。'
                guide['message'] = hint
                manual = {**invitation, 'id': uuid.uuid4().hex, 'title': '选好规格后交给助手',
                          'instructions': hint, 'base_instructions': hint, 'buttons': buttons(['add_selected', *ids])}
                self.store.update_task(task['id'], {'context': task['context'], 'manual_request': manual})
                return
        if (guide['step'] == 'pick' and not guide.get('result_ref')
                and not invitation.get('instructions', '').startswith('站内搜索完成。')):
            guide.update(step='search', message='AI 正在核实之前中断的站内搜索')
            self.store.update_task(task['id'], {'context': task['context'], 'manual_request': None, 'phase': 'SEARCH'})
            return
        if (guide['step'] == 'cart_wait' and cart_open_attempted(guide)
                and any(b['id'] == 'open_cart' for b in invitation.get('buttons', []))):
            hint = '已尝试打开购物车。显示购物车后点“我已在购物车，读取当前页”，助手会核对当前画面。'
            manual = {**invitation, 'id': uuid.uuid4().hex, 'title': '请核对购物车画面',
                      'base_instructions': hint, 'instructions': hint, 'buttons': buttons(['picture_cart', 'finish'])}
            guide['message'] = hint
            self.store.update_task(task['id'], {'context': task['context'], 'manual_request': manual})
            return
        if guide.get('selected_add_handoff') and (not task.get('manual_request') or
                guide.get('step') == 'blocked' and guide.get('resume_step') in {'add', 'read_cart', 'open_cart'}):
            dispatched = (guide.get('add_evidence') or {}).get('dispatch')
            if dispatched == 'not_sent':
                guide['selected_retry_id']=uuid.uuid4().hex
            guide['step'] = ('add_selected' if guide.get('selected_transition_pending')
                             else ('reread_cart' if guide.get('cart_ref') or guide.get('cart_frame_ref') else 'open_cart')
                             if dispatched in {'sent', 'reserved', 'uncertain'} else 'add_selected')
            guide['command_id'] = guide['selected_add_handoff']
            guide.pop('resume_step', None)
            guide['message'] = '已保留加购记录，正在恢复购物车核价' if dispatched in {'sent','reserved','uncertain'} else '正在恢复加购和购物车交接'
            guide['pictures'] = {k:v for k,v in guide.get('pictures', {}).items() if v}
            if guide['step'] == 'open_cart':
                guide['cart_retry_token'] = uuid.uuid4().hex
                guide['dispatches'] = [d for d in guide['dispatches'] if d.split(':')[0] not in {'OPEN_CART','CART_HOME','CLOSE_CART_SHEET'}]
                guide.pop('cart_navigation', None)
                guide.pop('cart_home_navigation', None)
            self.store.update_task(task['id'], {'context': task['context'], 'manual_request': None})
            return
        if task.get('manual_request') or not guide.get('platform'):
            return
        step = guide['step']
        if step in {'demand', 'confirm_demand', 'search', 'finish', 'skip_offers'}:
            return
        if step in {'cart_review', 'cart_reading', 'reread_cart'}:
            stage, choices = 'cart_review', ['reread_cart', 'finish']
        elif step in {'detail_return', 'detail_ready'}:
            stage, choices = 'detail_return', ['detail_ready', 'finish']
        elif step in {'read_cart', 'open_cart', 'refresh', 'picture_cart', 'cart_wait', 'cart_follow'}:
            stage, choices = 'cart_wait', ['picture_cart' if cart_open_attempted(guide) else 'open_cart', 'finish']
        elif step in {'read_offers', 'picture_offers', 'offers_wait'}:
            stage, choices = 'offers_wait', ['picture_offers', 'read_offers', 'skip_offers', 'finish']
        elif step == 'add_selected' and (guide.get('add_evidence') or {}).get('dispatch') in {'sent', 'reserved', 'uncertain'}:
            stage, choices = 'cart_wait', ['verify_cart', 'finish']
        elif step in {'add', 'add_selected'}:
            if not AGENT_ADDS_TO_CART and not guide.get('selected_add_handoff'):
                stage, choices = 'cart_select', ['open_cart', 'confirm_cart', 'finish']
                guide['cart_selection_owner'] = 'user'
            else:
                stage, choices = 'add', ['open_cart', 'finish']
                if not (guide.get('add_evidence') or {}).get('dispatch'):
                    choices.insert(0, 'add_selected')
        elif guide.get('result_ref'):
            stage, choices = 'pick', ['detail', 'finish']
        else:
            # A direct link or old selected item may already be open. Do not invent a results page.
            stage, choices = 'detail', ['detail', 'finish']
        guide.update(step=stage, message='之前的操作已停止。请回到购物 App，通过当前按钮交接。')
        if 'verify_cart' in choices:
            guide['message'] = '上次加购结果待核，请打开购物车核实所选规格和数量。'
        guide.pop('analysis_ref', None)
        invite = {
            'id': uuid.uuid4().hex,
            'type': 'guided_shop',
            'platform': guide['platform'],
            'title': '等待你交接',
            'instructions': guide['message'],
            'buttons': buttons(choices),
        }
        self.store.update_task(task['id'], {'context': task['context'], 'manual_request': invite})

    def submit(self, task_id):
        with self._condition:
            task = self.store.get_task(task_id)
            if (
                task
                and task['status'] == 'QUEUED'
                and not task.get('context')
                and task.get('mode', 'LIVE_WORKFLOW') == 'LIVE_WORKFLOW'
            ):
                self.store.update_task(
                    task_id,
                    {
                        'context': {
                            'guided': {'step': 'demand', 'dispatches': [], 'message': '正在理解你的需求'},
                            'runtime': {'stage': 'guided', 'side': 'SOURCE'},
                        },
                        'phase': 'DEMAND',
                    },
                )
            task = self.store.get_task(task_id)
            if task['input'].get('conversation_mode') and not task.get('conversation'):
                from conversation_intent import initial
                self.store.update_task(task_id, {'conversation': initial(task)})
            return super().submit(task_id)

    def _guide_wait(self, task_id, context, generation, step, title, hint, choices, review=None, retry_choice=None):
        from runtime import _Interrupted

        with self._condition:
            self._check(task_id, generation)
            guide = context['guided']
            guide.update(step=step, message=hint)
            started = guide.pop('handoff_started_ms', None)
            guide.pop('command_id', None)
            context['runtime']['stage'] = 'guided'
            manual = {
                'type': 'guided_demand' if review is not None else 'guided_shop',
                'id': uuid.uuid4().hex,
                'title': title,
                'instructions': hint,
                'platform': guide['platform'],
                'buttons': buttons(choices),
            }
            if review is not None:
                manual['review'] = review
            if retry_choice is not None:
                if retry_choice not in choices:
                    raise ValueError('失败重试必须绑定本次交接操作')
                manual['retry_choice'] = retry_choice
            self._owner('HUMAN', task_id, context['runtime'].get('serial'))
            phase = {'confirm_demand': 'DEMAND', 'pick': 'CHOOSE', 'add': 'USER_CART', 'cart_wait': 'CART', 'cart_select': 'CART',
                     'cart_review': 'CART', 'cart_reading': 'CART', 'cart_follow': 'CART'}.get(
                step, 'DETAIL_OFFER'
            )
            if step == 'blocked' and guide.get('resume_step') == 'search':
                phase = 'SEARCH'
            self._save(task_id, context, generation, status='HUMAN_WAIT', phase=phase, manual_request=manual)
            self.store.event(
                task_id,
                'GUIDED_HANDOFF',
                message=title,
                duration_ms=max(0, round(time.time()*1000) - started) if started is not None else None,
                data={'step': step, 'actions': choices},
                status='HUMAN_WAIT',
            )
            self._invalidate(task_id)
        raise _Interrupted()

    def _conversation_continue_comparison(self, task_id):
        """Only called after a new user message explicitly requests the other platform."""
        with self._condition:
            task = self.store.get_task(task_id)
            context = task.get('context') or {}
            guide = context.get('guided') or {}
            if (not platform_result_saved(context) or comparison_finished(context)
                    or (context.get('runtime') or {}).get('side') != 'SOURCE'):
                raise ComparisonNotReady('先完成当前平台核价，才能继续比较另一平台')
            invitation = guide.get('result_actions') or {}
            if 'compare' not in {b['id'] for b in invitation.get('buttons', [])}:
                raise ComparisonNotReady('当前没有可继续的另一平台，请先确认当前任务')
            task = self.store.update_task(task_id, {'status': 'COMPLETED', 'manual_request': None})
            return self._guide_control(task, {'action': 'guided_step', 'choice': 'compare',
                'handoff_id': invitation['id'], 'actor': 'user'})

    def _guide_control(self, task, payload):
        from runtime import TERMINAL

        task_id = task['id']
        guide = copy.deepcopy(task['context']['guided'])
        closed = task['status'] == 'COMPLETED'
        invitation = guide.get('result_actions') if closed else task.get('manual_request')
        choice = payload.get('choice')
        actor = payload.get('actor', 'user')
        if actor == 'cart_observer' and (closed or platform_result_saved(task.get('context') or {})):
            raise ValueError('本平台结果已保存，本次任务已结束。继续比价需要你明确开始。')
        if comparison_finished(task.get('context') or {}) and (closed or actor == 'cart_observer'):
            raise ValueError('两个平台的结果已保存，本次任务已结束。重新比价请回首页发起新任务。')
        observed_cart = actor == 'cart_observer' and choice == 'read_cart' and (
            guide.get('cart_observing') and guide.get('user_cart_ack') and guide['step'] == 'result'
            or guide.get('cart_selection_owner') != 'user' and guide['step'] in {'add', 'cart_wait', 'cart_follow'})
        allowed = {item['id'] for item in (invitation or {}).get('buttons', [])}
        if observed_cart:
            allowed.add('read_cart')
        # Older clients can still finish an already-manual handoff. New invitations expose only Next.
        if guide['step'] == 'add' and 'add_selected' in allowed:
            allowed.update({'open_cart', 'read_cart', 'picture_offers'})
        if 'open_cart' in allowed or (observed_cart and 'picture_cart' in allowed):
            allowed.add('read_cart')  # Prior app invitations and the read-only cart observer.
        if (
            task.get('archived_at')
            or task_id in self._archiving
            or self._stopping.is_set()
            or (not closed and task['status'] != 'HUMAN_WAIT')
            or not invitation
            or payload.get('handoff_id') != invitation.get('id')
            or choice not in allowed
            or (actor != 'user' and not observed_cart)
        ):
            raise ValueError('交接已失效，请使用当前悬浮窗的按钮')
        if self._active_task_id not in {None, task_id}:
            active = self.store.get_task(self._active_task_id)
            if not active or active['status'] not in TERMINAL:
                raise ValueError('另一个任务正在使用手机')
        context = copy.deepcopy(task['context'])
        if choice == 'stop_observing':
            guide['cart_observing'] = False
            guide['result_actions']['buttons'] = [b for b in guide['result_actions']['buttons'] if b['id'] != choice]
            (guide.get('purchase') or {}).get('baseline', {})['observing'] = False
            report = context.get('platform_reports', {}).get(context['runtime']['side'].lower(), {})
            report['cart_observing'] = False
            (report.get('purchase') or {}).get('baseline', {})['observing'] = False
            context['guided'] = guide
            result = copy.deepcopy(task.get('result') or {})
            result['platform_reports'] = copy.deepcopy(context.get('platform_reports', {}))
            return self.store.update_task(task_id, {'context': context, 'result': result})
        side = context['runtime']['side']
        guide['automatic_cart'] = observed_cart and guide.get('cart_selection_owner') != 'user'
        guide['cart_observation_requested'] = observed_cart and guide.get('cart_selection_owner') == 'user'
        guide['from_add'] = guide.get('step') == 'add'
        if guide['automatic_cart']:
            guide['observer_invitation'] = {'step': guide['step'], 'manual': invitation}
        else:
            guide.pop('observer_invitation', None)
        if choice not in {'picture_offers', 'picture_cart', 'finish'}:
            guide.pop('analysis_ref', None)
            if choice in {'refresh', 'read_cart', 'detail'}:
                guide.pop('image_note', None)
        if choice == 'add_selected':
            if actor != 'user' or guide['step'] != 'add' or (guide.get('add_evidence') or {}).get('dispatch'):
                raise ValueError('请使用当前规格交接')
            guide.update(step=choice, selected_add_handoff=invitation['id'], cart_selection_owner='user')
        elif choice == 'confirm_cart':
            guide.update(step='picture_cart', user_cart_ack=invitation['id'], automatic_cart=False, from_add=False,
                         cart_observing=True)
        elif choice == 'open_cart' and guide['step'] == 'cart_select' and guide.get('cart_selection_owner') == 'user':
            # The user added the item; the assistant opens the cart and reads the ticked rows.
            guide.update(step='open_cart', user_cart_ack=invitation['id'], automatic_cart=False, from_add=True,
                         cart_observing=True, assistant_opened_cart=True)
        elif (actor == 'user' and choice in {'refresh','reread_cart','read_cart'}
              and guide.get('cart_selection_owner') == 'user' and guide.get('user_cart_ack')):
            guide.update(step='picture_cart', automatic_cart=False, from_add=False)
        elif choice in {'confirm_search', 'confirm_link'}:
            if invitation.get('type') != 'guided_demand':
                raise ValueError('请核对当前购买需求')
            guide.update(confirmed_review=invitation['review'], step='search')
        elif choice == 'verify_cart':
            guide.update(step='open_cart', from_add=False)
        elif choice == 'revise_demand':
            note = payload.get('note')
            if invitation.get('type') != 'guided_demand' or not isinstance(note, str) or not 0 < len(note.strip()) <= 2000:
                raise ValueError('请在任务页填写本次需求修改，最多 2000 字')
            guide.setdefault('corrections', []).append(note.strip())
            guide['correction_id'] = invitation['id']
            guide.pop('confirmed_review', None)
            guide['step'] = 'demand'
        elif choice == 'compare':
            if side != 'SOURCE':
                raise ValueError('已完成另一平台')
            previous = context.get('platform_reports', {}).get('source', {})
            previous['cart_observing'] = False
            (previous.get('purchase') or {}).get('baseline', {})['observing'] = False
            side = 'TARGET'
            spec_known = bool(chosen_spec(guide))
            guide = {
                'step': 'search',
                'query': compare_query(guide) or guide.get('title'),
                # The finished side's cart rows may still be read in the background.
                'compare_spec_pending': not spec_known,
                'platform': context['target_platform'],
                'dispatches': [],
                # Not a pause: the finished side's background readings keep running
                # (0.5.72 cancelled its cart rows here and read them again).
                'reading_epoch': guide.get('reading_epoch'),
            }
        elif choice == 'recover':
            guide['step'] = guide.pop('resume_step', 'pick')
            if guide.get('selected_add_handoff') and guide['step'] in {'add','read_cart','open_cart'}:
                guide['step'] = ('add_selected' if guide.get('selected_transition_pending') or
                    (guide.get('add_evidence') or {}).get('dispatch') in {None,'not_sent'} else 'open_cart')
        else:
            guide['step'] = ('picture_cart' if actor == 'user' and guide['step'] == 'cart_wait'
                             and choice in {'open_cart', 'read_cart'} and cart_open_attempted(guide) else choice)
        guide.pop('result_actions', None)
        guide['command_id'] = (guide['selected_add_handoff'] if choice == 'recover' and
            guide.get('selected_add_handoff') and guide['step'] in {'add_selected','open_cart'} else payload['handoff_id'])
        guide['handoff_started_ms'] = round(time.time()*1000)
        guide['message'] = ('已接手，正在保存所选规格、加购并打开购物车' if choice=='add_selected' else
                            '准备另一平台的站内搜索' if choice=='compare' else '已收到，正在读取')
        if choice in {'refresh','read_cart','reread_cart','picture_cart','verify_cart','confirm_cart'} or (
                choice == 'open_cart' and guide.get('user_cart_ack') == invitation['id']):
            from dealpilot_algorithm.purchase import purchase_report
            guide['quote_pending']=True
            guide['purchase']=purchase_report(guide)
            report = context.get('platform_reports', {}).get(side.lower())
            if report:
                report['quote_pending'] = True
                report['purchase'] = purchase_report(report)
        context.update(guided=guide, runtime={**context['runtime'], 'stage': 'guided', 'side': side})
        self._renew(task_id)
        updated = self.store.update_task(
            task_id,
            {
                'context': context,
                'status': 'QUEUED',
                'side': side,
                'platform': guide['platform'],
                'manual_request': None,
                'error': None,
                'result': None,
            },
        )
        if task_id != self._active_task_id and task_id not in self._queue:
            self._queue.append(task_id)
        self.store.event(
            task_id,
            'GUIDED_CHOICE',
            message=LABELS[choice],
            data={'choice': choice, 'handoff_id': payload['handoff_id'], 'actor': actor},
        )
        self._condition.notify_all()
        return updated

    def _guide_read(self, task_id, context, generation, picture=False, expected=None, readonly_offer=False, _retried=False):
        self._check(task_id, generation)
        guide = context['guided']
        surface = guide['step']
        extra={}
        if picture and readonly_offer:
            handoff=offer_readonly_handoff(guide)
            if not handoff:
                self.store.event(task_id,'GUIDED_CAPTURE_FAILED',message='本次优惠读取交接已失效',
                    data={'step':guide['step'],'error':'readonly_offer_handoff_unavailable'})
                return None
            surface='offer_readonly'
            extra['readonly_offer_handoff']=handoff
        if (picture and surface in {'open_cart','read_cart','reread_cart','refresh'}
                and user_cart.same_capture(guide.get('cart_capture_binding'), expected)):
            # Permission to inspect fresh pixels of the same confirmed surface;
            # _cart_probe must still classify those pixels before using them.
            surface = 'picture_cart'
        read_started = time.monotonic()
        observation = self.device.observe(
            task_id,
            context['runtime']['serial'],
            surface=surface,
            guided=guide['platform'],
            picture=picture,
            expected=expected,
            **extra,
        )
        if surface == 'search':
            self.store.event(task_id, 'GUIDED_SEARCH_READ', message='读取搜索页面',
                duration_ms=round((time.monotonic() - read_started) * 1000, 3),
                data={'after_action': (guide.get('last_search_action') or {}).get('intent', 'initial'),
                      'observation_id': observation.get('observation_id'), 'package': observation.get('package'),
                      'target_count': len(observation.get('targets') or []), 'error': observation.get('error'),
                      'capture_diagnostics': observation.get('capture_diagnostics')})
        self._check(task_id, generation)
        if not observation.get('ok') or not (observation.get('native_state') or {}).get('screenReady'):
            if picture:
                self.store.event(task_id, 'GUIDED_CAPTURE_FAILED', message='保存证据失败',
                    data={'step': guide['step'], 'error': observation.get('error'), 'detail': observation.get('detail'),
                          'capture_diagnostics': observation.get('capture_diagnostics')})
                return None
            self._guide_block(task_id, context, generation, '当前无法读取，请亮屏解锁并回到本次购物 App。')
        if pages.page(observation) == 'PROTECTED' or observation['native_state'].get('protectedShop'):
            # 0.5.100 / 0.5.101 JD: a 7-node frame right after opening or submitting search read
            # as protected, and the retry found the normal page. Read once more before stopping.
            if not _retried:
                self._pause(task_id, 1.0)
                return self._guide_read(task_id, context, generation, picture, expected, readonly_offer, _retried=True)
            matched = sorted({hit[0] for t in observation.get('targets', []) if (hit := pages.SENSITIVE.search(pages.label(t)))})
            self.store.event(task_id, 'GUIDED_PROTECTED', message='页面仍显示登录或验证，已停止',
                             data={'matched': matched[:5], 'page': pages.page(observation),
                                   'native_flag': bool(observation['native_state'].get('protectedShop')),
                                   'target_count': len(observation.get('targets') or [])})
            self._guide_block(task_id, context, generation, '登录、验证或操作受限：已停止读取和点击，请自行处理后恢复。')
        evidence = guide.get('add_evidence') or {}
        event = observation['native_state'].get('selectedAddReceipt') or {}
        if (evidence.get('dispatch') in {'sent', 'uncertain'} and not evidence.get('receipt')
                and observation['package'] in PLATFORM_PACKAGES[guide['platform']]
                and event.get('handoff') == evidence.get('handoff_id') and pages.RECEIPT.fullmatch(event.get('text') or '')):
            evidence.update(receipt=event['text'], receipt_source='platform_event')
        return observation

    def _guide_block(self, task_id, context, generation, message):
        guide = context['guided']
        step = guide['step']
        if step == 'search':
            # The shopping overlay is unavailable on the lock screen or in another app.
            # The task page can resume this AI-owned step without issuing a selection invitation.
            raise RuntimeError(message + ' 处理后可在 DealPilot 任务中点「从中断处重试」。')
        if step in {'detail', 'read_offers', 'picture_offers'} and guide.get('offer_evidence'):
            guide.update(offer_coverage='partial', offer_coverage_note='已保存 %d 张优惠截图，浏览中断。' % len(guide['offer_evidence']))
        guide['resume_step'] = (
            'add' if step == 'add_selected' and (guide.get('add_evidence') or {}).get('dispatch') in {None,'not_sent'} else
            'read_cart'
            if step in {'add_selected', 'open_cart', 'read_cart', 'reread_cart', 'refresh', 'picture_cart'}
            else 'read_offers'
            if step in {'read_offers', 'picture_offers'}
            else 'detail' if step == 'detail' else 'pick'
        )
        self._guide_wait(task_id, context, generation, 'blocked', '已停止操作', message, ['recover', 'finish'])

    def _guide_action(self, task_id, context, generation, observation, action, key=None, selected_handoff=None):
        if not action:
            return False
        guide = context['guided']
        intent = action.get('native_intent') or action['type']
        if not user_cart.POLICY['agent_changes_selection'] and intent in {'SELECT_CART_ROW','DESELECT_CART_ROW','SELECT_ALL_CART'}:
            raise RuntimeError('购物车勾选由用户决定，助手仅负责读取与核算。')
        key = key or intent
        logical_key = key
        if (guide.get('step_retry_id') and guide.get('step_retry_stage') == guide['step']
                and guide['step'] != 'search'):
            key += ':step-retry:' + guide['step_retry_id']
        if key in guide['dispatches']:
            return False
        search_input = guide['step'] == 'search' and intent in SEARCH_INPUTS
        attempt = 1
        if search_input:
            counts = guide.setdefault('search_attempts', {})
            attempt = counts.get(intent, 0) + 1
            if attempt > MAX_ATTEMPTS:
                return False
            counts[intent] = attempt
        self._check(task_id, generation)
        guide['dispatches'].append(key)
        self._save(task_id, context, generation)
        request = {
            **action,
            'guided': True,
            'platform': guide['platform'],
            'request_id': task_id + ':' + context['runtime']['side'] + ':' + key + (':%d' % attempt if attempt > 1 else '')
                + (':' + guide['search_retry_id'] if search_input and guide.get('search_retry_id') else ''),
        }
        if guide.get('step_retry_id') and guide.get('step_retry_stage') == guide['step']:
            request['request_id'] += ':step-retry:' + guide['step_retry_id']
        serial = context['runtime']['serial']
        if selected_handoff:
            result = self.device.add_selected_sku(task_id, serial, request, observation, selected_handoff)
            evidence = guide['add_evidence']
            evidence['dispatch'] = ('sent' if result.get('ok') else 'not_sent' if result.get('sent') is False else 'uncertain')
            evidence['action_receipt'] = {k: result.get(k) for k in ('status', 'sent', 'ok', 'error', 'detail', 'error_type')}
            if guide.get('selected_transition_pending') and guide.get('selected_transitions'):
                guide['selected_transitions'][-1].update(dispatch=evidence['dispatch'], action_receipt=evidence['action_receipt'])
            self._save(task_id, context, generation)
        else:
            result = self.device.execute(task_id, serial, request, observation)
        if intent in {'OPEN_DISCOUNT_PANEL','OPEN_OFFER_SECTION','CLOSE_OFFER_VIEW','BROWSE_OFFER_READONLY'}:
            guide['last_offer_action'] = {'key':logical_key,'intent':intent,'source':observation['observation_id'],
                'sent':result.get('sent'),'accepted':result.get('ok') is True,'error':result.get('error')}
            self._save(task_id,context,generation)
        if intent == 'CART_HOME':
            guide['cart_home_navigation'] = {'key': key, 'sent': result.get('sent'), 'error': result.get('error')}
        if intent == 'OPEN_CART':
            guide['cart_navigation'] = {'key': key, 'sent': result.get('sent'), 'accepted': result.get('ok'), 'error': result.get('error'), 'detail': result.get('detail')}
            self._save(task_id, context, generation)
        if intent == 'SELECT_CART_ROW':
            guide['cart_selection_receipt'] = {'sent':result.get('sent'),'accepted':result.get('ok'),'error':result.get('error')}
            guide['cart_selection_sent'] = result.get('sent') is not False or result.get('ok') is True
            self._save(task_id, context, generation)
        self.store.event(
            task_id,
            'GUIDED_ACTION',
            message=('输入搜索词：' + action.get('text', '')) if intent == 'TYPE_SEARCH' else action.get('target_text') or intent,
            duration_ms=result.get('duration_ms') if guide['step'] == 'search' else None,
            data={
                'intent': intent,
                'source': observation['observation_id'],
                'sent': result.get('sent'),
                'accepted': bool(result.get('ok')),
                'error': result.get('error'),
                'detail': result.get('detail'),
                'capture_diagnostics': result.get('capture_diagnostics'),
                'timings': result.get('timings') if guide['step'] == 'search' else None,
                'request_id': request['request_id'],
                'target_text': action.get('target_text'),
                'input_text': action.get('text') if intent == 'TYPE_SEARCH' else None,
                'target_id':action.get('target_id'), 'offer_bounds':action.get('offer_bounds'),
                'gesture':{k:action[k] for k in ('x1','y1','x2','y2') if k in action},
                'readonly_offer':action.get('readonly_offer'),
            },
        )
        self._check(task_id, generation)
        if guide['step'] == 'search':
            guide['last_search_action'] = {'intent': intent, 'sent': result.get('sent'),
                                           'accepted': result.get('ok'), 'error': result.get('error')}
            if (search_input and result.get('sent') is False and attempt < MAX_ATTEMPTS
                    and result.get('error') in {'page_state_changed', 'guided_page_changed', 'target_changed',
                                                'input_target_changed', 'input_point_obscured'}):
                guide['dispatches'].remove(intent)
            self._save(task_id, context, generation)
        return result.get('ok') is True

    def _pick(self, task_id, context, generation, message='请在购物 App 的结果页选商品。'):
        guide = context['guided']
        if not guide.get('result_ref'):
            guide.update(step='search', message='AI 正在核实本次站内搜索')
            self._save(task_id, context, generation, phase='SEARCH')
            return
        self._guide_wait(
            task_id,
            context,
            generation,
            'pick',
            '请直接在购物 App 里选商品',
            message + ' 打开想查的商品后点「我已进详情，查优惠」。选品期间不截图。',
            ['detail', 'finish'],
        )

    def _guide_demand(self, task_id, context, generation):
        guide = context['guided']
        data = self.store.get_task(task_id)['input']
        link = submitted_product_link(data)
        corrections = guide.get('corrections', [])
        temporal = _needs_current_product(' '.join([data.get('text', ''), *corrections]))
        # Current-model questions use research by default. A direct-start demand
        # handoff also requests research, without another clarification/review.
        research = bool(guide.get('research_requested')) or needs_web_search(
            ' '.join([data.get('text', ''), *corrections]), temporal, bool(link))
        guide.update(step='demand', message='正在按已知条件联网检索，随后整理站内搜索词。' if research
                     else '正在整理站内搜索词。')
        self._save(task_id, context, generation, phase='DEMAND')
        today = date.today().isoformat()
        for attempt in (1, 2):
            try:
                answer = self._demand_call(task_id, generation, research, today, temporal, corrections, guide, data)
                break
            except RuntimeError as error:
                self._check(task_id, generation)
                if attempt == 1 and research and SEARCH_NOT_RUN in str(error):
                    # 0.5.79: the model answered without running the search once; the
                    # task stopped, a diagnosis model ran and the user had to resume.
                    self.store.event(task_id, 'GUIDED_DEMAND_RETRY', message='模型未执行联网搜索，自动重试一次')
                    continue
                if getattr(error, 'error_kind', None) == 'research_configuration':
                    raise RuntimeError('请在模型设置中检查豆包配置及火山联网开通状态，再从需求理解处恢复。') from error
                raise RuntimeError(('联网核实' if research else '整理') + '需求未完成，尚未开始站内搜索。' + str(error)) from error
        demand = answer['data']
        if demand.get('missing_product') and not link and not data.get('images'):
            return self._ask_product(task_id, context, generation)
        query = ' '.join((demand.get('search_query') or '').split())
        selected = data.get('source_platform')
        platform = selected if selected in PLATFORM_PACKAGES else (
            link[1] if link else demand.get('source_platform'))
        if corrections and demand.get('source_platform') in PLATFORM_PACKAGES:
            platform = demand['source_platform']
        if platform not in PLATFORM_PACKAGES:
            platform = 'JD' if '京东' in data.get('text', '') else 'TAOBAO_FAMILY'
        url = link[0] if link and link[1] == platform else None
        return self._demand_ready(task_id, context, generation, guide, data, demand, query, platform, url,
                                  research, temporal, answer, today)

    def _demand_call(self, task_id, generation, research, today, temporal, corrections, guide, data):
        return self._call('demand', task_id, generation, {
                'subtask': 'prepare_platform_search', 'web_search': research,
                # Text or product photos only need one search term back: short prompt,
                # one strict call, ~1-2 s without search.
                'fast_search_term': True,
                # Earlier purchases are reference data; this request decides the goal.
                'purchase_history': guided_preferences.recent(self.store.data_dir),
                'purchase_history_note': '用户此前在本应用勾选核价的商品，仅在本次需求含糊时参考品牌、规格习惯；不能替代或改写本次需求。',
                'current_date': today, 'temporal_requirement': temporal,
                'human_clarifications': [{'type': 'clarify', 'note': c} for c in corrections],
                'supplement': {'id': guide.get('correction_id')} if corrections else {},
            }, data.get('images') or [])

    def _demand_ready(self, task_id, context, generation, guide, data, demand, query, platform, url,
                      research, temporal, answer, today):
        if re.search(r'https?://', query, re.I) or len(query) > 120:
            query = ''
        if not query and not url:
            raise RuntimeError('尚未形成可输入的商品搜索词，未打开购物 App。')
        sources = self.engine.research_sources(task_id) if research else []
        refs = set(answer.get('evidence_refs') or [])
        cited = [s for s in sources if s.get('url') in refs]
        unverified = research and not url and not cited
        if unverified:
            # The user confirms the term before anything is typed; an uncited current-model
            # answer is shown with a check note instead of ending the task.
            note = ('联网未取得可核验来源，请核对搜索词里的型号是否为当前在售款' if temporal else
                    '联网未取得可核验来源，先按你提供的商品条件搜索')
            demand['unknowns'] = list(dict.fromkeys([*(demand.get('unknowns') or []), note]))
        context.update(demand=demand, source_platform=platform,
                       target_platform='JD' if platform == 'TAOBAO_FAMILY' else 'TAOBAO_FAMILY',
                       source_search_query=query, current_product_resolution={
                           'web_search': research, 'checked_as_of': today, 'sources': cited,
                           'temporal_requirement': temporal})
        guide.update(step='confirm_demand', platform=platform, query=query, url=url,
                     message=('型号未能联网核实' if unverified else '已核实当前型号' if research else '需求已整理')
                             + '，请核对后开始')
        if guide.get('demand_start_authorized'):
            # Explicit start, or the answer to our one clarification, already
            # authorizes searching this goal. Product/spec/cart handoffs remain.
            guide.update(step='search',confirmed_review=self._demand_review(context),
                         message='已按现有条件整理搜索词，正在进入平台搜索。')
        self._save(task_id, context, generation, phase='DEMAND', platform=platform)
        self.store.event(task_id, 'GUIDED_DEMAND_READY', role='demand', message=guide['message'],
                         data={'query': query, 'platform': platform, 'sources': cited,
                               'start_authorized':bool(guide.get('demand_start_authorized'))})

    def _ask_product(self, task_id, context, generation):
        """Nothing to buy could be read from the first message: one question, no search."""
        from runtime import _Interrupted
        from conversation_intent import MISSING_PRODUCT
        with self._condition:
            self._check(task_id, generation)
            conversation = copy.deepcopy(self.store.get_task(task_id).get('conversation') or {})
            if conversation:
                conversation.setdefault('messages', []).append({'id': uuid.uuid4().hex + '-assistant', 'role': 'assistant',
                                                                'content': MISSING_PRODUCT, 'task_id': task_id})
                if conversation.get('turns'):
                    conversation['turns'][-1].update(intent='clarify', state='clarification',
                                                     assistant={'text': MISSING_PRODUCT})
                conversation['demand_preparation'] = {'asked_rounds': 1, 'known_request': '', 'known_input': {}}
                conversation['decision'] = {'intent': 'clarify', 'reply': MISSING_PRODUCT, 'task_id': task_id}
                self.store.update_task(task_id, {'conversation': conversation})
            context['guided'].update(step='demand', message=MISSING_PRODUCT)
            self._save(task_id, context, generation, status='HUMAN_WAIT', phase='DEMAND',
                       manual_request={'type': 'conversation_clarification', 'title': MISSING_PRODUCT,
                                       'instructions': MISSING_PRODUCT, 'buttons': []})
            self.store.event(task_id, 'GUIDED_DEMAND_CLARIFY', message=MISSING_PRODUCT, status='HUMAN_WAIT')
            self._invalidate(task_id)
        raise _Interrupted()

    def _diagnose_async(self, task_id, failure):
        """A rule-explained stop needs no diagnosis model; others get at most one per task.

        0.5.79 ran it after each of 6 stops (4-8 s each) to draft developer notes.
        """
        task = self.store.get_task(task_id) or {}
        context = copy.deepcopy(task.get('context') or {})
        if context.get('guided'):
            if failure is None or KNOWN_STOP.search(str(failure)) or context.get('diagnosed'):
                return None
            with self._condition:
                latest = self.store.get_task(task_id) or {}
                saved = copy.deepcopy(latest.get('context') or {})
                if saved.get('diagnosed'):
                    return None
                saved['diagnosed'] = True
                self.store.update_task(task_id, {'context': saved})
        return super()._diagnose_async(task_id, failure)

    @staticmethod
    def _demand_review(context):
        guide, demand = context['guided'], context['demand']
        return {'product': demand.get('product_goal') or guide['query'], 'platform': guide['platform'],
                'requirements': demand.get('requirements') or [], 'unknowns': demand.get('unknowns') or [],
                'query': guide['query'], 'url': guide.get('url')}

    def _confirm_demand(self, task_id, context, generation):
        review = self._demand_review(context)
        confirm = 'confirm_link' if review['url'] else 'confirm_search'
        choices = [confirm] if context['guided'].get('dispatches') else [confirm, 'revise_demand']
        self._guide_wait(task_id, context, generation, 'confirm_demand', '请确认本次购买需求',
                         '请在 DealPilot 任务页核对商品、购买要求和即将打开的平台。', choices, review)

    def _compare_refine(self, task_id, guide, wait=0):
        """Search the other platform for the spec the user bought on the finished side.

        0.5.100: the Taobao cart rows ("小米手环11 NFC版、银色") were read 14 s after JD's
        search opened, and the flag was dropped on the first try, so every JD retry
        still typed "小米手环". Keep it until the rows are read; wait before typing.
        """
        deadline = time.monotonic() + wait
        while True:
            saved = (self.store.get_task(task_id) or {}).get('context') or {}
            report = (saved.get('platform_reports') or {}).get('source') or {}
            refined = compare_query({'query': guide['query'], 'cart': report.get('cart'),
                                     'add_evidence': report.get('add_evidence')})
            reading = ((saved.get('guided_readings') or {}).get('source') or {}).get('cart') or {}
            found = bool(refined) and refined != guide['query']
            if found or reading.get('state') != 'pending' or time.monotonic() >= deadline:
                break
            if self._pause(task_id, .5):
                break
        if found or wait or reading.get('state') != 'pending':
            guide.pop('compare_spec_pending', None)
        if found:
            guide['query'] = refined
            self.store.event(task_id, 'GUIDED_COMPARE_QUERY', message='已改用上一平台所选规格搜索',
                             data={'query': refined})
        return found

    def _guide_search(self, task_id, context, generation):
        guide = context['guided']
        if guide.get('compare_spec_pending') and 'TYPE_SEARCH' not in guide['dispatches']:
            self._compare_refine(task_id, guide)
        platform, query = guide['platform'], guide['query']
        shop = PLATFORM_PACKAGES[platform]
        observation = self._guide_read(task_id, context, generation)
        if observation['package'] not in {APP, *PLATFORM_PACKAGES['JD'], *PLATFORM_PACKAGES['TAOBAO_FAMILY']}:
            return self._guide_block(task_id, context, generation, '当前在其他应用，AI 已暂停打开购物平台。')
        if (observation['package'] == APP and guide['dispatches']
                and context['runtime'].get('restart_requires_observation')):
            self._guide_action(task_id, context, generation, observation, {
                'type': 'open_app', 'native_intent': 'RESUME_SHOP', 'target_text': '恢复本次购物 App 的原页面'},
                key='RESUME_SHOP:' + uuid.uuid4().hex)
            observation = self._guide_after(task_id, context, generation, lambda o: o['package'] in shop)

        def changed_to_detail(frame):
            return (frame['package'] in shop and pages.page(frame) == 'PRODUCT_DETAIL'
                    and picture_key(frame) != guide.get('link_origin'))

        if guide.get('url'):
            if 'open_link' not in guide['dispatches']:
                guide['link_origin'] = picture_key(observation)
                self._guide_action(task_id, context, generation, observation, {
                    'type': 'open_link', 'url': guide['url'], 'target_text': '打开用户提供的商品链接'})
            if not changed_to_detail(observation):
                observation = self._guide_after(task_id, context, generation, changed_to_detail)
            if not changed_to_detail(observation) or not guide.get('link_origin'):
                raise RuntimeError('未核实商品直链已打开目标详情，已停在打开链接这一步。')
            guide['step'] = 'detail'
            return self._guide_detail(task_id, context, generation, observation)

        ready_pages = {'HOME', 'SEARCH_INPUT', 'SEARCH_RESULTS'}
        kind = pages.page(observation)
        prior = guide.pop('retry_submitted_search', None)
        if (prior and not guide['dispatches'] and observation['package'] in shop and kind == 'SEARCH_RESULTS'
                and prior.get('query') == query):
            # 0.6.0 JD: after the user cleared a verification page the results of
            # the submitted query were on screen, but the retry reopened the app
            # and searched again (~8 s). Verify the visible results instead.
            visible = pages.result_query(observation, search.assess(observation))
            if nav.key(visible) == nav.key(query):
                guide['search_submission'] = prior
                guide['result_ref'] = observation['observation_id']
                self.store.event(task_id, 'GUIDED_RESULTS_VERIFIED', message='已核实本次站内搜索结果',
                                 data={'platform': platform, 'query': query, 'visible_query': visible,
                                       'input_ref': prior.get('input_ref'), 'result_ref': guide['result_ref'],
                                       'resumed_after_retry': True})
                return self._pick(task_id, context, generation, '站内搜索完成。搜索词为「%s」。' % query)
        opening = not guide['dispatches'] and (observation['package'] not in shop or kind != 'HOME')
        if opening:
            self._guide_action(task_id, context, generation, observation, {
                'type': 'open_app', 'search_home': True, 'target_text': '打开购物 App 站内搜索'})
        if opening or ('open_app' in guide['dispatches'] and (observation['package'] not in shop or kind not in ready_pages)):
            observation = self._guide_after(task_id, context, generation,
                                            lambda o: o['package'] in shop and pages.page(o) in ready_pages)

        # Only acknowledged input followed by a matching results surface can release the phone.
        # A receipt never licenses sending the same gesture again on a slow or resumed page.
        submitted_here = False
        for _ in range(len(SEARCH_INPUTS) * MAX_ATTEMPTS + 1):
            for _wait in range(10):
                # A notification banner leaves on its own within a few seconds.
                if observation['package'] not in shop or not search.system_banner(observation):
                    break
                self._pause(task_id, .5)
                observation = self._guide_read(task_id, context, generation)
            if observation['package'] not in shop:
                break
            if guide.get('search_stopped') and pages.page(observation) in {'SEARCH_RESULTS', 'PRODUCT_DETAIL'}:
                # After a stop the user searched in the shop app themselves (0.5.79 JD:
                # three more stops on the user's own results and detail pages).
                guide.pop('search_stopped')
                guide['result_ref'] = observation['observation_id']
                guide['search_by_user'] = True
                self.store.event(task_id, 'GUIDED_SEARCH_BY_USER', message='你已在购物 App 里完成搜索，接着选商品',
                                 data={'page': pages.page(observation), 'source': observation['observation_id']})
                return self._pick(task_id, context, generation, '你已在购物 App 里完成搜索，请选商品。')
            assessment = search.assess(observation)
            scope = pages.search_scope(observation, assessment)
            kind = pages.page(observation)
            self.store.event(task_id, 'GUIDED_SEARCH_SURFACE', message='读取站内搜索页面与控件',
                             data={**search.diagnostic(observation, assessment, scope), 'page': kind})
            if (kind == 'HOME' and 'OPEN_SEARCH' in guide['dispatches'] and not guide.get('search_reopened')
                    and not {'TYPE_SEARCH', 'SUBMIT_SEARCH'} & set(guide['dispatches'])):
                # The search-bar tap was taken but the shop stayed on its home page
                # (0.5.91 JD: tapped while the feed was still loading). Opening search
                # again is harmless; nothing has been typed.
                guide['search_reopened'] = True
                guide['dispatches'].remove('OPEN_SEARCH')
                guide.setdefault('search_attempts', {}).pop('OPEN_SEARCH', None)
                guide['search_retry_id'] = uuid.uuid4().hex
                self.store.event(task_id, 'GUIDED_SEARCH_REOPEN', message='搜索栏点击后仍在首页，再点一次',
                                 data={'source': observation['observation_id']})
            close = search.blocking_popup(observation)
            if close and 'SUBMIT_SEARCH' not in guide['dispatches']:
                observation = self._close_search_popup(task_id, context, generation, observation, close)
                continue
            home = search.cart_home_entry(observation)
            if home and not SEARCH_INPUTS.intersection(guide['dispatches']):
                attempts = guide.get('search_home_attempts', 0)
                if attempts >= 2:
                    break
                guide['search_home_attempts'] = attempts + 1
                self.store.event(task_id, 'GUIDED_SEARCH_HOME', message='当前停在购物车，先返回平台首页搜索',
                                 data={'source': observation['observation_id'], 'target_id': home['id'],
                                       'bounds': home['bounds'], 'attempt': attempts + 1})
                self._guide_action(task_id, context, generation, observation,
                    pages.tap(home, 'RETURN_SEARCH_HOME', '首页'),
                    key='RETURN_SEARCH_HOME:%s:%d' % (guide.get('resume_attempt_id') or 'initial', attempts + 1))
                observation = self._guide_after(task_id, context, generation,
                    lambda o: o['package'] in shop and pages.page(o) in ready_pages)
                continue
            if ('SUBMIT_SEARCH' in guide['dispatches'] and pages.empty_results(observation)
                    and nav.key(pages.result_query(observation, assessment)) in {'', nav.key(query)}):
                raise RuntimeError('平台搜索「%s」未返回匹配商品。' % query)
            if scope in {'SHOP', 'LOCAL_DELIVERY'}:
                break
            submission = guide.get('search_submission') or {}
            if kind == 'SEARCH_RESULTS':
                visible = pages.result_query(observation, assessment)
                pending = guide.get('search_input') or {}
                receipt = guide.get('last_search_action') or {}
                if (not submission and 'SUBMIT_SEARCH' in guide['dispatches'] and pending.get('query') == query
                        and nav.key(visible) == nav.key(query)
                        and not (receipt.get('intent') == 'SUBMIT_SEARCH' and receipt.get('sent') is False)):
                    submission = pending
                if submission.get('query') == query and (nav.key(visible) == nav.key(query) or (submitted_here and not visible)):
                    guide['result_ref'] = observation['observation_id']
                    self.store.event(task_id, 'GUIDED_RESULTS_VERIFIED', message='已核实本次站内搜索结果',
                                     data={'platform': platform, 'query': query, 'visible_query': visible,
                                           'input_ref': submission['input_ref'], 'result_ref': guide['result_ref']})
                    return self._pick(task_id, context, generation, '站内搜索完成。搜索词为「%s」。' % query)
            if 'SUBMIT_SEARCH' in guide['dispatches'] or kind not in ready_pages:
                break
            if kind == 'SEARCH_INPUT' and (guide.get('global_entry') or scope == 'GLOBAL'):
                assessment['search_scope'] = 'GLOBAL'
            proposal = search.operation(observation, assessment, query, context)
            for _wait in range(3):
                # 0.5.100: a JD home frame read mid-transition can lack the search bar.
                # Re-read for up to 1.5 s before reporting that no entry exists.
                if proposal or kind != 'HOME' or SEARCH_INPUTS.intersection(guide['dispatches']):
                    break
                self._pause(task_id, .5)
                observation = self._guide_read(task_id, context, generation)
                proposal = search.operation(observation, {**search.assess(observation), 'search_scope': assessment.get('search_scope')},
                                            query, context)
            if not proposal and kind == 'SEARCH_RESULTS':
                proposal = pages.tap(pages.search_caption(observation), 'OPEN_SEARCH', '站内搜索栏')
            intent = (proposal or {}).get('native_intent')
            if intent not in SEARCH_INPUTS or intent in guide['dispatches']:
                break
            if intent == 'TYPE_SEARCH' and guide.get('compare_spec_pending'):
                if self._compare_refine(task_id, guide, COMPARE_SPEC_WAIT):
                    query = guide['query']
                observation = self._guide_read(task_id, context, generation)
                continue
            if intent == 'OPEN_SEARCH' and (kind == 'HOME' or scope == 'GLOBAL'):
                guide['global_entry'] = True
            if intent == 'SUBMIT_SEARCH':
                if (assessment.get('search_scope') != 'GLOBAL'
                        or nav.key(assessment.get('search_query')) != nav.key(query)):
                    break
                # Save the input proof before dispatch. A process interruption may lose the
                # receipt; then only a visible exact query can prove the outcome on resume.
                guide['search_input'] = {'query': query, 'input_ref': observation['observation_id']}
            accepted = self._guide_action(task_id, context, generation, observation, proposal)
            if not accepted:
                if intent not in guide['dispatches'] and guide.get('search_attempts', {}).get(intent, 0) < MAX_ATTEMPTS:
                    self._pause(task_id, 0.3)
                    observation = self._guide_read(task_id, context, generation)
                    continue
                break
            if intent == 'SUBMIT_SEARCH':
                submitted_here = True
                guide.pop('search_stopped', None)
                guide['search_submission'] = guide['search_input']
                guide['message'] = 'AI 已提交「%s」，正在核实平台搜索结果' % query
                self._save(task_id, context, generation)
            def advanced(frame):
                if frame['package'] not in shop:
                    return False
                if intent == 'TYPE_SEARCH':
                    return any(t.get('editable') and nav.key(t.get('value')) == nav.key(query)
                               for t in frame['targets'])
                if intent == 'OPEN_SEARCH':
                    return pages.page(frame) == 'SEARCH_INPUT'
                return ((pages.page(frame) == 'SEARCH_RESULTS' or pages.empty_results(frame))
                        and nav.key(pages.result_query(frame, nav.assess(frame) or {})) in {'', nav.key(query)})
            observation = self._guide_after(task_id, context, generation, advanced)
        last = guide.get('last_search_action') or {}
        reason = last.get('error') or ''
        detail = '（%s）' % reason if reason else ''
        checkpoint = ('搜索已提交，但尚未读到对应结果' if 'SUBMIT_SEARCH' in guide['dispatches'] else
                      '搜索词已输入，但尚未提交' if 'TYPE_SEARCH' in guide['dispatches'] else
                      '搜索入口已点击，但尚未完成输入' if 'OPEN_SEARCH' in guide['dispatches'] else
                      '尚未定位到可用的站内搜索入口')
        if last.get('sent') is False and last.get('intent') in SEARCH_INPUTS:
            checkpoint = {'OPEN_SEARCH':'搜索入口已定位，但点击未发出',
                          'TYPE_SEARCH':'已定位输入框，但输入未发出',
                          'SUBMIT_SEARCH':'搜索词已输入，但提交未发出'}[last['intent']]
        self.store.event(task_id, 'GUIDED_SEARCH_STOP', message=checkpoint,
                         data={'page': pages.page(observation), 'dispatches': guide['dispatches'], 'error': reason})
        guide['search_stopped'] = True
        self._save(task_id, context, generation)
        raise RuntimeError('搜索「%s」中断：%s%s。' % (query, checkpoint, detail))

    def _close_search_popup(self, task_id, context, generation, observation, close):
        """Close a shop popup over the search page, then let a swallowed search-bar tap go again.

        Bounded by POPUP_CLOSE_LIMIT per search; after that the user closes it.
        Only the popup's close control is tapped, never its own buttons.
        """
        guide = context['guided']
        closes = guide.get('popup_closes', 0)
        if closes >= POPUP_CLOSE_LIMIT:
            self._guide_block(task_id, context, generation, '购物 App 的弹窗挡住了搜索栏，自动关闭未成功，请手动关闭弹窗。')
        guide['popup_closes'] = closes + 1
        self.store.event(task_id, 'GUIDED_POPUP', message='购物 App 弹窗挡住了搜索栏，先关闭弹窗',
                         data={'observation_id': observation['observation_id'], 'close': close.get('bounds'),
                               'texts': search.popup_texts(observation, close), 'attempt': guide['popup_closes']})
        self._guide_action(task_id, context, generation, observation, pages.tap(close, 'CLOSE_POPUP', '关闭首页弹窗'),
                           key='CLOSE_POPUP:%s:%d' % (guide.get('resume_attempt_id') or 'initial', guide['popup_closes']))
        if (guide.get('last_search_action') or {}).get('sent') is False:
            # Nothing was tapped: waiting for the popup to vanish only cost ~7 s per try (0.5.72).
            self._pause(task_id, .3)
            observation = self._guide_read(task_id, context, generation)
        else:
            observation = self._guide_after(task_id, context, generation, lambda o: not search.blocking_popup(o))
        # A search-bar tap sent while the popup was up went into the popup: the page
        # never left the home page. Only that idempotent tap is released, with a new
        # request identity; typed or submitted input is never replayed.
        if (not search.blocking_popup(observation) and pages.page(observation) != 'SEARCH_INPUT'
                and 'OPEN_SEARCH' in guide['dispatches']
                and not {'TYPE_SEARCH', 'SUBMIT_SEARCH'} & set(guide['dispatches'])):
            guide['dispatches'].remove('OPEN_SEARCH')
            guide.setdefault('search_attempts', {}).pop('OPEN_SEARCH', None)
            guide['search_retry_id'] = uuid.uuid4().hex
        self._save(task_id, context, generation)
        return observation

    def _guide_after(self, task_id, context, generation, ready, waits=None):
        waits = waits or ((0, 0.45, 1.0, 1.8, 2.8) if context['guided']['step'] == 'search' else (.25, .40, .65, 1.0))
        for delay in waits:
            if delay:
                self._pause(task_id, delay)
            observation = self._guide_read(task_id, context, generation)
            if ready(observation):
                break
        return observation

    def _handoff_frame(self, task_id, context, generation, observation, section, scope=None, readonly_offer=False):
        """Take at most one picture of this screen. A reused picture cannot authorize input."""
        guide = context['guided']
        fingerprint = picture_key(observation)
        scope = scope or section
        if readonly_offer:
            # A semantic proposal must bind a newly captured image. Native-frame
            # permission cannot be reconstructed from an old cached PNG.
            scope='readonly-offer:'+str(guide.get('command_id') or '')+':'+scope+':'+uuid.uuid4().hex
        if section == 'cart' and guide['step'] in {'reread_cart', 'refresh', 'picture_cart'}:
            scope += ':' + str(guide.get('command_id') or '')
        if section == 'cart':
            scope += ':' + str(guide.get('resume_attempt_id') or '')
        stamp = scope + ':' + fingerprint
        seen = guide.setdefault('pictures', {})
        if (section in {'detail', 'offers'} and guide['step'] in {'picture_offers', 'read_offers'}
                and guide.get('command_id')):
            # A new manual handoff may show different WebView pixels with the same native labels.
            # Scope the first read too: one command reuses its own frame, while a
            # later explicit retry never reuses a previous frame or failed read.
            stamp += ':' + guide['command_id']
        if stamp in seen:
            ref = seen[stamp]
            path = self.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png') if ref else None
            frame = ({**observation, 'observation_id': ref, 'screenshot_path': str(path),
                      'screenshot_url': '/artifacts/%s/%s' % (task_id, path.name)}
                     if path and path.is_file() else None)
            return observation, frame
        seen[stamp] = None
        self._save(task_id, context, generation)
        started = time.monotonic()
        read_options={'readonly_offer':True} if readonly_offer else {}
        frame = self._guide_read(task_id, context, generation, picture=True, expected=observation['native_state'],**read_options)
        diagnostics = copy.deepcopy((frame or {}).get('capture_diagnostics'))
        accepted = bool(frame and (picture_key(frame) == fingerprint or
            (section in {'offers', 'detail', 'add', 'add_receipt', 'selection'}
             and pages.same_capture_surface(observation, frame))))
        if frame and not accepted:
            reason = (self._user_cart_capture_rejection(task_id, context, generation, observation, frame)
                      if section == 'cart' else 'picture_fingerprint_changed')
            accepted = reason is None
            if accepted:
                frame['verified_cart_photo'] = True
            diagnostics = {**(diagnostics or {}), 'post_capture_guard': {
                'status': 'accepted' if accepted else 'rejected',
                'reason': reason or 'native_user_cart_and_current_image_verified',
                'frame_ref': frame['observation_id']}}
        if accepted:
            seen[stamp] = frame['observation_id']
        else:
            if frame:
                (self.store.data_dir / 'tasks' / task_id / ('screen-' + frame['observation_id'] + '.png')).unlink(missing_ok=True)
            frame = None
        self._save(task_id, context, generation)
        self.store.event(task_id, 'GUIDED_HANDOFF_FRAME', message='已保存交接画面' if frame else '交接画面保存失败',
                         duration_ms=round((time.monotonic() - started) * 1000),
                         data={'step': guide['step'], 'section': section, 'page': pages.page(observation), 'frame_ref': seen[stamp],
                               'capture_diagnostics': diagnostics})
        if frame:
            return frame, frame
        if (readonly_offer and section=='offers'
                and guide.get('step') in {'open_cart','read_cart','reread_cart','picture_cart','refresh'}
                and guide.get('cart_ref') and guide.get('cart_capture_binding')):
            # Quote evidence was already saved. An optional offer capture can
            # race with the user leaving/locking the phone; do not turn that
            # into a new blocking handoff or restart the completed cart read.
            return observation,None
        fresh = self._guide_read(task_id, context, generation)
        if fresh['package'] != observation['package']:
            self._guide_block(task_id, context, generation, '已离开本次购物 App，请回到购物页面。')
        return fresh, None

    def _user_cart_capture_rejection(self, task_id, context, generation, before, frame):
        reason = user_cart.native_capture_rejection(task_id, context['guided'], before, frame)
        if reason:
            return reason
        from PIL import Image
        try:
            with Image.open(frame['screenshot_path']) as picture:
                if picture.size != (frame['width'], frame['height']):
                    return 'cart_image_dimensions_changed'
        except (OSError, KeyError):
            return 'cart_image_unavailable'
        kind = pages.cart_photo_kind(frame, self._frame_words(frame))
        self._check(task_id, generation)
        return None if kind == 'cart_screenshot' else 'current_cart_image_unconfirmed'

    def _frame_words(self, frame):
        return (self.text_reader.read(frame) or {}).get('records', []) if frame else []

    def _guide_detail(self, task_id, context, generation, observation):
        guide = context['guided']
        kind = pages.page(observation)
        frame = None
        if kind=='UNKNOWN' and offer_readonly_handoff(guide):
            from guided_offer_semantic import SemanticOfferBrowse, page_kind
            observation,frame=self._handoff_frame(task_id,context,generation,observation,
                'detail',scope='unknown-detail',readonly_offer=True)
            if frame:
                observation=SemanticOfferBrowse(self,task_id,context,generation).inspect(observation,frame)
                kind=page_kind(observation)
        if kind not in {'PRODUCT_DETAIL', 'OFFER_PANEL'}:
            return self._offer_wait(task_id, context, generation, '当前画面未能核实商品详情或优惠面板。')
        if kind == 'PRODUCT_DETAIL' and not surface_name(observation):
            if frame is None:
                observation, frame = self._handoff_frame(task_id, context, generation, observation, 'detail')
            from guided_offer_semantic import page_kind
            if page_kind(observation) == 'PRODUCT_DETAIL' and not surface_name(observation):
                title = pages.detail_title(observation, guide['query']) or (
                    (observation.get('semantic_offer') or {}).get('product_title')
                    if (observation.get('semantic_offer') or {}).get('valid') else None)
                if guide.get('title') and title and not pages.matches_title(guide['title'], title):
                    return self._offer_wait(task_id, context, generation, '画面上的商品已改变，请回到刚才选的商品。')
                guide['title'] = guide.get('title') or title
                guide['identity_ref'] = observation['observation_id']
                self._queue_reading(task_id, context, generation, 'detail', frame,
                                    {'title': title, 'shop': pages.detail_shop(observation),
                                     'subsidies': pages.standalone_subsidies(observation)})
        scan = OfferScan(self, task_id, context, generation)
        message = scan.run(observation, frame)
        if scan.needs_manual_recovery:
            # Returning to the product does not prove the offer drawer opened.
            # A rejected tap used to fall through straight to the cart handoff.
            return self._offer_wait(task_id, context, generation, message)
        if not scan.restore('PRODUCT_DETAIL'):
            self._guide_wait(task_id, context, generation, 'detail_return', '优惠已保存，请回到商品',
                             message + '。请关闭当前优惠页面，回到本次商品后继续选规格。后台会继续识别已存图片。',
                             ['detail_ready', 'finish'])
        return self._guide_add(task_id, context, generation, message)

    def _offer_wait(self, task_id, context, generation, reason):
        guide = context['guided']
        guide['offer_status'] = 'unreadable' if guide.get('offer_status') == 'unreadable' else 'unopened'
        self._guide_wait(task_id, context, generation, 'offers_wait', '优惠明细待核',
                         reason + ' 请重试查优惠，或手动展开优惠后继续读取。只有你选择跳过，才继续加购。',
                         ['picture_offers', 'read_offers', 'skip_offers', 'finish'], retry_choice='picture_offers')

    def _guide_add(self, task_id, context, generation, message='', allow_add=True):
        guide = context['guided']
        guide['cart_selection_owner'] = 'user'
        allow_add = allow_add and not (guide.get('add_evidence') or {}).get('dispatch')
        if not allow_add:
            raise RuntimeError(message or '自动加购未完成，已保留证据和进度。')
        if AGENT_ADDS_TO_CART:
            hint = '请选择要购买的规格和数量，然后点「选好了，加购并打开购物车」。助手保存规格并加购、打开购物车后，请勾选准备结算的商品，再点「已选好，开始核价」。'
            return self._guide_wait(task_id, context, generation, 'add', '请选择购买规格',
                                    '\n'.join(filter(None, [message, hint])), ['add_selected', 'finish'])
        # Choosing a spec and tapping Add takes the user a few seconds; an agent
        # round trip (capture, locate, verify, tap) took minutes and model calls.
        # The quote is read from the user's own cart selection either way.
        # The cart entry is a visible control on the detail page: the user only picks
        # the spec and adds; the assistant opens the cart and reads what is ticked.
        hint = ('请在购物 App 里选好规格和数量，点「加入购物车」，然后点「我已加购，去购物车核价」，'
                '助手会打开购物车，读取已勾选的商品和合计。不替你加购或改勾选；'
                '如果你已经在购物车里勾选好了，也可以直接点「已选好，开始核价」。')
        self._guide_wait(task_id, context, generation, 'cart_select', '请选规格并加入购物车',
                         '\n'.join(filter(None, [message, hint])), ['open_cart', 'confirm_cart', 'finish'])

    def _add_selected(self, task_id, context, generation, observation):
        from guided_selected_cart import POLICY, can_continue, removed_own_overlay
        guide = context['guided']
        handoff = guide.get('selected_add_handoff')
        if not handoff or handoff != guide.get('command_id'):
            return self._guide_add(task_id, context, generation, '请在当前规格面板交接。')
        if pages.page(observation) == 'CART' or pages.add_facts(observation, [])['receipt'] or (guide.get('add_evidence') or {}).get('receipt'):
            guide.update(step='open_cart', from_add=True)
            return self._guide_cart(task_id, context, generation, observation)
        pending = guide.get('selected_transition_pending')
        frame = current = None
        model_attempted = False
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                self._pause(task_id, .4)
                observation = self._guide_read(task_id, context, generation)
            observation, frame = self._handoff_frame(task_id, context, generation, observation, 'selection',
                'selection:' + handoff + ':' + uuid.uuid4().hex)
            current = pages.selected_sku(observation)
            guide['selection_observation'] = {'frame_ref': (frame or {}).get('observation_id')}
            if frame:
                seen = pages.add_facts(frame, self._frame_words(frame))
                guide['selection_observation'].update(seen)
                # A user may have already added while an older invitation was visible.
                # Record the receipt and continue to the cart, never add again.
                if seen.get('receipt'):
                    guide['add_evidence'] = {**(guide.get('add_evidence') or {}), **seen, 'frame_ref': frame['observation_id'], 'user_reported': not pending}
                    guide.update(step='open_cart', from_add=False)
                    return self._guide_cart(task_id, context, generation, observation)
                if not current and not model_attempted:
                    from guided_selected_action import locate
                    model_attempted = True
                    bound = locate(self, task_id, context, generation, frame)
                    if bound:
                        observation = frame = bound
                        current = pages.selected_sku(bound)
            if frame and current:
                break
        else:
            if pending:
                guide.update(step='open_cart', from_add=False, selected_transition_pending=False)
                return self._guide_cart(task_id, context, generation, observation)
            self._save(task_id, context, generation)
            if not frame:
                raise RuntimeError('规格画面保存失败，尚未点击加购；这是画面读取故障，不是规格未确认。')
            raise RuntimeError('已保存规格画面，但未找到可用的加购按钮，尚未点击加购。')
        node, spec, quantity = current
        operation = pages.selected_operation(observation)
        transitions = guide.setdefault('selected_transitions', [])
        if pending:
            previous = transitions[-1]
            if not can_continue(previous, operation) or (guide.get('add_evidence') or {}).get('receipt'):
                guide.update(step='open_cart', from_add=False, selected_transition_pending=False)
                return self._guide_cart(task_id, context, generation, observation)
            guide['selected_transition_pending'] = False
        step = len(transitions) + 1
        if step > POLICY['max_transitions']:
            raise RuntimeError('加购页面反复跳转，已保留每一步证据。')
        product = next((pages.label(n) for n in frame['targets'] if re.search(
            r'/(?:ware_name|product_name|item_title|detail_title)$', n.get('resource_id') or '', re.I)), None)
        prior = guide.get('add_evidence') or {}
        preserve = prior.get('selection_frame_ref') and prior.get('selection_frame_operation') != 'entry'
        evidence = guide['add_evidence'] = {
            **prior, 'handoff_id': handoff,
            'selection_frame_ref': prior['selection_frame_ref'] if preserve else frame['observation_id'],
            'selection_frame_operation': prior.get('selection_frame_operation') if preserve else operation,
            'product_title': product or prior.get('product_title') or guide.get('title'),
            'spec': prior.get('spec') if preserve else spec, 'quantity': prior.get('quantity') if preserve else quantity,
            'dispatch': 'reserved', 'prior_cart_quantity': prior.get('prior_cart_quantity', pages.sku_cart_quantity(frame)), 'receipt': prior.get('receipt'),
        }
        action = pages.tap(node, 'ADD_SELECTED_SKU', pages.label(node))
        from dealpilot_algorithm.guided_contract import execution_contract
        retry = execution_contract()['retry']
        attempts = guide.setdefault('selected_add_attempts', {})
        attempt_key = handoff if step == 1 else handoff + ':step' + str(step)
        if guide.get('selected_retry_id'):attempt_key+=':retry:'+guide['selected_retry_id']
        attempt = attempts.get(attempt_key, 0) + 1
        if attempt > retry['max_attempts']:
            raise RuntimeError('加购按钮恢复次数已用完，已保留失败原因与规格图。')
        attempts[attempt_key] = attempt
        transition = {'step': step, 'operation': operation, 'frame_ref': frame['observation_id'],
                      'dispatch': 'reserved', 'attempt': attempt}
        transitions.append(transition)
        guide['selected_transition_pending'] = True
        guide['message'] = {'entry':'正在打开加购入口', 'confirm':'正在确认你已选好的规格', 'add':'正在加入购物车，随后自动核价'}[operation]
        self.store.event(task_id, 'GUIDED_SELECTED_TRANSITION', message=guide['message'], data=transition)
        self._guide_action(task_id, context, generation, frame, action,
                           key='ADD_SELECTED_SKU:' + handoff + ':step%d:%d' % (step, attempt)
                               + (':retry:'+guide['selected_retry_id'] if guide.get('selected_retry_id') else ''), selected_handoff=handoff)
        if evidence['dispatch'] == 'not_sent':
            guide['selected_transition_pending'] = False
            transitions.pop()
            self._save(task_id, context, generation)
            error = evidence['action_receipt'].get('error')
            if (error in retry['recoverable_errors'] or removed_own_overlay(evidence['action_receipt'])) and attempt < retry['max_attempts']:
                self._pause(task_id, .3)
                return self._add_selected(task_id, context, generation, self._guide_read(task_id, context, generation))
            raise RuntimeError('手机未执行加购：%s。已保存规格图和原始失败原因。' % (error or '点击被拒绝'))
        shop = PLATFORM_PACKAGES[guide['platform']]
        def receipt(view):
            event = view['native_state'].get('selectedAddReceipt') or {}
            if event.get('handoff') == handoff and pages.RECEIPT.fullmatch(event.get('text') or ''):
                return event['text'], 'platform_event'
            value = pages.add_facts(view, [])['receipt']
            return (value, 'platform_page') if value else (None, None)
        after = self._guide_read(task_id, context, generation)
        if after['package'] in shop and not receipt(after)[0] and pages.page(after) != 'CART':
            after = self._guide_after(task_id, context, generation, lambda o:
                o['package'] not in shop or receipt(o)[0] or pages.page(o) == 'CART', waits=(.10, .22, .40))
        if after['package'] not in shop:
            self._guide_block(task_id, context, generation, '已发起本次加购。请回到购物 App 核对购物车。')
        # A generic confirmation may itself have added the SKU. A missing toast
        # cannot authorize opening the detail's Add button and adding it again.
        if operation == 'entry' and evidence['dispatch'] == 'sent' and not receipt(after)[0] and pages.page(after) != 'CART':
            self._save(task_id, context, generation)
            return self._add_selected(task_id, context, generation, after)
        guide['selected_transition_pending'] = False
        value, source = receipt(after)
        if value:
            evidence.update(receipt=value, receipt_source=source)
        if pages.page(after) in {'PRODUCT_DETAIL', 'SKU_PANEL', 'ADD_RECEIPT'} or evidence['receipt']:
            after, post = self._handoff_frame(task_id, context, generation, after, 'add_receipt', 'receipt:' + handoff)
            if post:
                value, source = receipt(post)
                if value:
                    evidence.update(receipt=value, receipt_source=source)
                evidence['receipt_frame_ref'] = post['observation_id']
                self._save(task_id, context, generation)
                self._queue_reading(task_id, context, generation, 'add', post,
                                    {key: evidence.get(key) for key in ('spec', 'quantity', 'receipt')})
        self.store.event(task_id, 'GUIDED_ADD_OBSERVED', message='加购点击已接受，进入购物车核价' if evidence['dispatch'] == 'sent'
                         else '加购回执未返回，进入购物车检查结果，不重复加购', data=evidence)
        guide.update(step='open_cart', from_add=False)
        self._save(task_id, context, generation)
        return self._guide_cart(task_id, context, generation, after)

    def _settled_home(self, task_id, context, generation, observation, shop):
        """Re-read a freshly opened shop home until its cart entry stops moving (max ~2 s)."""
        def key(o):
            action = pages.cart_action(o) if o['package'] in shop else None
            return (action or {}).get('target_id'), (action or {}).get('x'), (action or {}).get('y'), len(o.get('targets') or [])
        previous = key(observation)
        for _ in range(4):
            if pages.page(observation) != 'HOME':
                return observation
            self._pause(task_id, .45)
            current = self._guide_read(task_id, context, generation)
            if current['package'] not in shop:
                return current
            now = key(current)
            observation = current
            if now == previous and now[0]:
                return observation
            previous = now
        return observation

    def _cart_probe(self, task_id, context, generation, observation):
        """Keep a candidate screenshot only after its own pixels or native surface verify the cart."""
        frame = self._guide_read(task_id, context, generation, picture=True, expected=observation['native_state'])
        if not frame:
            return observation, None, None
        ref = frame['observation_id']
        keep = False
        try:
            if frame['package'] != observation['package']:
                return frame, None, None
            if pages.page(frame) == 'CART':
                reason = pages.cart_arrival(frame) or 'cart_controls'
            else:
                reason = pages.cart_photo_kind(frame, self._frame_words(frame))
                if reason != 'cart_screenshot':
                    return frame, None, reason
            self._check(task_id, generation)
            keep = True
            self.store.event(task_id, 'GUIDED_HANDOFF_FRAME', message='已保存核实后的购物车画面',
                data={'step': context['guided']['step'], 'section': 'cart', 'page': 'CART', 'frame_ref': ref})
            return {**frame, 'verified_cart_photo': True}, frame, reason
        finally:
            if not keep:
                if frame['package'] == observation['package']:
                    context['guided'].setdefault('cart_diagnostics', []).append({'frame_ref': ref, 'page': pages.page(frame)})
                    self._save(task_id, context, generation)
                    self.store.event(task_id, 'GUIDED_CART_DIAGNOSTIC', message='已保存尚未识别的购物车目标画面',
                                     data={'frame_ref': ref, 'page': pages.page(frame), 'quote_verified': False})
                else:
                    (self.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')).unlink(missing_ok=True)

    def _guide_cart(self, task_id, context, generation, observation):
        guide = context['guided']
        kind = pages.page(observation)
        shop = PLATFORM_PACKAGES[guide['platform']]
        original_window = observation['native_state'].get('windowId')
        manual = not guide.get('automatic_cart')
        invitation = guide.pop('observer_invitation', None)
        if not manual and invitation and kind != 'CART':
            from runtime import _Interrupted
            with self._condition:
                self._check(task_id, generation)
                guide.update(step=invitation['step'], automatic_cart=False, message=invitation['manual']['instructions'])
                self._owner('HUMAN', task_id, context['runtime']['serial'])
                self._save(task_id, context, generation, status='HUMAN_WAIT', manual_request=invitation['manual'])
                self._invalidate(task_id)
            raise _Interrupted()
        reread = guide['step'] in {'reread_cart','read_cart','refresh','picture_cart'}
        if (manual and kind != 'CART' and guide['step'] != 'picture_cart' and not (reread and kind == 'UNKNOWN') and not cart_open_attempted(guide)
                and not observation['native_state'].get('cartActivityClass')
                and not observation['native_state'].get('cartHeaderCandidate')):
            trip = guide.get('cart_retry_token') or guide.get('cart_ref') or ''
            def dispatch(current, action):
                if not action:
                    return False
                key = action['native_intent'] + (':' + trip if trip else '')
                return self._guide_action(task_id, context, generation, current, action, key=key)
            from guided_selected_action import receipt_close
            close_receipt = receipt_close(observation)
            if close_receipt and not pages.cart_action(observation):
                if dispatch(observation, close_receipt):
                    observation = self._guide_after(task_id, context, generation, lambda o:
                        bool(pages.cart_action(o)) or pages.page(o) == 'CART')
                    kind = pages.page(observation)
            if (guide.get('from_add', guide['step'] == 'open_cart') and not (guide.get('add_evidence') or {}).get('selection_frame_ref')
                    and kind in {'PRODUCT_DETAIL', 'SKU_PANEL', 'ADD_RECEIPT'}):
                observation, frame = self._handoff_frame(task_id, context, generation, observation, 'add')
                kind = pages.page(observation)
                if observation['package'] in shop and kind in {'PRODUCT_DETAIL', 'SKU_PANEL', 'ADD_RECEIPT'}:
                    facts = pages.add_facts(observation, [])
                    guide['add_evidence'] = {**facts, 'user_reported': True, 'page': kind,
                                            'frame_ref': (frame or {}).get('observation_id'),
                                            'observation_id': observation['observation_id']}
                    self._save(task_id, context, generation)
                    self._queue_reading(task_id, context, generation, 'add', frame, facts)
                    self.store.event(task_id, 'GUIDED_ADD_OBSERVED', message='已读取加购交接画面', data=guide['add_evidence'])
            observation = self._guide_read(task_id, context, generation)
            kind = pages.page(observation)
            if observation['package'] in shop and kind in {'SKU_PANEL', 'OFFER_PANEL'}:
                # Only a SKU receipt with an explicit cart destination can bypass its close control.
                if kind == 'OFFER_PANEL' or not pages.cart_action(observation, explicit_only=True):
                    close = pages.close_control(observation)
                    if close and dispatch(observation,
                            pages.tap(close, 'CLOSE_CART_SHEET', '关闭面板')):
                        observation = self._guide_after(task_id, context, generation, lambda o: pages.page(o) != kind)
            kind = pages.page(observation)
            if observation['package'] in shop and kind in {'PRODUCT_DETAIL', 'ADD_RECEIPT', 'HOME', 'SEARCH_RESULTS', 'SKU_PANEL', 'UNKNOWN'}:
                action = pages.cart_action(observation, explicit_only=kind == 'SKU_PANEL')
                if not action and kind in {'PRODUCT_DETAIL', 'ADD_RECEIPT', 'SEARCH_RESULTS', 'UNKNOWN'} and ('OPEN_CART' + (':'+trip if trip else '')) not in guide['dispatches']:
                    from dealpilot_algorithm.guided_contract import execution_contract
                    policy = execution_contract()['retry']
                    home = {'type': 'open_app', 'native_intent': 'CART_HOME', 'search_home': True, 'target_text': '打开平台首页'}
                    opened = dispatch(observation, home)
                    for attempt in range(1, policy['max_attempts']):
                        # 0.6.0 JD: the page changed between reading and sending
                        # (page_state_changed, nothing sent) and the user had to open
                        # the cart by hand. An unsent home trip is re-read and retried.
                        receipt = guide.get('cart_home_navigation') or {}
                        if opened or receipt.get('sent') is not False or receipt.get('error') not in policy['recoverable_errors']:
                            break
                        self._pause(task_id, .3)
                        observation = self._guide_read(task_id, context, generation)
                        opened = self._guide_action(task_id, context, generation, observation, home,
                                                    key='CART_HOME' + (':' + trip if trip else '') + ':retry:' + str(attempt))
                    if opened:
                        observation = self._guide_after(task_id, context, generation,
                            lambda o: o['package'] in shop and pages.page(o) in {'HOME', 'CART'})
                        observation = self._settled_home(task_id, context, generation, observation, shop)
                        action = pages.cart_action(observation) if pages.page(observation) == 'HOME' and observation['package'] in shop else None
                from dealpilot_algorithm.guided_contract import execution_contract
                retry = execution_contract()['retry']
                accepted = dispatch(observation, action)
                for attempt in range(1, retry['max_attempts'] + 1):
                    nav = guide.get('cart_navigation') or {}
                    # 0.6.0 JD: the home page was still rebuilding its tab bar; the tap
                    # was refused as target_changed, then guided_target_unavailable.
                    # Neither was sent, so waiting for a settled bar and trying again is safe.
                    if (accepted or not action or nav.get('sent') is not False
                            or nav.get('error') not in {*retry['recoverable_errors'], 'guided_target_unavailable'}):
                        break
                    self._pause(task_id, .6)
                    observation = self._settled_home(task_id, context, generation, self._guide_read(task_id, context, generation), shop)
                    action = pages.cart_action(observation)
                    if not action:
                        break
                    key = 'OPEN_CART' + (':' + trip if trip else '') + ':retry:' + str(attempt)
                    accepted = self._guide_action(task_id, context, generation, observation, action, key=key)
                if accepted:
                    observation = self._guide_after(task_id, context, generation, lambda o:
                        o['package'] not in shop or pages.page(o) == 'CART' or
                        o['native_state'].get('cartActivityClass') or o['native_state'].get('cartDestinationCandidate'),
                        waits=(.2, .4, .75, 1.2, 1.8))
        if observation['package'] not in shop:
            self._guide_block(task_id, context, generation, '页面已离开购物平台，请回到本次购物 App。')
        kind = pages.page(observation)
        destination = observation['native_state'].get('cartDestinationCandidate')
        if manual and (kind == 'CART' or destination) and not pages.cart_contents_visible(observation):
            observation = self._guide_after(task_id, context, generation, lambda o:
                o['package'] not in shop or pages.cart_contents_visible(o)
                or (pages.page(o) != 'CART' and not o['native_state'].get('cartDestinationCandidate')),
                waits=(.25, .5, .75))
        raw = observation['native_state']
        kind = pages.page(observation)
        frame = photo_kind = None
        candidate = (kind in {'HOME', 'UNKNOWN'} and (raw.get('cartHeaderCandidate') or raw.get('cartDestinationCandidate'))
                     or kind == 'UNKNOWN' and reread)
        if observation['package'] in shop and manual:
            if kind == 'CART':
                for attempt in range(MAX_ATTEMPTS):
                    observation, frame = self._handoff_frame(task_id, context, generation, observation, 'cart',
                        'cart:%s:%d' % (guide.get('command_id', ''), attempt))
                    if frame or pages.page(observation) != 'CART':
                        break
                    self._pause(task_id, .4)
                    observation = self._guide_read(task_id, context, generation)
            elif candidate:
                key = picture_key(observation)
                attempts = guide.get('cart_probe_attempts') or {}
                count = attempts.get('count', 0) if attempts.get('view') == key else 0
                if count < MAX_ATTEMPTS:
                    observation, frame, photo_kind = self._cart_probe(task_id, context, generation, observation)
                    guide['cart_probe_attempts'] = {'view': key, 'count': 0 if frame else count + 1}
                else:
                    photo_kind = 'attempt_limit'
                if photo_kind == 'protected':
                    self._guide_block(task_id, context, generation, '页面显示登录、验证或订单确认，请自行处理。')
            kind = pages.page(observation)
        raw = observation['native_state']
        route = pages.cart_arrival(observation) or (photo_kind if kind == 'CART' else None)
        if kind == 'CART' and not route:
            route = 'cart_controls'
        self.store.event(task_id, 'GUIDED_CART_CHECK', message='已检查购物车所在页面', data={
            'page': kind, 'arrival_evidence': route, 'activity_seen': bool(raw.get('cartActivityClass')),
            'cart_heading': bool(raw.get('cartHeaderCandidate')), 'new_cart_destination': bool(raw.get('cartDestinationCandidate')),
            'window_changed': raw.get('windowId') != original_window,
            'observation_id': observation['observation_id'], 'frame_ref': (frame or {}).get('observation_id'),
            'has_cart_content': pages.cart_contents_visible(observation), 'manual': manual})
        if observation['package'] not in shop:
            self._guide_block(task_id, context, generation, '读取期间已离开购物平台，请回到本次购物 App。')
        if kind != 'CART':
            if guide.get('cart_observation_requested') and kind in {'HOME','PRODUCT_DETAIL','SKU_PANEL','SEARCH_RESULTS','ADD_RECEIPT'}:
                guide.update(cart_observing=False, quote_pending=True)
                return self._guide_finish(task_id, context, generation, '已离开购物车，观测暂停。之前的画面已保留，返回购物车后可更新合计。')
            evidence = guide.get('add_evidence') or {}
            hint = '已读到加购成功提示。' if evidence.get('receipt') else '已记录你的加购交接。'
            if raw.get('cartActivityClass') or photo_kind == 'obstructed':
                title, hint = '已进入购物车，等待商品行显示', hint + '请让购物车商品行可见后读取当前页。'
            else:
                visible = {'PRODUCT_DETAIL': '当前画面是商品详情。', 'SKU_PANEL': '当前画面是规格选择。', 'HOME': '当前画面是平台首页。',
                           'SEARCH_RESULTS': '当前画面是搜索结果。'}.get(kind, '当前画面尚未核实。')
                title, hint = '购物车页面待核实', hint + visible + '显示购物车后可以读取当前页。'
            if photo_kind == 'attempt_limit':
                hint += f'同一画面已核对 {MAX_ATTEMPTS} 次，请让购物车标题或商品行可见后再读。'
            inspect = cart_open_attempted(guide) or raw.get('cartHeaderCandidate') or guide['step'] == 'picture_cart'
            nav_result = guide.get('cart_navigation') or {}
            if nav_result.get('sent') is False and kind not in {'CART', 'BLOCKED'} and not raw.get('cartActivityClass'):
                title = '请手动打开购物车'
                hint = '手机未收到打开购物车的点击。请在购物 App 打开购物车，看到商品列表后点「我已在购物车，读取当前页」。'
                inspect = True
            elif (guide['step'] == 'open_cart' and not nav_result and not cart_open_attempted(guide)
                  and not raw.get('cartActivityClass') and not raw.get('cartHeaderCandidate')):
                title = '请手动打开购物车'
                hint += '当前页面没有可核实的购物车入口。请打开购物车后点「我已在购物车，读取当前页」。'
                inspect = True
            if guide.get('selected_add_handoff'):
                self._save(task_id, context, generation)
                if guide.get('cart_capture_binding') or reread:
                    raise RuntimeError('购物车画面补读失败，已保留加购记录和上次画面；恢复后继续读取购物车。')
                raise RuntimeError('自动进入购物车未完成，已保留加购证据，重试将只核对购物车，不重复加购。')
            self._guide_wait(task_id, context, generation, 'cart_wait', title, hint,
                             ['picture_cart' if inspect else 'open_cart', 'finish'])
        if frame:
            guide['cart_capture_binding'] = user_cart.capture_binding(frame)
        if guide.get('cart_selection_owner') == 'user':
            if not guide.get('user_cart_ack'):
                self._guide_wait(task_id, context, generation, 'cart_select', '请勾选准备结算的商品',
                    '已打开购物车。请自行勾选准备结算的商品、调整数量；选好后点「已选好，开始核价」。助手读取你选择的商品和合计。',
                    ['confirm_cart', 'finish'])
            return self._read_user_cart(task_id, context, generation, observation, frame)
        selection = guide.get('add_evidence') or {}
        selected_spec = selection.get('spec') if selection.get('selection_frame_ref') or selection.get('frame_ref') else None
        quantity = selection.get('quantity') if selected_spec else None
        quantity = quantity or self.store.get_task(task_id)['input'].get('quantity', 1)
        facts = pages.cart_facts(observation, guide.get('title'), quantity, selected_spec)
        rows=pages.cart_rows(observation)
        if guide.get('selected_add_handoff'):facts['isolation_required']=True
        needs_other_rows=(guide.get('selected_add_handoff') and facts.get('selected_count') not in {None,0}
            and not (facts.get('selected') is True and facts.get('selected_count')==1)
            and len(rows)<2)
        if frame and (not facts.get('title') or needs_other_rows):
            words = self._frame_words(frame)
            pages.read_cart_total(facts, words, frame['height'], quantity)
            try:
                request,images=cart_isolation.image_request(self,task_id,guide,frame)
                request['missing_information']=pages.cart_gaps(facts,frame['observation_id'])
                answer = self.engine.call('page_info', task_id,request,
                    images=images, cancelled=lambda:not self._guide_current(task_id,generation))
                self._check(task_id,generation)
                data=answer.get('data') or {}; view=data.get('page') or {}
                if (view.get('platform')==guide['platform'] and view.get('page_type')=='CART' and view.get('page_loaded') is not False
                        and not any(o.get('blocking') for o in view.get('overlays',[]))):
                    diagnostic=cart_image.supplement(facts,data.get('cart') or {},words,frame,guide.get('title'),quantity,
                        read_crop=self.text_reader.read_crop,allow_other_rows=len(images)>1)
                    self.store.event(task_id,'GUIDED_CART_IMAGE_EVIDENCE',message='购物车图像证据校验',data=diagnostic)
                    rows+=cart_isolation.visible_image_rows(data.get('cart') or {},words,frame,self.text_reader.read_crop)
            except Exception as error:
                self.store.event(task_id,'GUIDED_CART_IMAGE_PENDING',message='购物车图片读取尚未完成',
                    data={'frame_ref':frame['observation_id'],'reason':type(error).__name__,'detail':str(error)[:180]})
        review_selected_cart(self, task_id, guide, frame, facts,
            lambda: self._guide_current(task_id,generation))
        self._check(task_id,generation)
        if facts.get('selection_image_supported'):
            quantity = facts['quantity']
        action=cart_isolation.next_action(guide,facts,rows,observation,frame)
        if action:
            state=guide['cart_isolation'];before_view=cart_isolation.viewport(observation,None)
            guide['message']=action['target_text']
            self._save(task_id,context,generation)
            self.store.event(task_id,'GUIDED_CART_ISOLATION',message=guide['message'],data={
                'handoff':state['handoff'],'run':state['run'],'action':state['actions'],
                'intent':action['native_intent'],'frame_ref':(frame or {}).get('observation_id'),
                'selected_count':facts.get('selected_count'),'target_verified':bool(facts.get('selected_sku_in_cart'))})
            self._guide_action(task_id,context,generation,observation,action,
                key=action['native_intent']+':'+state['run']+':'+str(state['actions']))
            guide.update(step='reread_cart',command_id=uuid.uuid4().hex,automatic_cart=False)
            observation=self._guide_after(task_id,context,generation,lambda o:
                o['package'] not in shop or (before_view is not None and cart_isolation.viewport(o,None)!=before_view))
            return self._guide_cart(task_id,context,generation,observation)
        pages.reconcile_add(selection, facts)
        self.store.event(task_id, 'GUIDED_CART_OBSERVED', message='记录购物车目标行、勾选数量和合计',
                         data={'observation_id': observation['observation_id'], 'frame_ref': (frame or {}).get('observation_id'),
                               'automatic': not manual, 'facts': facts})
        guide.update(cart=facts, cart_ref=observation['observation_id'], cart_summary=pages.cart_headline(facts),
                     cart_signature=observation['native_state'].get('cartSignature', ''))
        guide['cart_frame_ref'] = (frame or {}).get('observation_id')
        guide['quote_pending'] = False
        from datetime import datetime, timezone
        guide['cart_observed_at'] = datetime.now(timezone.utc).isoformat()
        guide['cart_missing_information'] = pages.cart_gaps(facts,guide['cart_frame_ref'])
        guide['cart_offer_scope'] = 'cart:' + guide['cart_ref']
        guide.pop('cart_offer_note', None)
        guide.pop('cart_offer_coverage', None)
        if manual and frame:
            self._save(task_id, context, generation)
            if pages.missing_cart(facts):
                self._queue_reading(task_id, context, generation, 'cart', frame, {'facts': facts, 'quantity': quantity})
            scan = OfferScan(self, task_id, context, generation, scope='cart:' + guide['cart_ref'])
            scan.cart(observation)
        # Hold this short checkpoint until the invitation/result is persisted. An
        # instant background read can then safely complete the matching cart review.
        with self._condition:
            if frame and pages.missing_cart(facts):
                self._queue_reading(task_id, context, generation, 'cart', frame, {'facts': facts, 'quantity': quantity})
                reading = self.store.get_task(task_id)['context']['guided_readings'][context['runtime']['side'].lower()]['cart']
                if reading.get('facts'):
                    facts = reading['facts']
                    guide.update(cart=facts, cart_summary=pages.cart_headline(facts))
            missing = pages.missing_cart(facts)
            if missing:
                reading = self.store.get_task(task_id)['context'].get('guided_readings', {}).get(
                    context['runtime']['side'].lower(), {}).get('cart', {})
                if frame and reading.get('ref') == frame['observation_id'] and reading.get('state') == 'pending':
                    self._guide_wait(task_id, context, generation, 'cart_reading', '证据已保存，正在核价',
                                     '正在后台读取刚保存的购物车截图，完成后会自动显示结果。你可以继续查看购物 App。', [])
                if guide.get('selected_add_handoff'):
                    self._save(task_id, context, generation)
                    raise RuntimeError('自动核价未完成：' + '、'.join(missing) + '尚未核实。已保存证据，不输出未核实价格。')
                self._guide_wait(task_id, context, generation, 'cart_review', '已进入购物车，报价待核',
                                 '已进入购物车。' + guide['cart_summary'] + '。可让' + '、'.join(missing) + '可见后重新读取，也可保留已有结果。',
                                 ['reread_cart', 'finish'], retry_choice='reread_cart')
            return self._guide_finish(task_id, context, generation, pages.cart_note(facts))

    def _read_user_cart(self, task_id, context, generation, observation, frame):
        guide = context['guided']
        if not frame:
            raise RuntimeError('未取得新的购物车画面，已保留加购记录和你的勾选；恢复后继续读取。')
        from guided_cart_settle import settle
        observation,frame,settling=settle(self,task_id,context,generation,observation,frame)
        if settling and settling!='timed_out':
            self._guide_wait(task_id,context,generation,'cart_select','购物车画面需要重新确认',
                '等待优惠计算时页面发生变化或未取得新的购物车画面，已停止自动重读。请回到购物车后继续核价。',
                ['confirm_cart','finish'], retry_choice='confirm_cart')
        # The quote comes from the footer (OCR + native). Item rows needing the model
        # are read in the background after the phone is handed back.
        facts = user_cart.read(self, task_id, guide, frame, lambda: self._guide_current(task_id, generation), model=False)
        self._check(task_id, generation)
        selection = guide.get('add_evidence') or {}
        pages.reconcile_add(selection, pages.cart_facts(frame, guide.get('title'), selection.get('quantity') or 1, selection.get('spec')))
        from datetime import datetime, timezone
        guide.update(cart=facts, cart_ref=frame['observation_id'], cart_frame_ref=frame['observation_id'],
                     cart_capture_binding=user_cart.capture_binding(frame), quote_pending=False,
                     cart_summary=pages.cart_headline(facts), cart_observed_at=frame.get('captured_at') or datetime.now(timezone.utc).isoformat(),
                     cart_signature=observation['native_state'].get('cartSignature') or
                        'opaque:%s:%s' % (observation['native_state'].get('windowId'), observation['native_state'].get('shopRevision', 0)))
        guide['cart_missing_information'] = pages.cart_gaps(facts, frame['observation_id'])
        self.store.event(task_id, 'GUIDED_USER_CART_OBSERVED', message=guide['cart_summary'], data={
            'frame_ref': frame['observation_id'], 'facts': facts, 'selection_owner': 'user'})
        if guide.pop('assistant_opened_cart', False) and facts.get('selected_count') != 1:
            # The assistant opened the cart, so the ticks were never confirmed by the user.
            # Quote only this item: anything other than exactly one ticked row waits.
            guide['quote_pending'] = True
            self._save(task_id, context, generation)
            count = facts.get('selected_count')
            self._guide_wait(task_id, context, generation, 'cart_select', '请只勾选本次商品',
                ('购物车里当前勾选了 %s 件。' % count if count is not None else '未读到购物车勾选件数。') +
                '请只勾选本次加购的这一件，取消其他商品的勾选，然后点「已选好，开始核价」。',
                ['confirm_cart', 'finish'], retry_choice='confirm_cart')
        # Visible offer evidence is useful even while the checkout total needs a
        # reread. Bind it to this selection before yielding the phone back.
        guide['cart_offer_scope'] = 'cart:' + frame['observation_id']
        guide['quote_pending'] = bool(pages.missing_cart(facts))
        self._save(task_id, context, generation)
        if facts.get('item_details_pending') and not pages.missing_cart(facts):
            # The item rows (and the bought spec the other platform searches
            # for) are read from this saved image now, not after the offer
            # drawer: in the 0.6.0 run they waited 42 s and JD's search 7 s.
            self._queue_reading(task_id, context, generation, 'cart', frame,
                                {'user_cart': True, 'facts': facts, 'quantity': facts.get('quantity') or 1})
        if not facts.get('calculation_pending'):
            OfferScan(self, task_id, context, generation, scope=guide['cart_offer_scope']).cart(observation, frame)
        if pages.missing_cart(facts):
            if facts.get('calculation_pending'):
                self._guide_wait(task_id,context,generation,'cart_select','平台仍在计算优惠',
                    '购物车仍显示“优惠计算中”，已自动重新截图核对，尚未出现待结算合计。优惠前价格不作为报价；平台计算完成后可继续核价。',
                    ['confirm_cart','finish'], retry_choice='confirm_cart')
            self._guide_wait(task_id, context, generation, 'cart_select', '待结算合计尚未读全',
                '尚未读到：' + '、'.join(pages.missing_cart(facts)) + '。请让购物车底部合计可见后继续。',
                ['confirm_cart', 'finish'], retry_choice='confirm_cart')
        # Commit the completed execution before foregrounding DP: onResume may
        # immediately request pause and invalidate an unfinished generation.
        result = self._guide_finish(task_id, context, generation, pages.cart_note(facts))
        self._show_task(task_id, context)
        return result

    def _show_task(self, task_id, context):
        """The shop-side work of this cart is done: bring DealPilot's task page forward."""
        show = getattr(getattr(self, 'device', None), 'show_task', None)
        if not callable(show):
            return
        try:
            shown = bool(show(task_id))
        except Exception as error:  # Returning is a convenience; the result is already saved.
            shown = False
            self.store.event(task_id, 'GUIDED_RETURN_APP', message='未能自动回到 DealPilot',
                             data={'reason': type(error).__name__})
            return
        self.store.event(task_id, 'GUIDED_RETURN_APP', message='已回到 DealPilot 显示核价' if shown else '未能自动回到 DealPilot',
                         data={'side': context['runtime']['side']})

    def _guide_finish(self, task_id, context, generation, note):
        guide = context['guided']
        side = context['runtime']['side'].lower()
        choices = ['refresh'] if guide.get('cart_ref') else []
        if (guide.get('cart') or {}).get('threshold'):
            choices.insert(0, 'follow')
        if side == 'source':
            choices.append('compare')
        guide.update(
            step='result', message=note, result_actions={'id': uuid.uuid4().hex, 'buttons': buttons(choices)}
        )
        context['offer_interpretation_enabled'] = getattr(self.engine, 'supports_offer_interpretation', False) is True
        reports = context.setdefault('platform_reports', {})
        reports[side] = {
            'platform': guide['platform'],
            'title': guide.get('title'),
            'strategy': {'summary': note, 'steps': []},
            'cart': guide.get('cart'),
            'cart_frame_ref': guide.get('cart_frame_ref'),
            'offers': guide.get('offers', []),
            'display_price': guide.get('display_price'),
            'offer_unknowns': guide.get('offer_unknowns', []),
            'offer_status': guide.get('offer_status'),
            'offer_issues': guide.get('offer_issues', []),
            'offer_evidence': guide.get('offer_evidence', []),
            'offer_tab_coverage': copy.deepcopy(guide.get('offer_tab_coverage', {})),
            'offer_tab_transitions': copy.deepcopy(guide.get('offer_tab_transitions', [])),
            'offer_coverage': guide.get('offer_coverage'),
            'offer_text_only': guide.get('offer_text_only', []),
            'offer_coverage_note': guide.get('offer_coverage_note'),
            'add_evidence': guide.get('add_evidence'),
            'selection_observation': guide.get('selection_observation'),
            'cart_offer_note': guide.get('cart_offer_note'),
            'cart_offer_coverage': guide.get('cart_offer_coverage'),
            'cart_offer_scope': guide.get('cart_offer_scope'),
            'cart_diagnostics': guide.get('cart_diagnostics', []),
            'cart_observed_at': guide.get('cart_observed_at'),
            'cart_observing': guide.get('cart_observing', False),
            'quote_pending': guide.get('quote_pending',False),
            'cart_missing_information': guide.get('cart_missing_information', []),
            'offer_missing_information': guide.get('offer_missing_information', []),
            'detail_facts': guide.get('detail_facts'),
        }
        finished = comparison_finished(context)
        # A saved platform closes this execution. Revisiting the cart is not consent.
        stop_comparison_observation(context)
        if finished:
            guide['result_actions']['buttons'] = []
        from dealpilot_algorithm.guided_contract import execution_contract
        facts = guide.get('cart') or {}
        verified = bool(not guide.get('quote_pending') and guide.get('cart_frame_ref') and facts and not pages.missing_cart(facts)
                        and (facts.get('quote_scope') == 'user_selected_cart' or
                             facts.get('target_total_minor') is not None and facts.get('selected_sku_in_cart')))
        completion = execution_contract()['completion']
        from dealpilot_algorithm.purchase import purchase_report
        reports[side]['purchase'] = purchase_report(reports[side],quote_verified=verified)
        guide['purchase'] = reports[side]['purchase']
        status = completion['closed_task_status']
        result = {'result_kind': 'GUIDED_SHOPPING', 'summary': note,
                  'quote_status': completion['with_verified_cart_quote' if verified else 'without_verified_cart_quote'],
                  'platform_reports': copy.deepcopy(reports)}
        self._save(
            task_id,
            context,
            generation,
            status=status,
            phase='DONE',
            result=result,
            manual_request=None,
            error=None,
        )
        self.store.event(
            task_id, 'GUIDED_RESULT', message=note, status='SUCCESS' if verified else 'PARTIAL',
            data={'cart_ref': guide.get('cart_ref'), 'quote_status': result['quote_status'],
                  'comparison_finished': finished, 'cart_observing': guide.get('cart_observing', False)}
        )
        self._owner('NONE', task_id)
        if (guide.get('cart') or {}).get('quote_scope') == 'user_selected_cart':
            # The user's selected cart is the final choice; record it after the
            # result is shown, without a model call or another phone action.
            if not self._defer_preference(task_id, side):
                guided_preferences.record_later(self.store, task_id, side)

    def _defer_preference(self, task_id, side):
        """Item rows still being read in the background: that reading records the choice.

        0.5.72 recorded nothing ("购物车未读到勾选商品") because the footer quote was
        shown before its rows were read.
        """
        with self._condition:
            task = self.store.get_task(task_id) or {}
            context = task.get('context') or {}
            report = (context.get('platform_reports') or {}).get(side) or {}
            reading = ((context.get('guided_readings') or {}).get(side) or {}).get('cart') or {}
            if not ((report.get('cart') or {}).get('item_details_pending') and reading.get('state') == 'pending'
                    and reading.get('ref') == report.get('cart_frame_ref')):
                return False
            report['preference_pending'] = True
            self.store.update_task(task_id, {'context': context})
            return True

    def _finish_saved_comparison(self, task, generation=None):
        """Retire an old observer restart without opening the shop or recomputing evidence."""
        with self._condition:
            if generation is not None:
                self._check(task['id'], generation)
            task = self.store.get_task(task['id'])
            if task.get('archived_at') or task['id'] in self._archiving or self._stopping.is_set():
                raise RuntimeError('当前任务不可恢复')
            context = copy.deepcopy(task['context'])
            stop_comparison_observation(context)
            guide = context['guided']
            both = comparison_finished(context)
            note = ('两个平台的结果已保存，本次任务已结束。重新比价请回首页发起新任务。' if both else
                    '本平台结果已保存，当前执行已结束。另一平台需要你明确开始。')
            guide.update(step='result', message=note, result_actions={
                'id': uuid.uuid4().hex, 'buttons': [] if both else buttons(['compare'])})
            side = context['runtime']['side'].lower()
            report = context['platform_reports'][side]
            result = copy.deepcopy(task.get('result') or {})
            result.update(result_kind='GUIDED_SHOPPING', summary=note,
                platform_reports=copy.deepcopy(context['platform_reports']))
            result.setdefault('quote_status', 'verified' if
                (report.get('purchase') or {}).get('baseline', {}).get('status') == 'verified' else 'incomplete')
            self._invalidate(task['id'])
            self._queue = [item for item in self._queue if item != task['id']]
            updated = self.store.update_task(task['id'], {'context': context, 'status': 'COMPLETED',
                'phase': 'DONE', 'manual_request': None, 'error': None, 'result': result})
            if self._active_task_id in {None, task['id']}:
                self._owner('NONE', task['id'], context['runtime'].get('serial'))
            self.store.event(task['id'], 'GUIDED_COMPARISON_CLOSED', message=note,
                data={'reason': 'retired_automatic_cart_restart', 'comparison_finished': both})
            return updated

    def _run(self, task_id, generation):
        if self._conversation_run(task_id, generation):
            return
        task = self.store.get_task(task_id)
        context = copy.deepcopy(task.get('context') or {})
        guide = context.get('guided')
        if not guide:
            return super()._run(task_id, generation)
        if platform_result_saved(context) and guide.get('cart_observation_requested'):
            return self._finish_saved_comparison(task, generation)
        step = guide['step']
        runtime = context['runtime']
        self._resume_readings(task_id)
        if step == 'finish':
            return self._guide_finish(
                task_id,
                context,
                generation,
                pages.cart_note(guide['cart']) if guide.get('cart') else '保留已见优惠；没有核实目标商品的购物车合计。',
            )
        if step == 'follow':
            return self._guide_wait(
                task_id,
                context,
                generation,
                'cart_follow',
                '等你自行调整购物车',
                '你自行决定是否增减商品。下次明确看到勾选、金额或活动变化时只读一次，不代为凑单。',
                ['open_cart', 'finish'],
            )
        if step == 'demand' or (step == 'search' and runtime['side'] == 'SOURCE' and not context.get('demand')):
            self._guide_demand(task_id, context, generation)
            step = guide['step']
        if step == 'confirm_demand' or (step == 'search' and runtime['side'] == 'SOURCE'
                                       and guide.get('confirmed_review') != self._demand_review(context)):
            return self._confirm_demand(task_id, context, generation)
        if step == 'skip_offers':
            guide['offer_status'] = 'skipped'
            return self._guide_add(task_id, context, generation, '已跳过优惠明细。')
        if step == 'add':
            return self._guide_add(task_id, context, generation)
        serial = self._serial()
        runtime['serial'] = serial
        with self._condition:
            self._check(task_id, generation)
            self._owner('AGENT', task_id, serial)
        if step == 'search':
            return self._guide_search(task_id, context, generation)
        if step == 'pick':
            return self._pick(task_id, context, generation)
        observation = self._guide_read(task_id, context, generation)
        if observation['package'] == APP:
            self._guide_action(task_id, context, generation, observation, {
                'type': 'open_app', 'native_intent': 'RESUME_SHOP', 'target_text': '恢复所选商品页面'},
                key='RESUME_SHOP:' + str(guide.get('resume_attempt_id') or guide.get('command_id', step)))
            observation = self._guide_after(task_id, context, generation, lambda o: o['package'] in PLATFORM_PACKAGES[guide['platform']])
        if observation['package'] not in PLATFORM_PACKAGES[guide['platform']]:
            return self._guide_block(task_id, context, generation, '页面已经切换。请回到本次购物 App 后再交接。')
        if step in {'detail', 'read_offers', 'picture_offers'}:
            return self._guide_detail(task_id, context, generation, observation)
        if step == 'detail_ready':
            scan = OfferScan(self, task_id, context, generation)
            scan.package, scan.observation = observation['package'], observation
            if not scan.restore('PRODUCT_DETAIL'):
                return self._guide_wait(task_id, context, generation, 'detail_return', '请回到本次商品',
                                        '当前尚未回到本次商品或规格面板。请关闭优惠页面后继续。', ['detail_ready', 'finish'])
            return self._guide_add(task_id, context, generation, '优惠证据已保留。')
        if step == 'add_selected':
            return self._add_selected(task_id, context, generation, observation)
        if step in {'open_cart', 'read_cart', 'reread_cart', 'refresh', 'picture_cart'}:
            return self._guide_cart(task_id, context, generation, observation)
        raise ValueError('未识别的购物交接步骤：' + step)
