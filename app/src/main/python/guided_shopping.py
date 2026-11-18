"""Mobile shopping handoffs. Each transition consumes one task-scoped invitation."""
import copy
import hashlib
import json
import re
import uuid
from datetime import date

from adb import PLATFORM_PACKAGES
from dealpilot_algorithm.recovery import MAX_ATTEMPTS, submitted_product_link
from dealpilot_algorithm.workflow import _needs_current_product
import guided_pages as pages
import native_navigation as nav


LABELS = {
    'detail': '我已进详情，查优惠',
    'read_offers': '已展开，读优惠',
    'open_cart': '查看购物车',
    'read_cart': '已在购物车，核价',
    'picture_offers': '截当前页一次并分析',
    'picture_cart': '截购物车一次并分析',
    'finish': '保留已有结果',
    'compare': '查看另一平台',
    'refresh': '更新购物车',
    'follow': '我去凑单，变更后更新',
    'recover': '已处理，回到任务',
}
APP = 'com.dealpilot.mobile'
SEARCH_INPUTS = {'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'}
STEPS = {
    'demand': 1, 'search': 2, 'pick': 3,
    'detail': 4, 'read_offers': 4, 'picture_offers': 4,
    'add': 5, 'open_cart': 6, 'read_cart': 6, 'cart_wait': 6, 'picture_cart': 6, 'refresh': 6,
    'result': 7, 'finish': 7, 'follow': 7, 'cart_follow': 7,
}


def buttons(choices):
    return [{'id': key, 'label': LABELS[key]} for key in choices]


def picture_key(observation):
    data = [
        observation.get('package'),
        (observation.get('native_state') or {}).get('windowId'),
        [(t.get('text'), t.get('bounds'), t.get('checked')) for t in observation.get('targets', [])],
    ]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


class GuidedShopping:
    def _guide_restore(self, task):
        guide = task['context']['guided']
        # 0.5.34 used the same invitation for incomplete searches and real results.
        # On explicit resume, retire only the former; keep all previously sent actions.
        invitation = task.get('manual_request') or {}
        if (guide['step'] == 'pick' and not guide.get('result_ref')
                and not invitation.get('instructions', '').startswith('站内搜索完成。')):
            guide.update(step='search', message='AI 正在核实之前中断的站内搜索')
            self.store.update_task(task['id'], {'context': task['context'], 'manual_request': None, 'phase': 'SEARCH'})
            return
        if task.get('manual_request') or not guide.get('platform'):
            return
        step = guide['step']
        if step in {'demand', 'search', 'finish'}:
            return
        cart = step in {'read_cart', 'open_cart', 'refresh', 'picture_cart'}
        if cart:
            stage, choices = 'cart_wait', ['read_cart', 'finish']
        elif step in {'read_offers', 'picture_offers'}:
            stage, choices = 'add', ['open_cart', 'read_offers', 'picture_offers', 'finish']
        elif guide.get('result_ref'):
            stage, choices = 'pick', ['detail', 'finish']
        else:
            # A direct link or old selected item may already be open. Do not invent a results page.
            stage, choices = 'detail', ['detail', 'finish']
        guide.update(step=stage, message='之前的操作已停止。请回到购物 App，通过当前按钮交接。')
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
                            'guided': {'step': 'demand', 'dispatches': [], 'message': 'AI 正在联网理解购买需求'},
                            'runtime': {'stage': 'guided', 'side': 'SOURCE'},
                        },
                        'phase': 'DEMAND',
                    },
                )
            return super().submit(task_id)

    def _guide_wait(self, task_id, context, generation, step, title, hint, choices):
        from runtime import _Interrupted

        with self._condition:
            self._check(task_id, generation)
            guide = context['guided']
            guide.update(step=step, message=hint)
            guide.pop('command_id', None)
            context['runtime']['stage'] = 'guided'
            manual = {
                'type': 'guided_shop',
                'id': uuid.uuid4().hex,
                'title': title,
                'instructions': hint,
                'platform': guide['platform'],
                'buttons': buttons(choices),
            }
            self._owner('HUMAN', task_id, context['runtime'].get('serial'))
            phase = {'pick': 'CHOOSE', 'add': 'USER_CART', 'cart_wait': 'CART', 'cart_follow': 'CART'}.get(
                step, 'DETAIL_OFFER'
            )
            if step == 'blocked' and guide.get('resume_step') == 'search':
                phase = 'SEARCH'
            self._save(task_id, context, generation, status='HUMAN_WAIT', phase=phase, manual_request=manual)
            self.store.event(
                task_id,
                'GUIDED_HANDOFF',
                message=title,
                data={'step': step, 'actions': choices},
                status='HUMAN_WAIT',
            )
            self._invalidate(task_id)
        raise _Interrupted()

    def _guide_control(self, task, payload):
        from runtime import TERMINAL

        task_id = task['id']
        guide = copy.deepcopy(task['context']['guided'])
        closed = task['status'] == 'COMPLETED'
        invitation = guide.get('result_actions') if closed else task.get('manual_request')
        choice = payload.get('choice')
        if (
            task.get('archived_at')
            or task_id in self._archiving
            or self._stopping.is_set()
            or (not closed and task['status'] != 'HUMAN_WAIT')
            or not invitation
            or payload.get('handoff_id') != invitation.get('id')
            or choice not in [item['id'] for item in invitation.get('buttons', [])]
            or payload.get('actor', 'user') != 'user'
        ):
            raise ValueError('交接已失效，请使用当前悬浮窗的按钮')
        if self._active_task_id not in {None, task_id}:
            active = self.store.get_task(self._active_task_id)
            if not active or active['status'] not in TERMINAL:
                raise ValueError('另一个任务正在使用手机')
        context = copy.deepcopy(task['context'])
        side = context['runtime']['side']
        if choice not in {'picture_offers', 'picture_cart', 'finish'}:
            guide.pop('analysis_ref', None)
            if choice in {'refresh', 'read_cart', 'detail'}:
                guide.pop('image_note', None)
        if choice == 'compare':
            if side != 'SOURCE':
                raise ValueError('已完成另一平台')
            side = 'TARGET'
            guide = {
                'step': 'search',
                'query': guide.get('title') or guide['query'],
                'platform': context['target_platform'],
                'dispatches': [],
            }
        elif choice == 'recover':
            guide['step'] = guide.pop('resume_step', 'pick')
        else:
            guide['step'] = choice
        guide.pop('result_actions', None)
        guide['command_id'] = payload['handoff_id']
        guide['message'] = '已收到，正在读取' if choice != 'compare' else '准备另一平台的站内搜索'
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
            data={'choice': choice, 'handoff_id': payload['handoff_id']},
        )
        self._condition.notify_all()
        return updated

    def _guide_read(self, task_id, context, generation, picture=False, expected=None):
        self._check(task_id, generation)
        guide = context['guided']
        observation = self.device.observe(
            task_id,
            context['runtime']['serial'],
            surface=guide['step'],
            guided=guide['platform'],
            picture=picture,
            expected=expected,
        )
        self._check(task_id, generation)
        if not observation.get('ok') or not (observation.get('native_state') or {}).get('screenReady'):
            if picture:
                return None
            self._guide_block(task_id, context, generation, '当前无法读取，请亮屏解锁并回到本次购物 App。')
        if pages.page(observation) == 'PROTECTED' or observation['native_state'].get('protectedShop'):
            self._guide_block(task_id, context, generation, '登录、验证或操作受限：已停止读取和点击，请自行处理后恢复。')
        return observation

    def _guide_block(self, task_id, context, generation, message):
        guide = context['guided']
        step = guide['step']
        if step == 'search':
            # The shopping overlay is unavailable on the lock screen or in another app.
            # The task page can resume this AI-owned step without issuing a selection invitation.
            raise RuntimeError(message + ' 处理后可在 DealPilot 任务中点「从中断处重试」。')
        guide['resume_step'] = (
            'read_cart'
            if step in {'open_cart', 'read_cart', 'refresh', 'picture_cart'}
            else 'read_offers'
            if step in {'read_offers', 'picture_offers'}
            else 'detail' if step == 'detail' else 'pick'
        )
        self._guide_wait(task_id, context, generation, 'blocked', '已停止操作', message, ['recover', 'finish'])

    def _guide_action(self, task_id, context, generation, observation, action):
        if not action:
            return False
        guide = context['guided']
        intent = action.get('native_intent') or action['type']
        if intent in guide['dispatches']:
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
        guide['dispatches'].append(intent)
        self._save(task_id, context, generation)
        request = {
            **action,
            'guided': True,
            'platform': guide['platform'],
            'request_id': task_id + ':' + context['runtime']['side'] + ':' + intent + (':%d' % attempt if attempt > 1 else ''),
        }
        result = self.device.execute(task_id, context['runtime']['serial'], request, observation)
        self.store.event(
            task_id,
            'GUIDED_ACTION',
            message=action.get('target_text') or intent,
            data={
                'intent': intent,
                'source': observation['observation_id'],
                'sent': bool(result.get('sent')),
                'accepted': bool(result.get('ok')),
                'error': result.get('error'),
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
        guide.update(step='demand', message='千问正在联网核实购买需求，豆包将整理站内搜索词。')
        self._save(task_id, context, generation, phase='DEMAND')
        link = submitted_product_link(data)
        temporal = _needs_current_product(data.get('text', ''))
        today = date.today().isoformat()
        try:
            answer = self._call('demand', task_id, generation, {
                'subtask': 'prepare_platform_search', 'web_search': True,
                'current_date': today, 'temporal_requirement': temporal,
            }, data.get('images') or [])
        except RuntimeError as error:
            self._check(task_id, generation)
            if getattr(error, 'error_kind', None) == 'research_configuration':
                raise RuntimeError('请在模型设置中保存千问联网检索配置，再从需求理解处恢复。') from error
            raise RuntimeError('联网理解需求未完成，尚未开始站内搜索。' + str(error)) from error
        demand = answer['data']
        query = ' '.join((demand.get('search_query') or '').split())
        selected = data.get('source_platform')
        platform = selected if selected in PLATFORM_PACKAGES else (
            link[1] if link else demand.get('source_platform'))
        if platform not in PLATFORM_PACKAGES:
            platform = 'JD' if '京东' in data.get('text', '') else 'TAOBAO_FAMILY'
        url = link[0] if link and link[1] == platform else None
        if re.search(r'https?://', query, re.I) or len(query) > 120:
            query = ''
        if not query and not url:
            raise RuntimeError('联网理解尚未形成可输入的商品搜索词，未打开购物 App。')
        sources = self.engine.research_sources(task_id)
        refs = set(answer.get('evidence_refs') or [])
        cited = [s for s in sources if s.get('url') in refs]
        if temporal and not url and not cited:
            raise RuntimeError('联网资料尚不能核实本次要求的最新款，未提交未经核实的搜索词。')
        context.update(demand=demand, source_platform=platform,
                       target_platform='JD' if platform == 'TAOBAO_FAMILY' else 'TAOBAO_FAMILY',
                       source_search_query=query, current_product_resolution={
                           'web_search': True, 'checked_as_of': today, 'sources': cited,
                           'temporal_requirement': temporal})
        guide.update(step='search', platform=platform, query=query, url=url,
                     message='AI 正在打开商品直链' if url else 'AI 正在站内搜索「%s」' % query)
        self._save(task_id, context, generation, phase='SEARCH', platform=platform)
        self.store.event(task_id, 'GUIDED_DEMAND_READY', role='demand', message=guide['message'],
                         data={'query': query, 'platform': platform, 'sources': cited})

    def _guide_search(self, task_id, context, generation):
        guide = context['guided']
        platform, query = guide['platform'], guide['query']
        shop = PLATFORM_PACKAGES[platform]
        observation = self._guide_read(task_id, context, generation)
        if observation['package'] not in {APP, *PLATFORM_PACKAGES['JD'], *PLATFORM_PACKAGES['TAOBAO_FAMILY']}:
            return self._guide_block(task_id, context, generation, '当前在其他应用，AI 已暂停打开购物平台。')
        if (observation['package'] == APP and guide['dispatches']
                and context['runtime'].get('restart_requires_observation')
                and 'RESUME_SHOP' not in guide['dispatches']):
            self._guide_action(task_id, context, generation, observation, {
                'type': 'open_app', 'native_intent': 'RESUME_SHOP', 'target_text': '恢复本次购物 App 的原页面'})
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
            if observation['package'] not in shop:
                break
            assessment = nav.assess(observation) or {}
            scope = pages.search_scope(observation, assessment)
            kind = pages.page(observation)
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
            proposal = (nav.operation(observation, assessment, {
                'navigation_intent': 'SEARCH', 'platform': platform, 'search_query': query,
            }, context) or {}).get('action')
            if not proposal and kind == 'SEARCH_RESULTS':
                proposal = pages.tap(pages.search_caption(observation), 'OPEN_SEARCH', '站内搜索栏')
            intent = (proposal or {}).get('native_intent')
            if intent not in SEARCH_INPUTS or intent in guide['dispatches']:
                break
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
        raise RuntimeError('AI 未能核实「%s」的站内搜索结果，已停在搜索阶段%s。' % (query, detail))

    def _guide_after(self, task_id, context, generation, ready):
        waits = (0.20, 0.45, 1.0, 1.8, 2.8) if context['guided']['step'] == 'search' else (0.30, 0.42, 0.42)
        for delay in waits:
            self._pause(task_id, delay)
            observation = self._guide_read(task_id, context, generation)
            if ready(observation):
                break
        return observation

    def _guide_detail(self, task_id, context, generation, observation):
        guide = context['guided']
        kind = pages.page(observation)
        if kind == 'PRODUCT_DETAIL':
            title = pages.detail_title(observation, guide['query'])
            if guide.get('title') and title and not pages.matches_title(guide['title'], title):
                return self._guide_add(task_id, context, generation, '当前显示其他商品，未合并它的优惠。请回到所选商品或新建任务。')
            guide['title'] = guide.get('title') or title
            guide['identity_ref'] = observation['observation_id']
        before = pages.offers(observation) if kind in {'PRODUCT_DETAIL', 'OFFER_PANEL'} else []
        message = ''
        if kind == 'PRODUCT_DETAIL' and guide['step'] == 'detail':
            node = pages.entry(observation)
            if self._guide_action(
                task_id, context, generation, observation, pages.tap(node, 'OPEN_DISCOUNT_PANEL', '查看优惠明细')
            ):
                observation = self._guide_after(
                    task_id, context, generation, lambda o: pages.page(o) == 'OFFER_PANEL'
                )
                if pages.page(observation) != 'OFFER_PANEL':
                    message = '已点一次查看入口，未核实到展开的明细，不再点击。'
            else:
                message = '没有可安全打开的独立优惠入口。'
        if kind not in {'PRODUCT_DETAIL', 'OFFER_PANEL'}:
            message = '未读到明确的商品详情或优惠面板，未点击。'
        after = pages.offers(observation) if pages.page(observation) in {'PRODUCT_DETAIL', 'OFFER_PANEL'} else []
        existing = {o['text']: o for o in guide.get('offers', [])}
        for item in before + after:
            existing[item['text']] = item
        guide['offers'] = list(existing.values())[-24:]
        guide['offer_ref'] = observation['observation_id']
        self.store.event(
            task_id,
            'GUIDED_OFFERS_OBSERVED',
            message='记录可见优惠，不领取、不预扣',
            data={
                'observation_id': guide['offer_ref'],
                'source': 'android_accessibility',
                'page': pages.page(observation),
                'captured_at': observation.get('captured_at'),
                'offers': guide['offers'],
            },
        )
        self._guide_add(task_id, context, generation, message)

    def _guide_add(self, task_id, context, generation, message=''):
        guide = context['guided']
        lines = [item['text'] + '（' + item['state'] + '）' for item in guide.get('offers', [])[:4]]
        self._guide_wait(
            task_id,
            context,
            generation,
            'add',
            '请选规格、按需选优惠并加购',
            '\n'.join(filter(None, [message, *lines, '优惠只记录，未预扣。加购后可查看购物车。'])),
            ['open_cart', 'read_offers', 'picture_offers', 'read_cart', 'finish'],
        )

    def _guide_cart(self, task_id, context, generation, observation):
        guide = context['guided']
        if (
            pages.page(observation) != 'CART'
            and guide['step'] == 'open_cart'
            and pages.page(observation) in {'PRODUCT_DETAIL', 'HOME'}
        ):
            action = pages.tap(pages.cart_entry(observation), 'OPEN_CART', '打开购物车')
            if self._guide_action(task_id, context, generation, observation, action):
                observation = self._guide_after(task_id, context, generation, lambda o: pages.page(o) == 'CART')
        if pages.page(observation) != 'CART':
            self._guide_wait(
                task_id,
                context,
                generation,
                'cart_wait',
                '请打开购物车',
                '当前还看不到购物车。你可以自行进入后核价，或保留已有结果。',
                ['read_cart', 'picture_cart', 'finish'],
            )
        facts = pages.cart_facts(
            observation, guide.get('title'), self.store.get_task(task_id)['input'].get('quantity', 1)
        )
        self.store.event(
            task_id,
            'GUIDED_CART_OBSERVED',
            message='记录目标行、勾选范围与活动条件',
            data={
                'observation_id': observation['observation_id'],
                'source': 'android_accessibility',
                'captured_at': observation.get('captured_at'),
                'facts': facts,
            },
        )
        guide.update(
            cart=facts,
            cart_ref=observation['observation_id'],
            cart_signature=observation.get('native_state', {}).get('cartSignature', ''),
        )
        self._guide_finish(task_id, context, generation, pages.cart_note(facts))

    def _guide_finish(self, task_id, context, generation, note):
        guide = context['guided']
        side = context['runtime']['side'].lower()
        choices = ['refresh', 'picture_cart'] if guide.get('cart_ref') else []
        if (guide.get('cart') or {}).get('threshold'):
            choices.insert(0, 'follow')
        if side == 'source':
            choices.append('compare')
        guide.update(
            step='result', message=note, result_actions={'id': uuid.uuid4().hex, 'buttons': buttons(choices)}
        )
        reports = context.setdefault('platform_reports', {})
        reports[side] = {
            'platform': guide['platform'],
            'strategy': {'summary': note, 'steps': []},
            'cart': guide.get('cart'),
            'offers': guide.get('offers', []),
        }
        result = {'result_kind': 'GUIDED_SHOPPING', 'summary': note, 'platform_reports': copy.deepcopy(reports)}
        self._save(
            task_id,
            context,
            generation,
            status='COMPLETED',
            phase='DONE',
            result=result,
            manual_request=None,
            error=None,
        )
        self.store.event(
            task_id, 'GUIDED_RESULT', message=note, status='COMPLETED', data={'cart_ref': guide.get('cart_ref')}
        )
        self._owner('NONE', task_id)

    def _guide_picture(self, task_id, context, generation, observation):
        guide = context['guided']
        cart = guide['step'] == 'picture_cart'
        kind = pages.page(observation)
        if cart and kind in {'HOME', 'PRODUCT_DETAIL', 'OFFER_PANEL', 'SEARCH_INPUT', 'SEARCH_RESULTS'}:
            return self._guide_wait(
                task_id, context, generation, 'cart_wait', '当前不是购物车', '未截图。请进入购物车再核价。', ['read_cart', 'finish']
            )
        if not cart:
            actual_title = pages.detail_title(observation, guide['query']) if kind == 'PRODUCT_DETAIL' else None
            if kind in {'HOME', 'CART', 'SEARCH_INPUT', 'SEARCH_RESULTS'} or (
                actual_title and guide.get('title') and not pages.matches_title(guide['title'], actual_title)
            ):
                return self._guide_add(task_id, context, generation, '当前不是所选商品的优惠页，未截图。')
        stamp = picture_key(observation)
        seen = guide.setdefault('pictures', {})
        frame = None
        if stamp not in seen:
            seen[stamp] = None
            self._save(task_id, context, generation)
            frame = self._guide_read(
                task_id, context, generation, picture=True, expected=observation['native_state']
            )
            if frame:
                seen[stamp] = frame['observation_id']
                guide['analysis_ref'] = frame['observation_id']
                self._save(task_id, context, generation)
        note = '已收到这张图，后台分析中。' if frame else '已使用这一页的记录，不重复截图。' if seen[stamp] else '当前页未能安全截图，不自动重截。'
        try:
            if cart:
                if frame:
                    guide.update(
                        cart_ref=frame['observation_id'],
                        cart_signature=observation['native_state'].get('cartSignature', ''),
                    )
                return self._guide_finish(
                    task_id, context, generation, pages.cart_note(guide.get('cart') or {}) + '。' + note
                )
            self._guide_add(task_id, context, generation, note)
        finally:
            if frame:
                self._submit_background(
                    self._guide_analyze, task_id, guide['platform'], guide.get('title'), frame, cart
                )

    def _guide_analyze(self, task_id, platform, title, frame, cart):
        ref = frame['observation_id']

        def current():
            task = self.store.get_task(task_id) or {}
            guide = (task.get('context') or {}).get('guided') or {}
            return (
                not self._stopping.is_set()
                and task.get('status') not in {'CANCELLED', 'PAUSED', 'ERROR'}
                and guide.get('analysis_ref') == ref
            )

        try:
            answer = self.engine.call(
                'page_info',
                task_id,
                {
                    'subtask': 'CART_FACTS' if cart else 'READ_OFFERS',
                    'platform': platform,
                    'input_refs': [ref],
                    'product': {'title': title},
                    'expected_product': {'product_title': title},
                },
                images=[frame['screenshot_path']],
                cancelled=lambda: not current(),
            )
            data = answer.get('data') or {}
            page = data.get('page') or {}
            if page.get('platform') != platform or page.get('page_type') not in (
                {'CART'} if cart else {'OFFER_PANEL', 'PRODUCT_DETAIL'}
            ):
                raise ValueError('图片无法证明当前商品页面')
            if cart:
                facts = data.get('cart') or {}
                description = '、'.join(
                    v.get('value', '') for v in facts.get('configuration', []) if v.get('value')
                )
                note = (
                    (
                        '图中目标行：'
                        + str(facts['product_title'])
                        + '；规格：'
                        + (description or '待核')
                        + '；数量：'
                        + str(facts.get('quantity') or '待核')
                    )
                    if facts.get('target_found') and pages.matches_title(title, facts.get('product_title'))
                    else '图片无法唯一定位目标行，保留当前勾选范围。'
                )
                total = facts.get('total_minor')
                if type(total) is int and total >= 0:
                    extracted = self.text_reader.read(frame) or {}
                    lines = [
                        r.get('text', '')
                        for r in extracted.get('records', [])
                        if len(r.get('bounds', [])) == 4 and r['bounds'][1] >= frame['height'] * 0.65
                    ]
                    if (
                        any(pages.money_matches(line, total) for line in lines)
                        and facts.get('total_text')
                        and pages.money_matches(facts['total_text'], total)
                    ):
                        only = (
                            facts.get('target_found')
                            and pages.matches_title(title, facts.get('product_title'))
                            and facts.get('selected_target_only') is True
                            and facts.get('selected_count') == 1
                            and facts.get('quantity') == self.store.get_task(task_id)['input'].get('quantity', 1)
                        )
                        note += '；这张图的%s合计 %s 元' % ('目标单品' if only else '当前勾选范围', pages.yuan(total))
            else:
                offers = [
                    str(o['source_text'])[:180]
                    for o in (data.get('discount') or {}).get('offers', [])
                    if o.get('source_text')
                ]
                note = '；'.join(offers[:10]) or '图中未读到可核实的优惠条款。'
        except Exception:
            note = '这张图未能读清，已保留现有资料，不自动重截。'
        with self._condition:
            if not current():
                return
            task = self.store.get_task(task_id)
            context = task['context']
            context['guided']['image_note'] = note
            patch = {'context': context}
            if task.get('result'):
                side = context['runtime']['side'].lower()
                context['platform_reports'][side]['image_note'] = note
                patch['result'] = {**task['result'], 'platform_reports': context['platform_reports']}
            self.store.update_task(task_id, patch)
            self.store.event(task_id, 'GUIDED_IMAGE_READ', message=note, data={'observation_id': ref})

    def _run(self, task_id, generation):
        task = self.store.get_task(task_id)
        context = copy.deepcopy(task.get('context') or {})
        guide = context.get('guided')
        if not guide:
            return super()._run(task_id, generation)
        step = guide['step']
        runtime = context['runtime']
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
                ['read_cart', 'finish'],
            )
        if step == 'demand' or (step == 'search' and runtime['side'] == 'SOURCE' and not context.get('demand')):
            self._guide_demand(task_id, context, generation)
            step = guide['step']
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
        if observation['package'] not in PLATFORM_PACKAGES[guide['platform']]:
            return self._guide_block(task_id, context, generation, '页面已经切换。请回到本次购物 App 后再交接。')
        if step in {'picture_offers', 'picture_cart'}:
            return self._guide_picture(task_id, context, generation, observation)
        guide.pop('analysis_ref', None)
        if step in {'detail', 'read_offers'}:
            return self._guide_detail(task_id, context, generation, observation)
        if step in {'open_cart', 'read_cart', 'refresh'}:
            return self._guide_cart(task_id, context, generation, observation)
        raise ValueError('未识别的购物交接步骤：' + step)
