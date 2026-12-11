"""PC five-role policy. Device execution and local perception belong to host."""
import copy
import hashlib
import json
import re

from .workflow import AlgorithmWorkflow, _attributes, CANDIDATE_LIMIT
from .recovery import MAX_ATTEMPTS


class FusedWorkflow(AlgorithmWorkflow):
    @property
    def fused(self):
        return getattr(self, 'execution_profile', 'legacy') == 'pc_fused_v1'

    def _search_ready(self, context, facts, recognized):
        if super()._search_ready(context, facts, recognized):
            return True
        facts = facts or {}
        query = ' '.join(str(facts.get('search_query') or '').split()).casefold()
        actual = ' '.join(str(recognized.get('search_query') or '').split()).casefold()
        shortened = actual.replace('…', '').replace('...', '').strip()
        dispatch = context.get('search_dispatch_proof') or {}
        return bool(context['runtime'].get('stage') == 'side_start' and query
                    and recognized.get('platform') == facts.get('platform')
                    and recognized.get('page_type') == 'SEARCH_RESULTS'
                    and recognized.get('search_scope') == 'GLOBAL' and recognized.get('page_loaded')
                    and dispatch.get('side') == context['runtime'].get('side')
                    and ' '.join(str(dispatch.get('query') or '').split()).casefold() == query
                    and self._same_page_surface(dispatch.get('observation') or {}, context.get('latest_observation') or {})
                    and (not shortened or len(shortened) >= 3 and shortened in query))

    def _candidate_handoff_ready(self, context, observation, response):
        """A business choice is distinct from a failed page read."""
        if response.get('status') != 'WAITING_USER' or response.get('conflicts'):
            return False
        data = response.get('data') or {}
        page = data.get('page') or {}
        side = context['runtime']['side'].lower()
        cards = data.get('candidates') or []
        return (self._page_matches(page, 'SEARCH_RESULTS', context.get(side + '_platform'))
                and page.get('search_scope') == 'GLOBAL' and 0 < len(cards) <= CANDIDATE_LIMIT
                and all(isinstance(card, dict) and card.get('title')
                        and type(card.get('x')) is int and type(card.get('y')) is int
                        and 0 <= card['x'] < observation.get('width', 0)
                        and 0 <= card['y'] < observation.get('height', 0) for card in cards))

    def _info(self, task_id, context, generation, observation, subtask, _popup_retry=False, **payload):
        side = context['runtime']['side'].lower()
        if subtask == 'READ_OFFERS':
            product = payload.get('product') or {}
            facts = {'subtask': subtask, 'product': {key: product.get(key) for key in ('product_title', 'shop')}}
        else:
            facts = {'subtask': subtask, 'demand': context.get('demand'),
                     'actual_source_selection': context.get('source_selection') if side == 'target' else None,
                     'expected_quantity': self._expected_cart_quantity(task_id), **payload}
        fingerprint = hashlib.sha256(json.dumps({'observation_id': observation.get('observation_id'),
            'side': side, 'facts': {k: v for k, v in facts.items() if k != 'purpose'},
            'notes': context.get('human_notes'), 'experiment': self.store.get_task(task_id).get('experiment')},
            sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        cache = context.setdefault('page_info_cache', {})
        if fingerprint in cache:
            self.store.event(task_id, 'PAGE_INFO_REUSED', role='page_info',
                             message='复用同一观察、要求和版本下的页面事实', data={'subtask': subtask, 'observation_id': observation.get('observation_id')})
            return copy.deepcopy(cache[fingerprint])
        response = self._call('page_info', task_id, generation, facts, [observation])
        if subtask == 'READ_OFFERS':
            # Panel navigation is known locally; the reader only supplies terms.
            response['data']['page'] = {'search_query': None, 'search_scope': 'UNKNOWN',
                'selected_product_visible': False, 'description': '', 'landmarks': [], **response['data']['page']}
            response['data']['discount'] = {'need_open_panel': False, 'panel_x': None, 'panel_y': None,
                'return_required': True, **response['data']['discount']}
        page = response['data']['page']
        self._record_page(task_id, context, generation, observation, page)
        if page.get('page_type') in {'LOGIN', 'VERIFICATION'}:
            self._human(task_id, context, generation, 'platform_verification', '请完成登录或平台验证',
                        '请在手机完成验证并返回当前商品，再点击继续。', context['runtime']['stage'])
        blocking = [o for o in page.get('overlays', []) if o.get('blocking')
                    and not (subtask == 'READ_OFFERS' and page.get('page_type') == 'OFFER_PANEL'
                             and o.get('type') in {'PANEL', 'OFFER_PANEL', 'DISCOUNT_PANEL', 'PROMOTION_PANEL'})]
        if (not _popup_retry and blocking
                and hasattr(self, '_settle_page_popups')):
            # A model-discovered ad joins the same local, current-target guard
            # as OCR/native ads; preserve the business stage and read the new frame.
            refreshed = self._settle_page_popups(task_id, context, generation, observation,
                                                preserve_offer_panel=subtask == 'READ_OFFERS')
            if refreshed.get('observation_id') != observation.get('observation_id'):
                result = self._info(task_id, context, generation, refreshed, subtask,
                                    _popup_retry=True, **payload)
                result['_read_observation'] = refreshed
                return result
        candidate_choice = subtask == 'CANDIDATES_SCORED' and self._candidate_handoff_ready(context, observation, response)
        cart_visibility_pending = (subtask == 'CART_FACTS' and response.get('status') == 'WAITING_USER'
            and not response.get('conflicts') and page.get('page_type') == 'CART'
            and page.get('platform') == context.get(side + '_platform')
            and (not page.get('page_loaded') or any(o.get('blocking') for o in page.get('overlays', []))))
        if response.get('status') not in {'SUCCESS', 'PARTIAL'} and not candidate_choice and not cart_visibility_pending:
            self._human(task_id, context, generation, 'platform_verification', '当前页面信息尚未读到',
                        response.get('summary') or '请确认手机画面后继续。已有进度保留。', context['runtime']['stage'])
        if candidate_choice:
            self.store.event(task_id, 'CANDIDATES_READY_FOR_USER', role='page_info',
                             message='商品信息已读取，等待用户确品；继续展示候选，不要求重复确认页面',
                             data={'available': len(response['data']['candidates']),
                                   'observation_id': observation.get('observation_id')})
        cache[fingerprint] = copy.deepcopy(response)
        while len(cache) > 12:
            cache.pop(next(iter(cache)))
        self._save(task_id, context, generation)
        return response

    def _need_page(self, task_id, context, generation, page, expected):
        platform = context[context['runtime']['side'].lower() + '_platform']
        if not self._page_matches(page, expected, platform):
            blocking = [o for o in page.get('overlays', []) if o.get('blocking')]
            if page.get('page_type') == expected and page.get('platform') == platform:
                title = '当前页面信息被遮挡' if blocking else '当前页面尚未加载完成'
                reason = '；'.join(str(o.get('description') or o.get('type')) for o in blocking)[:200]
                instructions = '已到目标页面，%s。请处理后继续。' % (reason or '需要读取的内容尚未加载')
            else:
                title = '当前目标页面尚未核实'
                instructions = '需要 %s，当前读取为 %s。请检查手机页面后继续。' % (expected, page.get('page_type'))
            self._human(task_id, context, generation, 'platform_verification', title, instructions, context['runtime']['stage'])

    def _drive(self, task_id, context, generation, goal, facts=None, max_steps=8, stop_at_page=None, initial_observation=None):
        if not self.fused:
            return super()._drive(task_id, context, generation, goal, facts, max_steps, stop_at_page, initial_observation)
        facts = facts or {}
        guidance = context.get('user_guidance') or {}
        if guidance.get('side') == context['runtime'].get('side') and guidance.get('stage') == context['runtime'].get('stage'):
            facts = {**facts, 'user_guidance': guidance}
            goal += '\n本次用户补充后的目标：' + str(guidance.get('next_goal') or '')
        else:
            guidance = {}
        serial = context['runtime']['serial']
        observation = initial_observation or self._capture(task_id, serial, goal, generation=generation)
        platform = facts.get('platform') or context.get(context['runtime']['side'].lower() + '_platform')
        expected = stop_at_page or ('SEARCH_RESULTS' if facts.get('navigation_intent') == 'SEARCH' else None)
        calls, signatures, window_calls, refreshes = 0, [], {}, 0
        first_sequence = context['runtime'].get('sent_action_sequence', 0)
        while True:
            self._check(task_id, generation)
            context['latest_observation'] = observation
            sent_steps = context['runtime'].get('sent_action_sequence', 0) - first_sequence
            if observation.get('package') and platform and not self._observation_platform(observation, platform):
                if sent_steps >= max_steps or refreshes >= MAX_ATTEMPTS:
                    self._human(task_id, context, generation, 'platform_verification', '局部导航已达到预算',
                                '已发送动作或未发送校验刷新达到各自上限。' + goal, context['runtime']['stage'])
                sequence = context['runtime'].get('sent_action_sequence', 0)
                observation = self._execute(task_id, context, generation,
                    {'type': 'open_app', 'platform': platform, 'target_text': '打开本次平台',
                     'expected_effect': 'The requested native shopping platform is visible'}, observation, goal,
                    defer_navigation_review=True)
                if context['runtime'].get('sent_action_sequence', 0) == sequence:
                    refreshes += 1
                continue
            page = self._fast_page(observation)
            if page:
                self._record_page(task_id, context, generation, observation, page)
            if page and page.get('page_type') in {'LOGIN', 'VERIFICATION'}:
                self._human(task_id, context, generation, 'platform_verification', '请完成登录或平台验证',
                            '请在手机完成验证，再明确点击继续。', context['runtime']['stage'])
            at_goal = page and expected and self._page_matches(page, expected, platform)
            if facts.get('exact_submitted_url'):
                at_goal = False  # Open the submitted link, even when an older detail is visible.
            if at_goal and facts.get('navigation_intent') == 'SEARCH':
                at_goal = self._search_ready(context, facts, page)
            if at_goal and facts.get('navigation_intent') == 'RETURN_RESULTS':
                at_goal = bool(page.get('search_query') and ' '.join(page['search_query'].split()).casefold()
                               == ' '.join(str(facts.get('search_query') or '').split()).casefold())
            if at_goal or (page and self._search_ready(context, facts, page)):
                self._record_page(task_id, context, generation, observation, page)
                return observation, page
            if sent_steps >= max_steps:
                self._human(task_id, context, generation, 'platform_verification', '局部导航已达到动作预算',
                            '本次实际发送的导航动作已达上限。' + goal, context['runtime']['stage'])
            if refreshes >= MAX_ATTEMPTS:
                self._human(task_id, context, generation, 'platform_verification', '目标局部校验尚未通过',
                            '本次校验已尝试 3 次，达到首次加 2 次重试的上限。请补充说明或截图后重新分析。' + goal, context['runtime']['stage'])
            if facts.get('exact_submitted_url'):
                operation = {'goal_reached': False, 'requires_user': False, 'action': {
                    'type': 'open_link', 'url': facts['exact_submitted_url'], 'platform': platform,
                    'target_text': '用户提供的商品链接', 'expected_effect': 'The submitted product detail is loaded'}}
            else:
                operation = None if guidance else self._local_operation(task_id, context, observation, page or {}, facts)
            if operation is None:
                fg, native = observation.get('foreground') or {}, observation.get('native_state') or {}
                window_key = (observation.get('package'), fg.get('window_id') or native.get('windowId')
                              or fg.get('activity') or (page or {}).get('page_type', 'UNKNOWN'))
                if calls >= MAX_ATTEMPTS or window_calls.get(window_key, 0) >= MAX_ATTEMPTS:
                    self._human(task_id, context, generation, 'platform_verification', '局部导航需要确认',
                                '已达到首次加 2 次重试的识别上限，仍无法确定安全动作。' + goal, context['runtime']['stage'])
                result = self._call('navigator', task_id, generation,
                    {'subtask': 'navigate_once', 'goal': goal, 'facts': facts, 'expected_page': expected,
                     'remaining_actions': max_steps - sent_steps, 'previous_action': signatures[-1:]}, [observation])
                calls += 1
                window_calls[window_key] = window_calls.get(window_key, 0) + 1
                operation = result['data']
                page = operation['page']
                self._record_page(task_id, context, generation, observation, page)
                local = None if guidance else self._local_operation(task_id, context, observation, page, facts)
                if local is not None:
                    operation = local
            if page and page.get('page_type') in {'LOGIN', 'VERIFICATION'}:
                self._human(task_id, context, generation, 'platform_verification', '请完成登录或平台验证',
                            '请在手机完成验证，再明确点击继续。', context['runtime']['stage'])
            if operation.get('requires_user'):
                self._human(task_id, context, generation, 'platform_verification', '当前页面需要确认',
                            operation.get('user_instruction') or goal, context['runtime']['stage'])
            if operation.get('goal_reached'):
                if expected:
                    self._need_page(task_id, context, generation, page or {}, expected)
                elif facts.get('navigation_intent') == 'SEARCH' and not self._search_ready(context, facts, page or {}):
                    self._human(task_id, context, generation, 'platform_verification', '搜索结果尚未确认', goal, context['runtime']['stage'])
                return observation, page or {}
            action = operation.get('action') or {}
            page = page or {}
            if action.get('type') in {None, 'none'}:
                self._human(task_id, context, generation, 'platform_verification', '局部导航已达到预算', goal, context['runtime']['stage'])
            if facts.get('navigation_intent') == 'OPEN_SELECTED' and action.get('type') == 'swipe':
                query = ' '.join(str(facts.get('search_query') or '').split()).casefold()
                actual = ' '.join(str((page or {}).get('search_query') or '').split()).casefold()
                if (not self._page_matches(page or {}, 'SEARCH_RESULTS', platform)
                        or (page or {}).get('search_scope') != 'GLOBAL' or not query or query != actual):
                    self._human(task_id, context, generation, 'platform_verification', '尚不能在当前页面定位商品',
                                '查找已选商品前，需要核实本次全站搜索列表；不会在详情或未知页面盲目滚动。', context['runtime']['stage'])
                # Locating a moved card does not open it. Ignore an erroneous
                # model-supplied OPEN intent as well as our own inference.
                action['native_intent'] = 'LOCATE_SELECTED_CANDIDATE'
            if not action.get('native_intent'):
                intent = facts.get('navigation_intent')
                inferred = {'OPEN_SELECTED': 'OPEN_SELECTED_CANDIDATE', 'OPEN_OFFERS': 'OPEN_DISCOUNT_PANEL',
                            'OPEN_CART': 'OPEN_CART', 'CLOSE_OFFERS': 'CLOSE_PANEL'}.get(intent)
                target = action.get('target_text') or ''
                if any(o.get('blocking') for o in page.get('overlays', [])) and re.search(r'关闭|跳过', target):
                    inferred = 'CLOSE_AD'
                elif intent == 'SEARCH':
                    inferred = ('CLOSE_AD' if any(o.get('blocking') for o in page.get('overlays', [])) and re.search(r'关闭|跳过', target) else
                                'OPEN_SEARCH' if page.get('page_type') == 'HOME' and re.search(r'搜索', target) else
                                'TYPE_SEARCH' if page.get('page_type') == 'SEARCH_INPUT' and action.get('type') == 'type_text' else
                                'SUBMIT_SEARCH' if page.get('page_type') == 'SEARCH_INPUT' and action.get('type') == 'tap'
                                and re.search(r'搜索', target) else None)
                if inferred:
                    action['native_intent'] = inferred
            signature = json.dumps({k: action.get(k) for k in ('type', 'native_intent', 'x', 'y', 'x2', 'y2', 'text')},
                                   sort_keys=True, ensure_ascii=False)
            if signature in signatures[-2:]:
                self._human(task_id, context, generation, 'platform_verification', '页面未取得可验证进展',
                            '已停止重复动作，请检查当前手机画面后继续。', context['runtime']['stage'])
            fresh = self._rebind_fused_action(task_id, context, generation, action, observation, page or {}, goal)
            if fresh is None:
                refreshes += 1
                observation = self.store.get_task(task_id)['context']['latest_observation']
                continue
            sequence = context['runtime'].get('sent_action_sequence', 0)
            if sequence - first_sequence >= max_steps:
                observation = fresh
                continue
            observation = self._execute(task_id, context, generation, action, fresh, goal,
                                        action_facts=facts, defer_navigation_review=True)
            if context['runtime'].get('sent_action_sequence', 0) == sequence:
                refreshes += 1
                continue
            signatures.append(signature)
            if action.get('native_intent') == 'LOCATE_SELECTED_CANDIDATE':
                self.store.event(task_id, 'CANDIDATE_LOCATION_SCROLL', role='runtime',
                                 message='仍在搜索列表定位已选商品，尚未打开详情',
                                 data={'observation_id': observation.get('observation_id'), 'sent': True})
            # The next business reader owns verification of these page changes.
            # No navigation result is claimed successful here.
            intent = action.get('native_intent')
            receiver = {'SUBMIT_SEARCH': 'SEARCH_RESULTS', 'OPEN_SELECTED_CANDIDATE': 'PRODUCT_DETAIL',
                        'OPEN_DISCOUNT_PANEL': 'OFFER_PANEL', 'OPEN_CART': 'CART'}.get(intent)
            if action.get('type') == 'tap' and (receiver == expected or (receiver == 'SEARCH_RESULTS' and facts.get('navigation_intent') == 'SEARCH')):
                return observation, {'page_type': 'UNKNOWN', 'verification_pending': receiver}
            if action.get('type') == 'open_link' and action.get('url') in {facts.get('native_search_url'), facts.get('exact_submitted_url')}:
                return observation, {'page_type': 'UNKNOWN', 'verification_pending': expected or 'PRODUCT_DETAIL'}

    def _candidate_frame(self, task_id, context, generation, observation, viewport, limit):
        if not self.fused:
            return self._call('product_extractor', task_id, generation,
                {'subtask': 'CANDIDATES', 'search_query': context.get(context['runtime']['side'].lower() + '_search_query'),
                 'requested_limit': limit, 'viewport_index': viewport}, [observation])
        response = self._info(task_id, context, generation, observation, 'CANDIDATES_SCORED',
            search_query=context.get(context['runtime']['side'].lower() + '_search_query'), requested_limit=limit, viewport_index=viewport)
        observation = response.get('_read_observation', observation)
        page = response['data']['page']
        self._need_page(task_id, context, generation, page, 'SEARCH_RESULTS')
        if page.get('search_scope') != 'GLOBAL':
            self._human(task_id, context, generation, 'platform_verification', '请确认全站搜索',
                        '当前结果尚不能确认来自全站搜索，请检查后继续。', 'collect_candidates')
        expected_query = ' '.join(str(context.get(context['runtime']['side'].lower() + '_search_query') or '').split()).casefold()
        actual_query = ' '.join(str(page.get('search_query') or '').split()).casefold()
        dispatch = context.get('search_dispatch_proof') or {}
        acknowledged = (dispatch.get('side') == context['runtime']['side']
                        and ' '.join(str(dispatch.get('query') or '').split()).casefold() == expected_query
                        and self._same_page_surface(dispatch.get('observation') or {}, observation))
        shortened = actual_query.replace('…', '').replace('...', '').strip()
        if expected_query and actual_query != expected_query and not (acknowledged and (not shortened or len(shortened) >= 3 and shortened in expected_query)):
            self._human(task_id, context, generation, 'platform_verification', '当前搜索词与任务不一致',
                        '当前结果未能对应本次搜索词，请检查后继续；不会使用其他搜索结果生成候选。', 'collect_candidates')
        return response

    def _rank_candidates(self, task_id, context, generation, candidates, observations):
        if not self.fused:
            return super()._rank_candidates(task_id, context, generation, candidates, observations)
        for card in candidates:
            score = card.get('score')
            card['score'] = max(0, min(100, score)) if type(score) is int else None
            card['reason'] = card.get('reason') or '信息不足，请人工确认'
            card['evidence_issues'] = card.get('issues') or []
        side = context['runtime']['side'].lower()
        context[side + '_candidate_review_mode'] = 'combined_facts_and_score_with_human_choice'
        options = sorted(enumerate(candidates), key=lambda item: (-(item[1]['score'] if item[1]['score'] is not None else -1), item[0]))
        self._human(task_id, context, generation, 'choose_candidate', '请选择要省钱的商品',
                    '已一次提取展示顺序前三候选并评分，请确认商品；实际规格和购物车报价将在后续核实。',
                    'open_candidate', [item[1] for item in options[:CANDIDATE_LIMIT]])

    def _read_detail(self, task_id, context, generation, observation, candidate, keep_offers=None):
        """Read identity and the offer entry. ``keep_offers`` re-verifies identity after
        the panel was closed while keeping the already recorded offer terms."""
        if not self.fused:
            return super()._read_detail(task_id, context, generation, observation, candidate)
        if hasattr(self, '_settle_page_popups'):
            observation = self._settle_page_popups(task_id, context, generation, observation)
        response = self._info(task_id, context, generation, observation, 'DETAIL_OFFER_ENTRY', chosen_candidate=candidate)
        observation = response.pop('_read_observation', observation)
        data, side = response['data'], context['runtime']['side'].lower()
        self._need_page(task_id, context, generation, data['page'], 'PRODUCT_DETAIL')
        details = data['details']
        discount = data['discount']
        sections = response.get('_section_findings') or {}
        identity_conflicts = (sections.get('identity') or response).get('conflicts') or []
        discount_response = {**response, **sections.get('discount', {})}
        if all(type(discount.get(k)) is int for k in ('panel_x', 'panel_y')):
            x, y = discount['panel_x'], discount['panel_y']
            if 0 <= x < observation['width'] and 0 <= y < observation['height']:
                data['page']['landmarks'] = [p for p in data['page'].get('landmarks', []) if p.get('label') != '优惠明细'] + [{'label': '优惠明细', 'x': x, 'y': y}]
                self._record_page(task_id, context, generation, observation, data['page'])
        identity_handoff = False
        if not details.get('identity_supported') or identity_conflicts:
            review = self._call('evidence_reviewer', task_id, generation,
                {'subtask': 'verify_opened_detail_identity', 'chosen_candidate': candidate,
                 'review_scope': 'Opened listing identity only; no SKU or cart total required.', 'extracted_details': details}, [observation])
            # Reading offers needs the selected listing, not a selected SKU or
            # a payable cart total. Unknown details remain unknown until later.
            identity_handoff = bool(review['data'].get('verdict') == 'CONFLICT'
                                    and review['data'].get('blocking') and review.get('conflicts')
                                    and not review['data'].get('target_identity_supported'))
            context[side + '_detail_review'] = review
            if not identity_handoff and review['data'].get('verdict') != 'SUPPORTED':
                self.store.event(task_id, 'DETAIL_IDENTITY_DEFERRED', role='runtime',
                    message='未发现打开错商品的明确证据；未选规格等缺项留待选规格和购物车核验',
                    data={'missing_fields': review.get('missing_fields') or [], 'observation_id': observation.get('observation_id')})
        else:
            context[side + '_detail_review'] = {'mode': 'combined_identity_check', 'data': {
                'target_identity_supported': True, 'blocking': False}, 'evidence_refs': response.get('evidence_refs', [])}
        context[side + '_detail'] = {**details, 'configuration': _attributes(details.get('configuration')),
            'observation_id': observation.get('observation_id'), 'screenshot_url': observation.get('screenshot_url')}
        if (keep_offers is None and not identity_handoff
                and discount_response.get('status') in {'SUCCESS', 'PARTIAL'} and not discount_response.get('conflicts')
                and discount.get('need_open_panel') is False and not discount.get('return_required')
                and not discount.get('offers') and not discount.get('cart_threshold_notes')):
            # Preserve the independent local handling of a readable detail with
            # no visible offer entry, after the GitHub identity checks succeed.
            discount.update(availability='NONE_VISIBLE',
                availability_note='当前详情可见区域未发现优惠入口或条款，继续人工规格加购；未展示优惠仍未知。',
                checked_observation_id=observation.get('observation_id'))
            self.store.event(task_id, 'DETAIL_NO_OFFERS_VISIBLE', role='page_info',
                message='当前详情未发现可见优惠，保留缺项并继续人工加购',
                data={'candidate_id': (candidate or {}).get('id'),
                      'observation_id': observation.get('observation_id'), 'availability': 'NONE_VISIBLE'})
        if keep_offers is None:
            context[side + '_detail_offers'] = {**discount_response, 'data': data['discount']}
            context[side + '_detail_offer_progress'] = {'stage': 'ENTRY_READ', 'candidate_id': (candidate or {}).get('id'),
                'entry_observation': observation, 'entry_observation_id': observation.get('observation_id')}
        else:
            context[side + '_detail_offers'] = keep_offers
        self._learn_info_regions(task_id, context, generation, observation, data)
        if identity_handoff:
            # Persist the read before handing off. A Continue that confirms
            # identity then resumes from ENTRY_READ instead of re-reading and
            # re-reviewing the same detail page (~50 s on device).
            context[side + '_detail_offer_progress'].update(
                identity_confirmation='PENDING_HUMAN', notes_before_handoff=len(context.get('human_notes') or []))
            self._save(task_id, context, generation)
            self._human(task_id, context, generation, 'platform_verification', '当前打开的商品与所选商品不符',
                        '当前画面存在明确商品身份冲突：' + '；'.join(review.get('conflicts') or []) + '。请回到所选商品后继续。', 'detail_offer')
        self._save(task_id, context, generation)
        return observation

    @staticmethod
    def _offer_read_usable(result):
        return (AlgorithmWorkflow._offer_read_usable(result)
                or (result.get('status') in {'SUCCESS', 'PARTIAL'} and not result.get('conflicts')
                    and (result.get('data') or {}).get('availability') == 'NONE_VISIBLE'))

    def _resolve_identity_handoff(self, task_id, context, generation, progress):
        """Apply the user's answer to a pending detail-identity handoff.

        Only an explicit Continue on this side (recorded as a human note after
        the handoff) confirms identity; anything else, such as a plain resume
        after a pause, discards the saved read so the detail is read again.
        """
        if progress.get('identity_confirmation') != 'PENDING_HUMAN':
            return progress
        side = context['runtime']['side']
        notes = (context.get('human_notes') or [])[progress.get('notes_before_handoff', 0):]
        confirmation = next((note for note in reversed(notes) if note.get('side') == side
                             and note.get('type') == 'platform_verification'), None)
        if confirmation is None:
            return {}
        review = context.get(side.lower() + '_detail_review') or {}
        context[side.lower() + '_detail_review'] = {**review, 'human_confirmation': {
            'at': confirmation.get('at'), 'note': confirmation.get('note'), 'implicit': bool(confirmation.get('implicit'))}}
        progress = {k: v for k, v in progress.items() if k not in {'identity_confirmation', 'notes_before_handoff'}}
        # The handoff may have lasted minutes; act on a fresh frame, keep the read.
        progress['resume_requires_capture'] = True
        self.store.event(task_id, 'DETAIL_IDENTITY_CONFIRMED', role='runtime',
                         message='用户已确认详情商品身份，复用已保存的详情与优惠入口，不重复读取和复核',
                         data={'implicit': bool(confirmation.get('implicit')), 'reused_observation_id': progress.get('entry_observation_id')})
        return progress

    def _detail_offer(self, task_id, context, generation):
        if not self.fused:
            return super()._detail_offer(task_id, context, generation)
        self._require_valid_source_quote(task_id, context, generation)
        side = context['runtime']['side'].lower()
        candidate = context.get(side + '_selected_candidate') or {}
        progress = context.get(side + '_detail_offer_progress') or {}
        if progress.get('candidate_id') != candidate.get('id'):
            progress = {}
        progress = self._resolve_identity_handoff(task_id, context, generation, progress)
        resume_capture = progress.pop('resume_requires_capture', False)
        context[side + '_detail_offer_progress'] = progress
        self._save(task_id, context, generation, phase='DETAIL_OFFER')
        if not progress.get('stage'):
            observation = self._capture(task_id, context['runtime']['serial'], 'detail_and_offers', generation=generation)
            observation = self._read_detail(task_id, context, generation, observation, candidate)
            progress = context[side + '_detail_offer_progress']
        promotion = context.get(side + '_detail_offers') or {}
        observation = None
        if progress.get('stage') == 'ENTRY_READ':
            if not self._offer_read_usable(promotion):
                # Existing handoffs may retain an old empty PARTIAL. Re-read
                # once instead of asking the user to continue the same cache.
                observation = self._capture(task_id, context['runtime']['serial'],
                                            'refresh_unresolved_detail_offers', generation=generation)
                observation = self._read_detail(task_id, context, generation, observation, candidate)
                progress = context[side + '_detail_offer_progress']
                promotion = context[side + '_detail_offers']
            if not self._offer_read_usable(promotion):
                self._human(task_id, context, generation, 'platform_verification', '优惠尚未读取完成',
                            '请亮屏并回到所选商品后继续。', 'detail_offer')
            observation = None if resume_capture else progress.get('entry_observation')
            if promotion['data'].get('need_open_panel'):
                progress['open_attempts'] = progress.get('open_attempts', 0) + 1
                self._save(task_id, context, generation)
                observation, opened_page = self._drive(task_id, context, generation,
                    'Open discount details below the product image. Record visible packets and coupons only; never claim, receive or open a packet, or enter paid membership.',
                    {'navigation_intent': 'OPEN_OFFERS', 'platform': context[side + '_platform'],
                     'discount_entry': promotion['data']}, max_steps=3, stop_at_page='OFFER_PANEL', initial_observation=observation)
                verified = self._page_matches(opened_page, 'OFFER_PANEL', context[side + '_platform'])
                progress.update(stage='PANEL_OBSERVED' if verified else 'PANEL_PENDING', panel_opened=verified)
                context[side + '_detail_offer_progress'] = progress
                self._save(task_id, context, generation)
            else:
                progress.update(stage='TERMS_SAVED', panel_opened=bool(promotion['data'].get('return_required')))
        if progress.get('stage') in {'PANEL_PENDING', 'PANEL_OBSERVED'}:
            observation = observation or self._capture(task_id, context['runtime']['serial'], 'resume_offer_panel', generation=generation)
            if hasattr(self, '_settle_page_popups'):
                observation = self._settle_page_popups(task_id, context, generation, observation, preserve_offer_panel=True)
            current_page = self._fast_page(observation) or {}
            if self._page_matches(current_page, 'PRODUCT_DETAIL', context[side + '_platform']):
                # A dispatch receipt is not an opened panel. Preserve the read,
                # rebind the current entry once, then stop an unchanged failure.
                if progress.get('open_attempts', 1) < 2:
                    progress['open_attempts'] = 2
                    self._save(task_id, context, generation)
                    observation, _ = self._drive(task_id, context, generation,
                        'Rebind the visible discount entry; the previous click did not open the panel.',
                        {'navigation_intent': 'OPEN_OFFERS', 'platform': context[side + '_platform'],
                         'discount_entry': promotion['data']}, max_steps=1, stop_at_page='OFFER_PANEL', initial_observation=observation)
                    current_page = self._fast_page(observation) or {}
                if self._page_matches(current_page, 'PRODUCT_DETAIL', context[side + '_platform']):
                    progress.update(stage='ENTRY_READ', panel_opened=False, entry_observation=observation)
                    progress['open_attempts'] = 0
                    self._save(task_id, context, generation)
                    self._human(task_id, context, generation, 'platform_verification', '优惠入口尚未打开',
                                '当前画面仍是商品详情，尚未确认优惠面板打开。已保留详情信息；请手动展开优惠后继续。', 'detail_offer')
            response = self._info(task_id, context, generation, observation, 'READ_OFFERS', product=context.get(side + '_detail'))
            observation = response.pop('_read_observation', observation)
            if self._page_matches(response['data']['page'], 'PRODUCT_DETAIL', context[side + '_platform']):
                progress.update(stage='ENTRY_READ', panel_opened=False, entry_observation=observation, open_attempts=0)
                self._save(task_id, context, generation)
                self._human(task_id, context, generation, 'platform_verification', '优惠面板尚未打开',
                            '当前截图仍是详情页，已保留详情信息并停止重复读取。请手动展开优惠后继续。', 'detail_offer')
            self._need_page(task_id, context, generation, response['data']['page'], 'OFFER_PANEL')
            progress.update(stage='PANEL_OBSERVED', panel_opened=True)
            promotion = {**response, 'data': response['data']['discount']}
            if not self._offer_read_usable(promotion):
                self._human(task_id, context, generation, 'platform_verification', '优惠尚未读取完成',
                            '请确认优惠面板内容可见后继续。', 'detail_offer')
            context[side + '_detail_offers'] = promotion
            progress.update(stage='TERMS_SAVED', panel_opened=True)
        if progress.get('stage') == 'TERMS_SAVED':
            self.store.event(task_id, 'DETAIL_OFFERS_RECORDED', role='page_info', message='当前可见优惠条款已读取，领取及是否计入合计仍需单独核实')
        context[side + '_detail_offer_progress'] = progress
        self._save(task_id, context, generation)
        if progress.get('panel_opened') and progress.get('stage') not in {'DETAIL_PAGE_RESTORED', 'VERIFYING_DETAIL'}:
            progress['stage'] = 'CLOSING_PANEL'
            self._save(task_id, context, generation)
            # Return is locally verified against product identity and the
            # detail footer. An unreadable panel never reaches this action.
            observation, page = self._drive(task_id, context, generation,
                'Close the recorded discount panel and return to the exact same product detail.',
                {'navigation_intent': 'CLOSE_OFFERS', 'platform': context[side + '_platform']},
                max_steps=2, stop_at_page='PRODUCT_DETAIL', initial_observation=observation)
            self._need_page(task_id, context, generation, page, 'PRODUCT_DETAIL')
            if not self._same_detail_regions(context, observation):
                observation = self._read_detail(task_id, context, generation, observation, candidate,
                                                keep_offers=copy.deepcopy(context[side + '_detail_offers']))
        else:
            observation = self._capture(task_id, context['runtime']['serial'], 'verify_detail_handoff', generation=generation)
            page = self._fast_page(observation)
            if not page or not self._same_detail_regions(context, observation):
                observation = self._read_detail(task_id, context, generation, observation, candidate,
                                                keep_offers=copy.deepcopy(context[side + '_detail_offers']))
        progress['stage'] = 'DETAIL_PAGE_RESTORED'
        context[side + '_detail_offer_progress'] = progress
        self._save(task_id, context, generation)
        offer_note = ('当前详情未发现可见优惠。' if promotion.get('data', {}).get('availability') == 'NONE_VISIBLE'
                      else '已读取当前可见优惠条款并返回详情，已读不代表已领取或已生效。')
        self._human(task_id, context, generation, 'select_spec_and_add', '请在手机上选择实际规格并加购',
                    offer_note + '请选择实际规格和数量（本次期望数量 %s）并加入购物车，完成后点击继续。请勿结算。' % self._expected_cart_quantity(task_id), 'cart')

    def _extract_cart(self, task_id, context, generation, observation, purpose):
        if not self.fused:
            return super()._extract_cart(task_id, context, generation, observation, purpose)
        side = context['runtime']['side'].lower()
        if hasattr(self, '_settle_page_popups'):
            observation = self._settle_page_popups(task_id, context, generation, observation)
        if hasattr(self, '_prepare_cart_observation'):
            observation = self._prepare_cart_observation(task_id, context, generation, observation)
        for attempt in range(2):
            response = self._info(task_id, context, generation, observation, 'CART_FACTS', purpose=purpose,
                expected_product=context.get(side + '_detail'), selected_candidate=context.get(side + '_selected_candidate'))
            observation = response.pop('_read_observation', observation)
            page = response['data']['page']
            if (attempt == 0 and not response.get('conflicts') and page.get('page_type') == 'CART'
                    and page.get('platform') == context.get(side + '_platform')
                    and (not page.get('page_loaded') or any(o.get('blocking') for o in page.get('overlays', [])))
                    and hasattr(self, '_refresh_cart_observation')):
                self.store.event(task_id, 'CART_FACTS_REFRESH', role='runtime',
                                 message='旧帧的购物车信息被遮挡或未加载，改用新图读取，保留独立复核',
                                 data={'observation_id': observation.get('observation_id'), 'attempt': 1})
                observation = self._refresh_cart_observation(task_id, context, generation)
                continue
            self._need_page(task_id, context, generation, page, 'CART')
            self._remember_cart_checkbox(task_id, context, generation, observation, page, response['data']['cart'])
            return observation, response, response['data']['cart']

    def _promotion_async(self, task_id, side, quote):
        if not self.fused:
            return super()._promotion_async(task_id, side, quote)
        self.store.event(task_id, 'PROMOTION_FACTS_REUSED', role='page_info',
                         message='复用本次购物车读取的价格条件，不再后台重复上传同图',
                         data={'side': side, 'conditions': quote.get('conditions', [])})
