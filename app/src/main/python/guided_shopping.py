"""Mobile shopping handoffs. Each transition consumes one task-scoped invitation."""
import copy
import hashlib
import json
import re
import uuid
from datetime import date

from adb import PLATFORM_PACKAGES
from dealpilot_algorithm.recovery import submitted_product_link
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
STEPS = {
    'search': 1,
    'pick': 2,
    'detail': 3,
    'read_offers': 3,
    'picture_offers': 3,
    'add': 4,
    'open_cart': 5,
    'read_cart': 5,
    'cart_wait': 5,
    'picture_cart': 5,
    'refresh': 5,
    'result': 6,
    'finish': 6,
    'follow': 6,
    'cart_follow': 6,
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
        if task.get('manual_request') or not guide.get('platform'):
            return
        step = guide['step']
        if step in {'search', 'finish'} and not guide.get('dispatches'):
            return
        cart = step in {'read_cart', 'open_cart', 'refresh', 'picture_cart'}
        if cart:
            stage, choices = 'cart_wait', ['read_cart', 'finish']
        elif step in {'read_offers', 'picture_offers'}:
            stage, choices = 'add', ['open_cart', 'read_offers', 'picture_offers', 'finish']
        else:
            stage, choices = 'pick', ['detail', 'finish']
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
                            'guided': {'step': 'search', 'dispatches': []},
                            'runtime': {'stage': 'guided', 'side': 'SOURCE'},
                        }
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
        if pages.page(observation) == 'PROTECTED':
            self._guide_block(task_id, context, generation, '登录、验证或操作受限：已停止读取和点击，请自行处理后恢复。')
        return observation

    def _guide_block(self, task_id, context, generation, message):
        guide = context['guided']
        step = guide['step']
        guide['resume_step'] = (
            'read_cart'
            if step in {'open_cart', 'read_cart', 'refresh', 'picture_cart'}
            else 'read_offers'
            if step in {'read_offers', 'picture_offers'}
            else 'pick'
        )
        if step == 'search':
            guide['resume_step'] = 'search'
        self._guide_wait(task_id, context, generation, 'blocked', '已停止操作', message, ['recover', 'finish'])

    def _guide_action(self, task_id, context, generation, observation, action):
        if not action:
            return False
        guide = context['guided']
        intent = action.get('native_intent') or action['type']
        if intent in guide['dispatches']:
            return False
        self._check(task_id, generation)
        guide['dispatches'].append(intent)
        self._save(task_id, context, generation)
        request = {
            **action,
            'guided': True,
            'platform': guide['platform'],
            'request_id': task_id + ':' + context['runtime']['side'] + ':' + intent,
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
        return result.get('ok') is True

    def _pick(self, task_id, context, generation, message='请在购物 App 的结果页选商品。'):
        self._guide_wait(
            task_id,
            context,
            generation,
            'pick',
            '请直接在购物 App 里选商品',
            message + ' 打开想查的商品后点「我已进详情，查优惠」。选品期间不截图。',
            ['detail', 'finish'],
        )

    def _guide_search(self, task_id, context, generation):
        guide = context['guided']
        data = self.store.get_task(task_id)['input']
        if 'platform' not in guide:
            link = submitted_product_link(data)
            selected = data.get('source_platform', 'AUTO')
            platform = (
                selected
                if selected in PLATFORM_PACKAGES
                else (link[1] if link else 'JD' if '京东' in data.get('text', '') else 'TAOBAO_FAMILY')
            )
            query = str(data.get('text') or '').strip()
            if not link and (_needs_current_product(query) or '联网检索' in query):
                try:
                    research = self._call(
                        'demand',
                        task_id,
                        generation,
                        {
                            'subtask': 'propose_purchase_goals',
                            'web_search': True,
                            'current_date': date.today().isoformat(),
                            'temporal_requirement': True,
                        },
                        data.get('images') or [],
                    )['data']
                    options = research.get('product_options') or []
                    if len(options) == 1:
                        query = options[0].get('search_query') or query
                except RuntimeError:
                    self._check(task_id, generation)
                    self.store.event(task_id, 'GUIDED_SEARCH_PARTIAL', message='联网资料暂不可用，保留原词进行站内搜索。')
            elif not link and (data.get('images') or len(query) > 60 or re.search(r'帮我|我想|想买|能否推荐', query)):
                try:
                    extracted = self._call(
                        'demand',
                        task_id,
                        generation,
                        {'subtask': 'understand_this_task'},
                        data.get('images') or [],
                    )['data']
                    query = extracted.get('search_query') or query
                except RuntimeError:
                    self._check(task_id, generation)
            guide.update(
                platform=platform, query=query[:120], url=link[0] if link and link[1] == platform else None
            )
            context.update(
                source_platform=platform, target_platform='JD' if platform == 'TAOBAO_FAMILY' else 'TAOBAO_FAMILY'
            )
            self._save(task_id, context, generation, platform=platform, phase='SEARCH')
            if (data.get('url') and not guide['url']) or (link and link[1] != platform):
                return self._pick(task_id, context, generation, '链接与本次平台不符或不可用于查价。请手动进入目标商品。')
        platform = guide['platform']
        query = guide['query']
        observation = self._guide_read(task_id, context, generation)
        if observation['package'] not in (*PLATFORM_PACKAGES[platform], APP):
            return self._guide_block(task_id, context, generation, '本次购物 App 不在前台。请回到该 App 后恢复。')
        link = guide.get('url')
        kind = pages.page(observation)
        if link or observation['package'] == APP or kind not in {'HOME', 'SEARCH_INPUT', 'SEARCH_RESULTS'}:
            previous = picture_key(observation)
            action = (
                {'type': 'open_link', 'url': link, 'target_text': '打开用户提供的商品链接'}
                if link
                else {'type': 'open_app', 'search_home': True, 'target_text': '打开购物 App 站内搜索'}
            )
            if not self._guide_action(task_id, context, generation, observation, action):
                return self._pick(task_id, context, generation, '未能核实打开结果，请手动进入目标商品。')
            observation = self._guide_after(
                task_id,
                context,
                generation,
                lambda o: pages.page(o)
                in ({'PRODUCT_DETAIL', 'OFFER_PANEL'} if link else {'HOME', 'SEARCH_INPUT', 'SEARCH_RESULTS'})
                and (not link or previous != picture_key(o)),
            )
            if link:
                if (
                    observation['package'] in PLATFORM_PACKAGES[platform]
                    and pages.page(observation) == 'PRODUCT_DETAIL'
                    and picture_key(observation) != previous
                ):
                    guide['step'] = 'detail'
                    return self._guide_detail(task_id, context, generation, observation)
                return self._pick(task_id, context, generation, '链接没有打开可核实的商品详情。')
        if not query:
            return self._pick(task_id, context, generation, '没有可用的站内搜索词，请在平台内选品。')
        for _ in range(4):
            if observation['package'] not in PLATFORM_PACKAGES[platform]:
                break
            assessment = nav.assess(observation) or {}
            kind = pages.page(observation)
            caption = pages.search_caption(observation) if kind == 'SEARCH_RESULTS' else None
            visible = (
                (caption or {}).get('value')
                or (caption or {}).get('text', '').split('搜索栏内容')[0]
                or assessment.get('search_query')
            )
            if (
                kind == 'SEARCH_RESULTS'
                and nav.key(visible) == nav.key(query)
                and assessment.get('search_scope') != 'SHOP'
            ):
                return self._pick(task_id, context, generation, '站内搜索完成。')
            if kind not in {'HOME', 'SEARCH_INPUT', 'SEARCH_RESULTS'}:
                break
            if (
                kind == 'SEARCH_INPUT'
                and 'OPEN_SEARCH' in guide['dispatches']
                and assessment.get('search_scope') == 'UNKNOWN'
            ):
                assessment['search_scope'] = 'GLOBAL'
            proposal = (
                nav.operation(
                    observation,
                    assessment,
                    {'navigation_intent': 'SEARCH', 'platform': platform, 'search_query': query},
                    context,
                )
                or {}
            ).get('action') or {}
            if not proposal and caption and assessment.get('search_scope') not in {'SHOP', 'LOCAL_DELIVERY'}:
                proposal = pages.tap(caption, 'OPEN_SEARCH', '站内搜索栏')
            intent = proposal.get('native_intent')
            if intent not in {'OPEN_SEARCH', 'TYPE_SEARCH', 'SUBMIT_SEARCH'}:
                break
            if not self._guide_action(task_id, context, generation, observation, proposal):
                break

            def advanced(frame):
                if intent == 'TYPE_SEARCH':
                    return any(
                        t.get('editable') and nav.key(t.get('value')) == nav.key(query) for t in frame['targets']
                    )
                return pages.page(frame) == ('SEARCH_INPUT' if intent == 'OPEN_SEARCH' else 'SEARCH_RESULTS')

            observation = self._guide_after(task_id, context, generation, advanced)
        self._pick(task_id, context, generation, '未核实到本次搜索结果，请在 App 内搜索「%s」。' % query)

    def _guide_after(self, task_id, context, generation, ready):
        for index in range(3):
            self._pause(task_id, 0.30 if index == 0 else 0.42)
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
