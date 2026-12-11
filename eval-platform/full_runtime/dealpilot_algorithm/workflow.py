"""Business workflow policies. Host supplies observation, calls and guarded execution."""
import copy
import concurrent.futures
from contextlib import nullcontext
import hashlib
import json
import re
import time
import uuid
from datetime import date
from urllib.parse import urlparse
from .offers import review_offers
from .quote_review import cart_review_feedback, cart_review_gate, cart_review_instructions
from .cart_selection import observed_selection
from .recovery import submitted_product_link

PLATFORMS = {"TAOBAO_FAMILY", "JD"}
CANDIDATE_LIMIT = 3

def _needs_current_product(text):
    return bool(re.search(r'最新|新款|新品|当季|现款|刚发布|刚上市|今年|本年度|这一代|最近发布|刚出|新出|上新|'
                          r'\d{4}\s*(?:年)?款|当前在售|在售|latest|newest|current\s+model', str(text), re.I))



def _attributes(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return {str(item["key"]): str(item["value"]) for item in value
                if isinstance(item, dict) and item.get("key") and item.get("value") is not None}
    return {}


class AlgorithmWorkflow:
    @staticmethod
    def _page_matches(assessment, expected, platform=None):
        if not assessment.get('page_loaded') or (platform and assessment.get('platform') != platform):
            return False
        aliases = {'OFFER_PANEL': {'OFFER_PANEL', 'DISCOUNT_PANEL', 'PROMOTION_PANEL'},
                   'SKU_PANEL': {'SKU_PANEL', 'SPEC_PANEL'}}
        overlays = assessment.get('overlays') or []
        types = {str(item.get('type', '')).upper() for item in overlays}
        if expected in aliases:
            return assessment.get('page_type') in aliases[expected] or bool(types & aliases[expected])
        panels = set().union(*aliases.values())
        return (assessment.get('page_type') == expected
                and not any(item.get('blocking') for item in overlays) and not types & panels)

    @staticmethod
    def _search_ready(context, facts, recognized):
        facts = facts or {}
        query = ' '.join(str(facts.get('search_query') or '').split()).casefold()
        actual = ' '.join(str(recognized.get('search_query') or '').split()).casefold()
        return (context['runtime'].get('stage') == 'side_start' and bool(query)
                and recognized.get('platform') == facts.get('platform')
                and recognized.get('page_type') == 'SEARCH_RESULTS'
                and recognized.get('search_scope') == 'GLOBAL'
                and recognized.get('page_loaded') and query == actual)

    def _drive(self, task_id, context, generation, goal, facts=None, max_steps=8, stop_at_page=None, initial_observation=None):
        serial = context["runtime"]["serial"]
        if (initial_observation and initial_observation.get('task_id') == task_id
                and initial_observation.get('serial') == serial):
            observation = self._fresh_for_action(task_id, context, generation, initial_observation, goal)
        else:
            observation = self._capture(task_id, serial, goal, generation=generation)
        context["latest_observation"] = observation
        platform = (facts or {}).get('platform')
        packages = {'JD': {'com.jingdong.app.mall'}, 'TAOBAO_FAMILY': {'com.taobao.taobao', 'com.tmall.wireless'}}
        if platform in packages and observation.get('package') and observation['package'] not in packages[platform]:
            observation = self._execute(task_id, context, generation,
                {'type': 'open_app', 'platform': platform, 'target_text': 'Open requested shopping platform',
                 'expected_effect': 'The requested native shopping platform is loaded'}, observation, goal)
        recognition = self._submit_background(self._recognize, task_id, generation, observation, goal)
        fast_start = self._fast_page(observation) if hasattr(self, '_fast_page') else None
        def local_action(frame, page):
            return (self._local_operation(task_id, context, frame, page, facts)
                    if hasattr(self, '_local_operation') else None)
        def at_goal(page):
            if not stop_at_page or not self._page_matches(page, stop_at_page, platform):
                return False
            if (facts or {}).get('navigation_intent') == 'RETURN_RESULTS':
                query = ' '.join(str(page.get('search_query') or '').split()).casefold()
                expected = ' '.join(str((facts or {}).get('search_query') or '').split()).casefold()
                return bool(expected) and query == expected and page.get('search_scope') not in {'SHOP', 'LOCAL_DELIVERY'}
            return True
        # Reaching a product detail ends navigation. Missing shop/SKU text is
        # an extraction concern and must never send the navigator into a shop.
        settled = False
        if stop_at_page or fast_start is not None:
            recognized = recognition.result()
            if local_action(observation, recognized) is None:
                observation, recognized = self._wait_loaded(task_id, context, generation, observation, recognized, goal)
            settled = True
            if at_goal(recognized):
                return observation, recognized
        native_intent = bool((observation.get('native_state') and (facts or {}).get('navigation_intent'))
                             or ((stop_at_page or fast_start is not None) and local_action(observation, recognized) is not None))
        plan = ({'decision': 'EXECUTE', 'goal': goal, 'source': 'local_stage_policy',
                 'navigation_intent': facts['navigation_intent']} if native_intent else self._call("planner", task_id, generation,
                          {"subtask": "local_stage_plan", "goal": goal, "facts": facts or {},
                           "current_page": None, "page_recognition_pending": True, "remaining_actions": max_steps,
                           "allowed_capabilities": ["SEARCH", "COLLECT_CANDIDATES", "OPEN_DETAIL", "DETAIL_OFFER", "READ_CART", "WAIT_USER", "FAIL"]},
                          [observation])["data"])
        if not settled:
            # Do not re-read the original (pre-wait) recognition after the
            # bounded load wait above; that would wait a second time.
            recognized = recognition.result()
            if local_action(observation, recognized) is None:
                observation, recognized = self._wait_loaded(task_id, context, generation, observation, recognized, goal)
        if self._search_ready(context, facts, recognized):
            return observation, recognized
        if plan.get("decision") in {"WAIT_USER", "FAIL"}:
            self._human(task_id, context, generation, "platform_verification", "当前页面需要处理",
                        plan.get("goal") or "请检查当前页面后继续", context["runtime"]["stage"])
        signatures = []
        for number in range(max_steps + 1):
            with self._navigation_budget(task_id) if hasattr(self, "_navigation_budget") else nullcontext():
                self._check(task_id, generation)
                if recognized.get("page_type") in {"LOGIN", "VERIFICATION"}:
                    self._human(task_id, context, generation, "platform_verification", "请完成登录或平台验证",
                                "请在手机上完成验证并回到购物页面，然后明确点击继续。", context["runtime"]["stage"])
                old_id = observation.get("observation_id")
                observation = self._fresh_for_action(task_id, context, generation, observation, goal)
                if observation.get("observation_id") != old_id:
                    recognized = self._recognize(task_id, generation, observation, goal)
                    if local_action(observation, recognized) is None:
                        observation, recognized = self._wait_loaded(task_id, context, generation, observation, recognized, goal)
                local_operation = local_action(observation, recognized)
                if not recognized.get('page_loaded') and local_operation is None:
                    self._human(task_id, context, generation, 'platform_verification', '页面加载尚未完成',
                                '已等待并重新观察两次，仍无法证实页面加载完成，进度已保留。', context['runtime']['stage'])
                if at_goal(recognized):
                    return observation, recognized
                if self._search_ready(context, facts, recognized):
                    return observation, recognized
                operation = ({'data': local_operation} if local_operation is not None else self._call("page_operator", task_id, generation,
                                       {"subtask": "one_safe_action", "goal": goal, "facts": facts or {},
                                        "plan": plan, "current_page": recognized, "action_index": number,
                                        "forbidden": ["select_sku", "add_to_cart", "checkout", "pay", "coupon", "membership", "trade_in"]},
                                       [observation]))
                data = operation["data"]
                if data.get("requires_user"):
                    self._human(task_id, context, generation, "platform_verification", "需要人工处理当前页面",
                                data.get("user_instruction") or operation.get("summary") or goal,
                                context["runtime"]["stage"])
                if data.get("goal_reached"):
                    if stop_at_page and not at_goal(recognized):
                        self._human(task_id, context, generation, 'platform_verification', '当前目标页尚未核实',
                                    '已保留当前画面，尚不能确认已到达目标页面或关闭指定面板。', context['runtime']['stage'])
                    return observation, recognized
                if number == max_steps or data.get("action", {}).get("type") in {None, "none"}:
                    self._human(task_id, context, generation, "platform_verification", "局部导航已达到预算",
                                "请在手机上完成此目标后继续：" + goal, context["runtime"]["stage"])
                action = data["action"]
                signature = json.dumps({key: action.get(key) for key in ("type", "x", "y", "x2", "y2", "text", "url", "target_text")}, sort_keys=True)
                if signatures[-2:].count(signature) >= 2:
                    self._human(task_id, context, generation, "platform_verification", "页面未取得可验证进展",
                                "连续相同动作已停止。请检查当前页面后继续。", context["runtime"]["stage"])
                signatures.append(signature)
                observation = self._execute(task_id, context, generation, action, observation, goal, action_facts=facts)
                recognized = self._recognize(task_id, generation, observation, goal)
        raise RuntimeError("Local navigation exhausted its budget")


    def _demand(self, task_id, context, generation):
        task = self.store.get_task(task_id)
        link = submitted_product_link(task['input'])
        if link:
            url, platform = link
            selected_platform = task['input'].get('source_platform', 'AUTO')
            if selected_platform not in {'AUTO', platform}:
                self._human(task_id, context, generation, 'clarify', '链接与所选平台不同',
                            '请使用与链接一致的平台创建任务，或提供当前平台的商品链接。', 'demand')
            self._start_understood_demand(task_id, context, generation, {
                'product_goal': '用户提供的商品链接', 'source_platform': platform, 'input_kind': 'LINK',
                'source_link': url, 'search_query': '', 'requirements': [task['input'].get('requirements') or ''],
                'requested_quantity': task['input'].get('quantity', 1), 'known_attributes': [], 'unknowns': [],
                'requires_clarification': False, 'clarification_question': None})
            context['source_link'] = url
            self.store.event(task_id, 'PRODUCT_LINK_ACCEPTED', role='runtime',
                             message='已识别商品链接，跳过购买目标和搜索候选，直接核对详情', data={'url': url, 'platform': platform})
            self._save(task_id, context, generation)
            return
        bundle = context.get('current_product_options') or {}
        confirmation = context.pop('current_product_confirmation', None) or {}
        if bundle and confirmation.get('research_id') == bundle.get('id'):
            selected = next((o for o in bundle.get('options', []) if o['id'] == confirmation.get('option_id')), None)
            if selected:
                context['current_product_resolution'] = selected['resolution']
                context['current_product_confirmed'] = {'research_id': bundle['id'], 'option_id': selected['id'], 'name': selected['name']}
                self.store.event(task_id, 'PRODUCT_GOAL_CONFIRMED', role='demand',
                                 message='用户已选定购买目标，开始站内搜索', data=context['current_product_confirmed'])
                return self._start_understood_demand(task_id, context, generation,
                    {**selected['demand'], 'interpretation_status': 'USER_CONFIRMED_INTENT'})
        if not getattr(self.engine, 'supports_goal_options', False):
            response = self._call('demand', task_id, generation,
                {'subtask': 'understand_this_task', 'human_clarifications': context.get('human_notes', [])}, task['input'].get('images', []))
            demand = response['data']
            if demand.get('requires_clarification'):
                self._human(task_id, context, generation, 'clarify', '请补充本次需求',
                            demand.get('clarification_question') or '请补充购买目标。', 'demand')
            return self._start_understood_demand(task_id, context, generation, demand)
        temporal = _needs_current_product(task['input'].get('text', ''))
        web = temporal and bool(getattr(self.engine, 'supports_web_research', False))
        needs_setup = getattr(self.engine, 'research_configuration_required', None)
        if web and callable(needs_setup) and needs_setup() is True:
            return self._search_configuration_handoff(task_id, context, generation)
        today = date.today().isoformat()
        facts = {'subtask': 'propose_purchase_goals', 'current_date': today,
                 'temporal_requirement': temporal, 'web_search': web,
                 'human_clarifications': context.get('human_notes', [])}
        network_failure = None
        try:
            response = self._call('demand', task_id, generation, facts,
                                  (task['input'].get('images', []) + context.get('demand_supplement_images', []))[-8:])
        except RuntimeError as error:
            if web and getattr(error, 'error_kind', None) == 'research_configuration':
                return self._search_configuration_handoff(task_id, context, generation)
            if not web or getattr(error, 'error_kind', None) != 'transport':
                raise
            self._check(task_id, generation)
            network_failure = str(error)[:240]
            # The same base model can still propose purchase directions. It
            # must label temporal facts unknown, rather than invent a latest SKU.
            response = self._call('demand', task_id, generation,
                {**facts, 'web_search': False, 'network_unavailable': True},
                (task['input'].get('images', []) + context.get('demand_supplement_images', []))[-8:])
            web = False
        actual_sources = getattr(self.engine, 'research_sources', lambda task_id: [])(task_id) if web else []
        by_url = {s.get('url'): s for s in actual_sources if isinstance(s, dict) and urlparse(s.get('url', '')).scheme == 'https'}
        options = []
        for item in (response['data'].get('product_options') or [])[:3]:
            if not item.get('name') or not item.get('search_query'):
                continue
            attributes = copy.deepcopy(item.get('attributes') or [])[:5]
            if any(o['name'] == item['name'] and o['attributes'] == attributes for o in options):
                continue
            sources = [by_url[ref] for ref in dict.fromkeys(item.get('evidence_refs') or []) if ref in by_url]
            unknowns = list(item.get('unknowns') or [])
            if temporal and not sources:
                unknowns = list(dict.fromkeys(unknowns + ['具体款式或最新状态尚无本次可核验来源支持']))
            resolution = {'name': item['name'], 'source': 'MODEL_INTERPRETATION', 'checked_as_of': today,
                          'temporal_requirement': temporal, 'sources': sources, 'unknowns': unknowns}
            demand = {'product_goal': item['name'], 'source_platform': response['data'].get('source_platform', 'UNKNOWN'),
                'input_kind': 'TEXT', 'source_link': task['input'].get('url'), 'search_query': item['search_query'],
                'requirements': [task['input'].get('text', '')], 'requested_quantity': task['input'].get('quantity', 1),
                'known_attributes': attributes, 'unknowns': unknowns, 'requires_clarification': False,
                'clarification_question': None, 'interpretation_status': 'USER_CHOICE_REQUIRED'}
            options.append({'id': uuid.uuid4().hex, 'name': item['name'], 'title': item['name'],
                'category': item.get('category') or '', 'attributes': attributes, 'checked_as_of': today,
                'search_query': item['search_query'], 'reason': item.get('reason') or '',
                'sources': sources, 'unknowns': unknowns, 'demand': demand, 'resolution': resolution})
        context['current_product_resolution'] = {'checked_as_of': today, 'options': len(options),
            'source': 'MODEL_INTERPRETATION', 'web_search': web, 'network_failure': network_failure}
        self.store.event(task_id, 'DEMAND_OPTIONS_READY', role='demand',
                         message='已整理购买目标选项，等待用户选择', data=context['current_product_resolution'])
        if options:
            bundle = {'id': uuid.uuid4().hex, 'options': options, 'unknowns': response['data'].get('unknowns') or []}
            context['current_product_options'] = bundle
            self._human(task_id, context, generation, 'choose_product_goal', '你想买的是哪一种？',
                        '我将你的需求理解为以下购买目标。选定后开始站内搜索，再展示真实商品供你确认。', 'demand',
                        [{k: v for k, v in o.items() if k not in {'demand', 'resolution'}} for o in options])
            return
        self._human(task_id, context, generation, 'clarify', '请补充购买目标',
                    response['data'].get('clarification_question') or '请说明你想买的商品或用途。', 'demand')

    def _search_configuration_handoff(self, task_id, context, generation):
        return self._human(task_id, context, generation, 'configure_search', '请配置豆包联网搜索',
            '本次需求需要联网核实。请在模型设置中保存有效的豆包火山联网搜索配置后继续。'
            '配置完成前保留原购买意图，不会用记忆推断最新款。', 'demand')

    def _start_understood_demand(self, task_id, context, generation, demand):
        task = self.store.get_task(task_id)
        context['demand'] = copy.deepcopy(demand)
        context['input_unknowns'] = demand.get('unknowns', [])
        source = task["input"].get("source_platform", "AUTO")
        if source not in PLATFORMS:
            source = demand.get("source_platform")
        if source not in PLATFORMS:
            source = "TAOBAO_FAMILY"
            context["source_platform_assumption"] = "来源平台未确定，默认先淘宝系，再京东；可取消并指定来源平台。"
        context["source_platform"] = source
        context["target_platform"] = "JD" if source == "TAOBAO_FAMILY" else "TAOBAO_FAMILY"
        source_link = demand.get("source_link")
        submitted = task["input"]
        if source_link and (source_link == submitted.get("url") or source_link in submitted.get("text", "")):
            context["source_link"] = source_link
        elif submitted.get("url"):
            context["source_link"] = submitted["url"]
        context["source_search_query"] = demand.get("search_query") or demand.get("product_goal") or submitted.get("text")
        if not context["source_search_query"] and not context.get("source_link"):
            self._human(task_id, context, generation, "clarify", "尚不能确定搜索内容", "请在备注中说明商品或提供链接，然后继续。", "demand")
        context["runtime"].update(stage="side_start", side="SOURCE")
        self._save(task_id, context, generation, phase="SEARCH", platform=source, side="SOURCE")


    @staticmethod
    def _target_search_query(selection):
        def clean(value):
            value = re.split(r'\.{3}|…', str(value or ''), maxsplit=1)[0]
            value = re.sub(r'【[^】]*】|双\s*(?:11|12)|11\.11|12\.12|618', ' ', value)
            return ' '.join(value.split()).strip(' /+，,')
        title = clean(selection.get('product_title'))
        attributes = _attributes(selection.get('configuration'))
        actual = ' '.join(clean(v) for v in attributes.values())
        base = title
        for model in re.findall(r'\[([^\[\]]{2,28})\]', actual):
            stem = re.split(r'\d|\s', model, maxsplit=1)[0]
            if stem and re.search(r'\d', model) and stem.casefold() in title.casefold():
                prefix = title[:title.casefold().find(stem.casefold())].strip(' /')
                base = ' '.join(v for v in (prefix, model) if v)
                break
        # Only actual cart configuration contributes CPU/memory/storage terms.
        core = re.findall(r'(?:R[3579]|i[3579]|Ultra\s*[3579])\s*[- ]?\s*[A-Z]?\d{3,5}[A-Z]{0,3}', actual, re.I)
        core += re.findall(r'(?<!\w)\d+(?:\.\d+)?\s*(?:TB|GB|G|T)(?![A-Za-z])', actual, re.I)
        core += [clean(v) for v in attributes.values() if 0 < len(clean(v)) <= 24]
        terms = [base]
        for term in core:
            term = ' '.join(term.split())
            if len(term.split()) > 1:
                present = re.sub(r'\s', '', ' '.join(terms)).casefold()
                term = ' '.join(part for part in term.split() if re.sub(r'\s', '', part).casefold() not in present)
            if not term:
                continue
            if re.sub(r'\s', '', term).casefold() not in re.sub(r'\s', '', ' '.join(terms)).casefold():
                terms.append(term)
        query = ' '.join(terms).strip()
        if len(query) > 64:
            query = ' '.join(query[:64].rsplit(' ', 1)[:-1]) or query[:32]
        return query

    def _side_start(self, task_id, context, generation):
        side = context["runtime"].get("side", "SOURCE").lower()
        self._require_valid_source_quote(task_id, context, generation)
        platform = context[side + "_platform"]
        self._save(task_id, context, generation, phase="SEARCH", platform=platform, side=side.upper())
        facts = {"platform": platform, "demand": context.get("demand"), 'navigation_intent': 'SEARCH',
                 "actual_source_selection": context.get("source_selection"), "search_scope": "GLOBAL"}
        if side == "source" and context.get("source_link"):
            facts["exact_submitted_url"] = context["source_link"]
            observation, _ = self._drive(task_id, context, generation,
                                         "Open the exact submitted product link in its native shopping app and reach its product detail. Do not select SKU or add anything.",
                                         {**facts, 'navigation_intent': 'OPEN_PRODUCT_LINK'}, stop_at_page='PRODUCT_DETAIL')
            context["runtime"]["stage"] = "detail_offer"
            self._read_detail(task_id, context, generation, observation, candidate=None)
            self._save(task_id, context, generation, phase="DETAIL")
        else:
            if side == "target":
                selection = context.get("source_selection") or {}
                query = self._target_search_query(selection)
                if not query:
                    self._human(task_id, context, generation, "clarify", "来源商品身份缺失",
                                "来源购物车没有可用的真实商品身份，不能用旧意向代替。请检查来源购物车后继续。", "cart")
                context["target_search_query"] = query
                self.store.event(task_id, 'TARGET_SEARCH_TERMS', role='runtime',
                                 message='从来源实际商品提取品牌、型号和核心配置用于搜索，完整规格保留用于复核',
                                 data={'query': query, 'source_selection_preserved': True})
            facts["search_query"] = context.get(side + "_search_query")
            search_url = self._native_search_url(platform, facts["search_query"])
            if search_url:
                facts["native_search_url"] = search_url
                facts["native_search_capability"] = "Use open_link with this exact validated native search URL when search is not yet complete. It encodes this task's exact search_query and requires no keyboard input. Verify loaded GLOBAL results and the visible query."
            self._drive(task_id, context, generation,
                        "Open this platform's native app and search the exact current search_query in GLOBAL search. Reach loaded product results; do not use shop or local-delivery search.", facts)
            context["runtime"]["stage"] = "collect_candidates"
            self._save(task_id, context, generation, phase="CANDIDATES")


    @staticmethod
    def _card_key(card):
        return json.dumps([card.get("title"), card.get("shop"), card.get("price_text"), card.get("visible_attributes", [])],
                          ensure_ascii=False, sort_keys=True)


    @classmethod
    def _overlap_indices(cls, previous, current, swipe):
        """Require unique cards and a shared spatial translation across frames.

        Equal product fields alone cannot distinguish separate listing cards.
        Ambiguous duplicates are therefore retained.
        """
        dy = ((swipe or {}).get("y2") or 0) - ((swipe or {}).get("y") or 0)
        if not dy:
            return set()
        old_keys = [cls._card_key(card) for card in previous]
        new_keys = [cls._card_key(card) for card in current]
        matches = []
        for index, card in enumerate(current):
            key = new_keys[index]
            if old_keys.count(key) != 1 or new_keys.count(key) != 1:
                continue
            prior = previous[old_keys.index(key)]
            if not all(isinstance(value, (int, float)) for value in (card.get("x"), card.get("y"), prior.get("x"), prior.get("y"))):
                continue
            delta = card["y"] - prior["y"]
            if abs(card["x"] - prior["x"]) <= 24 and delta * dy > 0 and abs(delta) >= 20:
                matches.append((index, delta))
        supported = set()
        for index, delta in matches:
            group = [(other, movement) for other, movement in matches if abs(movement - delta) <= 24]
            if len(group) >= 2:
                supported.update(other for other, _ in group)
        return supported


    def _collect_candidates(self, task_id, context, generation):
        side = context["runtime"]["side"].lower()
        analysis = context.get(side + '_candidate_analysis') or {}
        if analysis.get('collection_complete'):
            context[side + '_candidates'] = context[side + '_candidates'][:CANDIDATE_LIMIT]
            return self._rank_candidates(task_id, context, generation,
                                         context[side + '_candidates'], analysis['observations'])
        scan = context.get(side + "_candidate_scan") or {}
        started = time.monotonic() - scan.get("elapsed_ms", 0) / 1000
        candidates = copy.deepcopy(context.get(side + "_candidates", []))[:CANDIDATE_LIMIT] if scan else []
        observations = list(scan.get("observations", []))
        previous_cards = scan.get("previous_cards", [])
        previous_signature = scan.get("viewport_signature")
        last_swipe = scan.get("last_swipe")
        stopped = "viewport_budget"
        observation = self._capture(task_id, context["runtime"]["serial"], "candidate_collection", generation=generation)
        for viewport in range(scan.get("next_viewport", 0), 8):
            if time.monotonic() - started >= 600:
                stopped = "time_budget"
                break
            if getattr(self, 'fused', False) and hasattr(self, '_settle_page_popups'):
                observation = self._settle_page_popups(task_id, context, generation, observation)
            extracted = self._candidate_frame(task_id, context, generation, observation, viewport, CANDIDATE_LIMIT - len(candidates)) if hasattr(self, '_candidate_frame') else self._call("product_extractor", task_id, generation,
                                   {"subtask": "CANDIDATES", "search_query": context.get(side + "_search_query"),
                                    "requested_limit": CANDIDATE_LIMIT - len(candidates), "viewport_index": viewport}, [observation])
            observation = extracted.pop('_read_observation', observation)
            data = extracted["data"]
            signature = data.get("viewport_signature")
            if signature and signature == previous_signature:
                stopped = "unchanged_viewport"
                break
            observations.append(observation)
            raw_cards = [card for card in data.get("candidates", []) if isinstance(card, dict) and card.get("title")]
            overlaps = self._overlap_indices(previous_cards, raw_cards, last_swipe)
            for card_index, raw in enumerate(raw_cards):
                if not isinstance(raw, dict) or not raw.get("title"):
                    continue
                if card_index in overlaps:
                    continue
                card = copy.deepcopy(raw)
                card.update(id=uuid.uuid4().hex, source_card_id=raw.get("id"), viewport_index=viewport,
                            observation_id=observation.get("observation_id"), screenshot_url=observation.get("screenshot_url"),
                            screenshot_path=observation.get("screenshot_path"), attributes=_attributes(raw.get("visible_attributes")))
                card['location'] = {'viewport_index': viewport, 'observation_id': observation.get('observation_id'),
                                    'width': observation.get('width'), 'height': observation.get('height'),
                                    'x': raw.get('x'), 'y': raw.get('y'),
                                    'search_query': context.get(side + '_search_query')}
                candidates.append(card)
                if len(candidates) >= CANDIDATE_LIMIT:
                    break
            previous_cards, previous_signature = raw_cards, signature
            # Commit every extracted frame, including the frame reaching the limit,
            # before starting any fallible matching or review request.
            context[side + '_candidates'] = candidates
            context[side + '_candidate_scan'] = {'next_viewport': viewport + 1, 'observations': observations,
                'previous_cards': previous_cards, 'viewport_signature': previous_signature,
                'last_swipe': last_swipe, 'elapsed_ms': (time.monotonic() - started) * 1000}
            self._save(task_id, context, generation)
            self.store.event(task_id, 'CANDIDATE_PROGRESS', role='product_extractor',
                             message='已从真实画面采集 %s / %s 个候选' % (len(candidates), CANDIDATE_LIMIT),
                             data={'available': len(candidates), 'requested': CANDIDATE_LIMIT, 'viewport': viewport,
                                   'observation_id': observation.get('observation_id')})
            if len(candidates) >= CANDIDATE_LIMIT:
                stopped = "first_3_collected"
                break
            supplement = viewport == 0 and len(candidates) < CANDIDATE_LIMIT and (bool(raw_cards) or getattr(self, 'fused', False))
            if not data.get("has_more") and not supplement:
                stopped = "no_more_visible_results"
                break
            if viewport == 7 or time.monotonic() - started >= 600:
                stopped = "viewport_budget" if viewport == 7 else "time_budget"
                break
            if not raw_cards and not supplement:
                stopped = "scroll_unavailable"
                break
            if supplement:
                self.store.event(task_id, 'CANDIDATE_SUPPLEMENT_SCROLL', role='runtime',
                                 message='首屏不足3个真实候选，向下补查一屏',
                                 data={'available': len(candidates), 'requested': CANDIDATE_LIMIT, 'viewport': viewport})
            # Relative, bounded list scrolling needs no target selection.
            # The next extraction verifies movement/overlap from actual cards.
            last_swipe = {'type': 'swipe', 'x': observation['width'] // 2, 'x2': observation['width'] // 2,
                          'y': int(observation['height'] * .80), 'y2': int(observation['height'] * .38),
                          'duration_ms': 400, 'target_text': '商品结果列表滚动',
                          'expected_effect': '下一屏商品与重叠关系由新截图提取核实'}
            context[side + "_candidates"] = candidates
            context[side + "_candidate_scan"] = {"next_viewport": viewport + 1, "observations": observations,
                                                  "previous_cards": previous_cards, "viewport_signature": previous_signature,
                                                  "last_swipe": last_swipe, "elapsed_ms": (time.monotonic() - started) * 1000}
            self._save(task_id, context, generation)
            observation = self._execute(task_id, context, generation, last_swipe, observation,
                                        "Scroll product results one viewport", defer_candidate_review=True)
        context[side + "_candidates"] = candidates
        context[side + "_candidate_coverage"] = {"requested": CANDIDATE_LIMIT, "available": len(candidates), "viewports": len(observations),
                                                 "partial": len(candidates) < CANDIDATE_LIMIT, "stop_reason": stopped,
                                                 "duration_ms": round((time.monotonic() - started) * 1000, 3)}
        context.pop(side + "_candidate_scan", None)
        if not candidates:
            self._human(task_id, context, generation, "platform_verification", "当前没有提取到真实商品卡片",
                        "请检查搜索词或结果页面，调整手机后继续。不会生成替代候选。", "collect_candidates")
        context[side + '_candidate_analysis'] = {'collection_complete': True, 'observations': observations,
                                                 'results': {}}
        self._save(task_id, context, generation, phase='CANDIDATES')
        return self._rank_candidates(task_id, context, generation, candidates, observations)


    def _rank_candidates(self, task_id, context, generation, candidates, observations):
        side = context['runtime']['side'].lower()
        analysis = context[side + '_candidate_analysis']
        task = self.store.get_task(task_id)
        signature = hashlib.sha256(json.dumps({'candidates': candidates,
            'evidence': [item.get('observation_id') for item in observations],
            'demand': context.get('demand'), 'source_selection': context.get('source_selection'),
            'human_notes': context.get('human_notes'), 'task_input': task.get('input'),
            'experiment': (task.get('experiment') or {}).get('snapshot_sha256')},
            sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
        if analysis.get('signature') != signature:
            analysis.update(signature=signature, results={})
        results = analysis['results']
        requests = [
            ("product_matcher", {"subtask": "rank_candidates", "candidates": candidates, "demand": context.get("demand"),
                                  "actual_source_selection": context.get("source_selection")}),
            ("evidence_reviewer", {"subtask": "verify_candidate_facts", "candidates": candidates})]
        pending = {}
        for role, payload in requests:
            if role in results:
                self.store.event(task_id, 'CANDIDATE_ANALYSIS_REUSED', role=role,
                                 message='复用同一版本、候选和证据下已完成的分析')
            else:
                pending[self._submit_background(self._call, role, task_id, generation, payload, observations)] = role
        failure = None
        for future in concurrent.futures.as_completed(pending):
            try:
                result = future.result()
            except Exception as error:
                failure = failure or error
            else:
                results[pending[future]] = result
                self._save(task_id, context, generation)
        if failure:
            raise failure
        matched, reviewed = results['product_matcher'], results['evidence_reviewer']
        assessments = {item.get("candidate_id"): item for item in matched["data"].get("assessments", [])}
        issues = {item.get("candidate_id"): item.get("issues", []) for item in reviewed["data"].get("candidate_issues", [])}
        for card in candidates:
            assessment = assessments.get(card["id"], {})
            score = assessment.get("score")
            card["score"] = min(100, max(0, score)) if isinstance(score, (int, float)) and not isinstance(score, bool) else None
            card["reason"] = assessment.get("reason") or "匹配信息不足，需人工确认"
            card["match_type"] = assessment.get("match_type", "UNKNOWN")
            card["evidence_issues"] = issues.get(card["id"], [])
        ranked = sorted(enumerate(candidates), key=lambda item: (-(item[1]["score"] if item[1]["score"] is not None else -1), item[0]))
        options = [item[1] for item in ranked[:CANDIDATE_LIMIT]]
        context[side + "_candidate_review"] = reviewed
        self._human(task_id, context, generation, "choose_candidate", "请选择要省钱的商品",
                    "已采集搜索展示顺序的前 %d 个真实候选，并按相关性评分排序，请确认要省钱的商品。%s" %
                    (len(candidates), "本次不足 3 个，保留已有结果，停止原因：%s。" %
                     context.get(side + '_candidate_coverage', {}).get('stop_reason', 'unknown') if len(candidates) < CANDIDATE_LIMIT else ""),
                    "open_candidate", options)


    def _read_detail(self, task_id, context, generation, observation, candidate):
        side = context["runtime"]["side"].lower()
        extracted = self._call("product_extractor", task_id, generation,
                               {"subtask": "DETAIL", "chosen_candidate": candidate}, [observation])
        details = extracted["data"].get("details") or {}
        context[side + "_detail"] = {**details, "configuration": _attributes(details.get("configuration")),
                                     "observation_id": observation.get("observation_id"),
                                     "screenshot_url": observation.get("screenshot_url")}
        reviewed = self._call("evidence_reviewer", task_id, generation,
                              {"subtask": "verify_opened_detail_identity", "chosen_candidate": candidate,
                               'review_scope': 'Opened listing identity only. SKU, quantity and cart totals are later steps; their absence does not block this identity check. The latest explicit candidate choice supersedes older correction notes.',
                               "extracted_details": details, "exact_submitted_url": context.get("source_link") if side == "source" else None}, [observation])
        context[side + "_detail_review"] = reviewed
        if not reviewed["data"].get("target_identity_supported") or reviewed["data"].get("blocking"):
            self._human(task_id, context, generation, "platform_verification", "请确认打开的是所选商品",
                        "详情身份缺少独立支持。请在手机确认当前商品正确，确认后继续。", "detail_offer")


    @staticmethod
    def _candidate_location_hint(context, side, candidate):
        index = candidate.get('viewport_index')
        count = (context.get(side + '_candidate_coverage') or {}).get('viewports')
        valid = (type(index) is int and type(count) is int and 0 <= index < count)
        return {'candidate_viewport_index': index if valid else None,
                'last_collected_viewport_index': count - 1 if valid else None,
                'initial_scroll_direction': 'EARLIER_RESULTS' if valid and index < count - 1 else 'SEARCH_BOTH_DIRECTIONS',
                'historical_hint_only': True}

    def _open_candidate(self, task_id, context, generation):
        side = context["runtime"]["side"].lower()
        candidate = context.get(side + "_selected_candidate")
        if not candidate:
            raise RuntimeError("This task has no explicit candidate choice")
        # Collection ends on a later viewport than many user choices. Give the
        # navigator a bounded relocation goal, never old tap coordinates.
        navigation_candidate = {key: value for key, value in candidate.items()
                                if key not in {'x', 'y', 'x2', 'y2', 'location'}}
        location_hint = self._candidate_location_hint(context, side, candidate)
        self._save(task_id, context, generation, phase='DETAIL')
        # After a restart/resume the phone may have left the result list (for
        # example it is on the launcher). Return to the list first instead of
        # asking the navigator to find the card on an unrelated screen.
        if (not context['runtime'].get('candidate_return_pending') and hasattr(self, '_candidate_results_lost')
                and self._candidate_results_lost(task_id, context, generation)):
            context['runtime']['candidate_return_pending'] = True
            self._save(task_id, context, generation)
        if context['runtime'].get('candidate_return_pending'):
            self._drive(task_id, context, generation,
                'Return to the previously collected product search results for this exact search_query. Close panels and go back from detail or live activity. Keep the existing result list when available. Only if the app has lost that list after a restart and shows HOME or LAUNCHER, restore the exact search_query in GLOBAL search. Preserve the user-selected candidate; do not choose SKU or add anything.',
                {'platform': context[side + '_platform'], 'search_query': context.get(side + '_search_query'),
                 'navigation_intent': 'RETURN_RESULTS'}, max_steps=4, stop_at_page='SEARCH_RESULTS')
            context['runtime'].pop('candidate_return_pending', None)
            self._save(task_id, context, generation)
        observation = (self._open_recorded_candidate(task_id, context, generation, candidate)
                       if hasattr(self, '_open_recorded_candidate') and not (
                           (context.get('user_guidance') or {}).get('stage') == 'open_candidate'
                           and (context.get('user_guidance') or {}).get('side') == context['runtime'].get('side')) else None)
        if observation is None:
            observation, _ = self._drive(task_id, context, generation,
                                     "Open the explicitly chosen product card and STOP at its loaded product detail. If already on product detail, the navigation goal is reached. When the chosen card is offscreen in loaded search results, scroll the results within the remaining action budget to locate that exact card. Use candidate_location_hint.initial_scroll_direction for the initial search direction, then fresh visible evidence to decide subsequent scrolling. EARLIER_RESULTS means scroll toward the top (finger downward). If fresh visible evidence already establishes the top and the card is absent, search toward later results instead of following the historical direction. Missing a card in one viewport alone does not require human verification. The historical hint is not proof of the current list position or product identity. Tap only a currently visible card matching the chosen title, shop and distinguishing attributes; do not substitute another shop or similar product. Never enter its shop to verify identity; extraction and review happen after navigation. Do not replay saved coordinates, choose SKU, or add to cart.",
                                     {"chosen_candidate": navigation_candidate, "candidate_location_hint": location_hint, 'navigation_intent': 'OPEN_SELECTED',
                                      "search_query": context.get(side + "_search_query"),
                                      "platform": context[side + "_platform"]}, max_steps=10, stop_at_page='PRODUCT_DETAIL')
        context["runtime"]["stage"] = "detail_offer"
        self._read_detail(task_id, context, generation, observation, candidate)
        self._save(task_id, context, generation, phase="DETAIL")


    @staticmethod
    def _offer_read_usable(result):
        data = result.get('data') or {}
        return (result.get('status') in {'SUCCESS', 'PARTIAL'}
                and (result.get('status') == 'SUCCESS' or data.get('offers')
                     or data.get('cart_threshold_notes') or data.get('need_open_panel')))

    def _detail_offer(self, task_id, context, generation):
        side = context["runtime"]["side"].lower()
        self._require_valid_source_quote(task_id, context, generation)
        candidate = context.get(side + '_selected_candidate') or {}
        progress = context.get(side + '_detail_offer_progress') or {}
        if progress.get('candidate_id') != candidate.get('id'):
            progress = {'candidate_id': candidate.get('id')}
        context[side + '_detail_offer_progress'] = progress
        self._save(task_id, context, generation, phase='DETAIL_OFFER')
        promotion = context.get(side + '_detail_offers')
        observation = recognized = None
        recorded = progress.get('stage') in {'TERMS_SAVED', 'CLOSING_PANEL', 'DETAIL_PAGE_RESTORED'} and promotion
        if not recorded:
            observation = self._capture(task_id, context['runtime']['serial'], 'detail_offers', generation=generation)
            subtask = ('read_expanded_detail_offers' if progress.get('stage') == 'PANEL_OBSERVED'
                       else 'read_detail_discount_entry')
            recognition = (self._submit_background(self._recognize, task_id, generation, observation,
                           'Verify the current offer panel before returning to detail')
                           if subtask == 'read_expanded_detail_offers' else None)
            promotion = self._call('promotion', task_id, generation,
                                  {'subtask': subtask, 'product': context.get(side + '_detail')}, [observation])
            if not self._offer_read_usable(promotion):
                self._human(task_id, context, generation, 'platform_verification', '优惠尚未读取完成',
                            '当前画面没有可核实的优惠内容。请亮屏并回到所选商品后继续；已有记录已保留，当前不会执行关闭或返回动作。', 'detail_offer')
            progress.update(stage='ENTRY_READ', entry_result=promotion,
                            entry_observation_id=observation.get('observation_id'))
            context[side + '_detail_offers'] = promotion
            self._save(task_id, context, generation)
            if promotion['data'].get('need_open_panel'):
                observation, recognized = self._drive(task_id, context, generation,
                    'Open only the discount details entry below the main product image. Do not claim coupons, enter membership/payment/activities, select SKU, or add anything.',
                    {'product': context.get(side + '_detail'), 'discount_entry': promotion['data'],
                     'platform': context[side + '_platform'], 'navigation_intent': 'OPEN_OFFERS'},
                    max_steps=4, stop_at_page='OFFER_PANEL')
                progress.update(stage='PANEL_OBSERVED', panel_opened=True,
                                panel_observation_id=observation.get('observation_id'))
                self._save(task_id, context, generation)
                promotion = self._call('promotion', task_id, generation,
                    {'subtask': 'read_expanded_detail_offers', 'product': context.get(side + '_detail')}, [observation])
                if not self._offer_read_usable(promotion):
                    self._human(task_id, context, generation, 'platform_verification', '优惠尚未读取完成',
                                '优惠面板内容暂未读到。请亮屏并确认面板仍在所选商品上，再继续读取；当前不会执行关闭或返回动作。', 'detail_offer')
            if promotion['data'].get('return_required'):
                progress['panel_opened'] = True
            context[side + '_detail_offers'] = promotion
            progress.update(stage='TERMS_SAVED', terms_observation_id=observation.get('observation_id'))
            self._save(task_id, context, generation)
            self.store.event(task_id, 'DETAIL_OFFERS_RECORDED', role='promotion',
                             message='优惠条件已记录，下一步关闭面板返回原商品',
                             data={'candidate_id': candidate.get('id'), 'observation_id': observation.get('observation_id')})
            if recognition is not None:
                try:
                    recognized = recognition.result()
                except Exception as error:
                    self._check(task_id, generation)
                    self.store.event(task_id, 'OFFER_RETURN_RECOGNITION_PENDING', role='runtime',
                                     message='优惠记录已保留，关闭面板时重新核实画面', data={'error': str(error)})
        if (progress.get('panel_opened') or promotion['data'].get('return_required')) and progress.get('stage') != 'DETAIL_PAGE_RESTORED':
            progress['stage'] = 'CLOSING_PANEL'
            self._save(task_id, context, generation)
            observation, recognized = self._drive(task_id, context, generation,
                'Close the discount panel and return to the exact same product detail. Do not leave this product or choose SKU/add anything.',
                {'product': context.get(side + '_detail'), 'platform': context[side + '_platform'],
                 'navigation_intent': 'CLOSE_OFFERS'}, max_steps=4, stop_at_page='PRODUCT_DETAIL', initial_observation=observation)
        if observation is None or recognized is None:
            observation = self._capture(task_id, context['runtime']['serial'], 'verify_detail_before_human_add', generation=generation)
            recognized = self._recognize(task_id, generation, observation, 'Verify the exact same product detail before human SKU/add')
        if not self._page_matches(recognized, 'PRODUCT_DETAIL', context[side + '_platform']):
            self._human(task_id, context, generation, 'platform_verification', '请回到同一商品详情',
                        '优惠已记录，当前面板尚未关闭或商品详情尚未核实。进度已保留。', 'detail_offer')
        progress.update(stage='DETAIL_PAGE_RESTORED', restored_observation_id=observation.get('observation_id'))
        self._save(task_id, context, generation)
        self._read_detail(task_id, context, generation, observation, candidate or None)
        review = context[side + '_detail_review']['data']
        if not review.get('target_identity_supported') or review.get('blocking'):
            self._human(task_id, context, generation, 'platform_verification', '返回后的商品身份仍待核实',
                        '请确认当前详情与所选商品一致后继续；暂不交接规格选择与加购。', 'detail_offer')
        quantity = self._expected_cart_quantity(task_id)
        self._human(task_id, context, generation, 'select_spec_and_add', '请在手机上选择实际规格并加购',
                    '优惠已记录并返回商品详情。请亲自选择实际规格和数量（本次期望数量 %s），加入购物车；完成后点击继续。请勿结算。运行器在此期间不会操作手机。%s' %
                    (quantity, '目标平台应与已确认的来源实际规格、数量一致。' if side == 'target' else '实际选择将以随后购物车证据为准。'), 'cart')


    def _extract_cart(self, task_id, context, generation, observation, purpose):
        side = context["runtime"]["side"].lower()
        response = self._call("product_extractor", task_id, generation,
                             {"subtask": "CART", "purpose": purpose, "expected_product": context.get(side + "_detail"),
                              "human_target_confirmation": [note for note in context.get('human_notes', []) if note.get('side') == side.upper()],
                              "selected_candidate": context.get(side + '_selected_candidate'),
                              "identity_rule": 'Use explicit human SKU/row confirmation to match visible product/shop/configuration. target_found is identity only: quantity mismatch or unselected state does not make a matching row absent. Still read quantity/selection/total from this image; do not infer add time.',
                              "actual_source_selection": context.get("source_selection") if side == "target" else None}, [observation])
        return observation, response, response["data"].get("cart") or {}

    @staticmethod
    def _cart_quantity_authorization(context):
        side = context['runtime']['side']
        for note in reversed(context.get('human_notes', [])):
            if note.get('side') != side or note.get('implicit'):
                continue  # A bare Continue never authorizes a quantity change.
            if note.get('type') == 'select_spec_and_add':
                return None  # A later human add starts a new selection epoch.
            if note.get('type') != 'platform_verification':
                continue
            if re.search(r'(?:不要|禁止|别|勿|不允许|不能).{0,12}(?:改|调整).{0,8}数量', note.get('note', '')):
                return None
            match = re.search(r'(?:修改|调整|改)(?:一下)?\s*(?:商品)?数量\s*(?:为|成|到)\s*([1-9][0-9]?)', note.get('note', ''))
            if match:
                return {'quantity': int(match.group(1)), 'source': 'explicit_user_handoff_note',
                        'note_at': note.get('at'), 'scope': 'identified_target_cart_row_only'}
        return None


    def _expected_cart_quantity(self, task_id):
        quantity = self.store.get_task(task_id)['input'].get('quantity', 1)
        return quantity if type(quantity) is int and quantity > 0 else 1

    @staticmethod
    def _cart_quote_valid(quote, expected_quantity):
        quote = quote or {}
        review = quote.get('evidence') or {}
        gate = quote.get('review_gate')
        numbers = bool(type(quote.get('quantity')) is int and quote['quantity'] == expected_quantity
                       and type(quote.get('total_minor')) is int and quote['total_minor'] >= 0
                       and quote.get('selection_isolated')
                       and review.get('quantity_supported') and review.get('total_supported')
                       and review.get('selected_target_only'))
        if isinstance(gate, dict):
            # Quotes built since 0.5.23: only the facts the price depends on gate it.
            return bool(numbers and gate.get('passed') and gate.get('identity_source') in {'REVIEW', 'USER'})
        return bool(numbers and not review.get('blocking') and review.get('verdict') == 'SUPPORTED'
                    and review.get('target_identity_supported'))

    @staticmethod
    def _user_confirmed_cart_identity(context, side, cart):
        """An explicit Continue on this side's blocked quote review confirms the cart item.

        The user chose the specification and added it; after being shown the
        identity question they may confirm it. Numbers still need evidence. The
        confirmation stays with the same cart row through later review rounds.
        """
        draft = context.get(side + '_cart_quote_draft') or {}
        row = {'product_title': cart.get('product_title'), 'shop': cart.get('shop')}
        if draft.get('user_confirmed_row') == row:
            return True
        since = draft.get('notes_before_handoff')
        if type(since) is not int or not draft.get('identity_question') or draft.get('question_row') != row:
            return False
        return any(note.get('side') == side.upper() and note.get('type') == 'platform_verification'
                   for note in (context.get('human_notes') or [])[since:])

    def _require_valid_source_quote(self, task_id, context, generation):
        if context['runtime'].get('side') != 'TARGET':
            return
        if self._cart_quote_valid(context.get('source_quote'), self._expected_cart_quantity(task_id)):
            return
        self._quarantine_cart_quote(context, 'source', 'source_quote_not_eligible_for_target')
        context['runtime'].update(side='SOURCE', stage='cart', cart_step='open')
        self._save(task_id, context, generation, side='SOURCE', platform=context.get('source_platform'), phase='CART')
        self._human(task_id, context, generation, 'platform_verification', '来源报价需重新确认',
                    '来源数量或报价复核未满足本次要求，已停止目标平台流程。请回到来源平台购物车，核对目标商品数量后继续；旧报价保留在失败记录中。', 'cart')

    @staticmethod
    def _quarantine_cart_quote(context, side, reason):
        previous = context.pop(side + '_quote', None)
        if previous:
            context.setdefault('rejected_quote_history', []).append({'side': side.upper(), 'reason': reason, 'quote': previous})
        if side == 'source':
            context.pop('source_selection', None)
            dependent = context.pop('target_quote', None)
            if dependent:
                context.setdefault('rejected_quote_history', []).append({'side': 'TARGET', 'reason': 'source_quote_invalidated', 'quote': dependent})

    def _require_cart_quantity(self, task_id, context, generation, cart):
        expected = self._expected_cart_quantity(task_id)
        if type(cart.get('quantity')) is int and cart['quantity'] == expected:
            return
        side = context['runtime']['side'].lower()
        self._quarantine_cart_quote(context, side, 'quantity_mismatch')
        context['runtime']['cart_step'] = 'quantity_mismatch'
        context[side + '_cart_target'] = cart
        self.store.event(task_id, 'CART_QUANTITY_MISMATCH', role='runtime',
                         message='目标商品数量未符合任务要求，停止推进报价与平台切换',
                         data={'expected_quantity': expected, 'observed_quantity': cart.get('quantity'), 'side': side.upper()})
        self._human(task_id, context, generation, 'platform_verification', '购物车数量不一致',
                    '本次省钱要求 %s 件，当前目标行读取为 %s 件。请在手机上将该商品数量调整为 %s，再继续。结算按钮中的商品行数不代表件数；当前合计不会作为本次数量的报价。' %
                    (expected, cart.get('quantity') if cart.get('quantity') is not None else '未知', expected), 'cart')

    def _cart(self, task_id, context, generation):
        self._require_valid_source_quote(task_id, context, generation)
        side = context["runtime"]["side"].lower()
        state = context["runtime"]
        self._save(task_id, context, generation, phase="CART")
        cart = context.get(side + "_cart_target")
        observation = context.get('latest_observation')
        if state.get("cart_step", "open") in {'open', 'quantity_mismatch', 'quote_review'} or not cart:
            observation, cart = self._cart_locate_target(task_id, context, generation, observation)
        observation, cart = self._cart_restore_quantity(task_id, context, generation, observation, cart)
        self._require_cart_quantity(task_id, context, generation, cart)
        observation, cart = self._cart_isolate_target(task_id, context, generation, observation, cart)
        if observation is None:
            observation = self._capture(task_id, state['serial'], 'read_verified_target_cart', generation=generation)
        quote = self._cart_quote(task_id, context, generation, observation)
        context[side + "_quote"] = quote
        state.pop("cart_step", None)
        if side == "source":
            context["source_selection"] = {key: quote.get(key) for key in ("product_title", "shop", "configuration", "quantity", "screenshot_url")}
            if not quote.get("product_title"):
                self._finish(task_id, context, generation, self._result(context, None, None, "来源购物车缺少可确认的商品身份，保留真实已有报价，未开始目标平台搜索。"))
                return
        state['stage'] = 'platform_review'
        self._save(task_id, context, generation, phase='PLATFORM_REVIEW')
        # Snapshot-only promotion analysis cannot delay the next phone stage.
        self._promotion_async(task_id, side, quote)

    @staticmethod
    def _platform_report(context, side):
        quote = context[side + '_quote']
        terms = (context.get(side + '_detail_offers') or {}).get('data') or {}
        review = review_offers(terms, quote)
        amount = '¥%.2f' % (quote['total_minor'] / 100)
        steps = ['以仅勾选本次商品的购物车合计 %s 为当前报价，不重复扣减宣传优惠。' % amount]
        claims = [o.get('label') for o in review['offers'] if o.get('available') is not False
                  and o.get('state') == 'CLAIMABLE' and o.get('kind') not in {'MEMBER', 'PAYMENT', 'TRADE_IN', 'SUBSIDY'}]
        if claims:
            steps.append('仅记录可领取优惠：%s。不自动领取，当前报价不预扣。' % '、'.join(claims[:5]))
        if quote.get('conditional_price') or any(o.get('applied') != 'APPLIED'
                and o.get('kind') in {'MEMBER', 'PAYMENT', 'TRADE_IN', 'SUBSIDY'} for o in review['offers']):
            steps.append('国补、会员、支付或以旧换新价格需相应资格及页面证据，未兑现部分不计入当前报价。')
        unknowns = list(dict.fromkeys(terms.get('unknowns') or []))
        if unknowns:
            steps.append('待核实：' + '；'.join(unknowns[:3]))
        if (quote.get('review_gate') or {}).get('identity_source') == 'USER':
            steps.append('商品与规格由你在购物车中确认，截图未能独立核对全部规格。')
        if quote.get('unverified_details'):
            steps.append('购物车未显示、未计入报价判断的细节：' + '；'.join(quote['unverified_details'][:3]))
        return {'quote_id': quote['id'], 'platform': quote['platform'],
                'quote': {k: copy.deepcopy(v) for k, v in quote.items() if k != 'observation'},
                'offer_review': review, 'strategy': {'summary': '当前已核实购物车合计 %s，数量 %s。' % (amount, quote['quantity']),
                                                    'steps': steps}, 'unknowns': unknowns}

    def _platform_review(self, task_id, context, generation):
        side = context['runtime']['side'].lower()
        if not self._cart_quote_valid(context.get(side + '_quote'), self._expected_cart_quantity(task_id)):
            context['runtime'].update(stage='cart', cart_step='quote_review')
            self._human(task_id, context, generation, 'platform_verification', '本平台报价需重新核实',
                        '报价未满足商品、数量和合计复核条件，请核对购物车后继续。', 'cart')
        context.setdefault('platform_reports', {})[side] = self._platform_report(context, side)
        self._save(task_id, context, generation, phase='PLATFORM_REVIEW')
        self._human(task_id, context, generation, 'platform_quote_decision', '本平台核价完成，请选择下一步',
                    '报价、优惠条件与策略已输出。可以结束并保留当前结果，或由你决定继续其他平台。', 'platform_review')

    def _finish_platform(self, task_id, context, generation):
        sides = [side for side in ('source', 'target') if context.get(side + '_quote')]
        if not sides or any(not self._cart_quote_valid(context[side + '_quote'], self._expected_cart_quantity(task_id)) for side in sides):
            raise RuntimeError('Only verified platform quotes can be delivered')
        result = self._result(context, completed_sides=sides)
        result.update(result_kind='SINGLE_PLATFORM_QUOTE' if len(sides) == 1 else 'CART_QUOTES',
                      platform_reports=copy.deepcopy(context.get('platform_reports') or {}),
                      summary='已按你的选择结束，保留本平台核实报价与策略。' if len(sides) == 1 else '已记录各平台核实报价与策略。')
        self._finish(task_id, context, generation, result)

    def _cart_locate_target(self, task_id, context, generation, observation):
        """Reach the cart after the human add and identify the just-added row."""
        side, state = context["runtime"]["side"].lower(), context["runtime"]
        prepared = (self._prepare_cart_entry(task_id, context, generation)
                    if getattr(self, 'fused', False) and hasattr(self, '_prepare_cart_entry') else None)
        if prepared is not None:
            observation = prepared[0]
        if prepared is None or not prepared[1]:
            observation, _ = self._drive(task_id, context, generation,
                                     "After the explicit human add, reach this platform's shopping cart and locate the exact just-added product. Do not add, delete, change SKU/quantity, or checkout.",
                                     {"expected_product": context.get(side + "_detail"), "actual_source_selection": context.get("source_selection"), 'navigation_intent': 'OPEN_CART',
                                      "human_notes": context.get("human_notes", []), 'platform': context[side + '_platform']},
                                     max_steps=8, stop_at_page='CART', initial_observation=observation if prepared else None)
        observation, _, cart = self._extract_cart(task_id, context, generation, observation, "identify_just_added_target")
        if not cart.get("target_found"):
            self._human(task_id, context, generation, "platform_verification", "购物车目标行尚未确认",
                        "当前证据不足以确定目标行。请确认商品规格；数量不符与未勾选会单独处理，不代表未加购。", "cart")
        context[side + "_cart_target"] = cart
        selection = observed_selection(cart, observation)
        if selection:
            context[side + '_cart_selection'] = selection
        state["cart_step"] = "zero"
        self._save(task_id, context, generation)
        return observation, cart

    def _cart_restore_quantity(self, task_id, context, generation, observation, cart):
        """Apply only an explicit same-side user quantity authorization, then re-verify."""
        side = context["runtime"]["side"].lower()
        authorization = self._cart_quantity_authorization(context)
        if authorization and cart.get('quantity') != authorization['quantity']:
            # The exception is sourced only from a real, same-side user note.
            # Re-extract identity and quantity before advancing to selection.
            observation, _ = self._drive(task_id, context, generation,
                'Restore ONLY the identified target cart row quantity to the explicitly authorized quantity. Use its quantity editor, change only the count, and confirm. Keep SKU, other rows and selection unchanged; do not delete, add, claim offers or checkout.',
                {'target_cart_facts': cart, 'cart_quantity_authorization': authorization}, max_steps=5)
            observation, _, adjusted = self._extract_cart(task_id, context, generation, observation, 'verify_authorized_quantity_restore')
            if (not adjusted.get('target_found') or adjusted.get('quantity') != authorization['quantity']
                    or _attributes(adjusted.get('configuration')) != _attributes(cart.get('configuration'))
                    or adjusted.get('product_title') != cart.get('product_title') or adjusted.get('shop') != cart.get('shop')):
                self._human(task_id, context, generation, 'platform_verification', '数量调整尚未核实',
                            '已重新观察，尚不能确认同一商品数量已恢复。进度已保留，不重复发送调整。', 'cart')
            cart = adjusted
            context[side + '_cart_target'] = cart
            self.store.event(task_id, 'CART_QUANTITY_VERIFIED', role='product_extractor',
                             message='已按明确用户授权恢复目标商品数量',
                             data={'quantity': cart['quantity'], 'authorization': authorization,
                                   'observation_id': observation.get('observation_id')})
            self._save(task_id, context, generation)
        return observation, cart

    def _cart_isolate_target(self, task_id, context, generation, observation, cart):
        """Zero selection, then select only the target row. Never infer isolation from a total."""
        side, state = context["runtime"]["side"].lower(), context["runtime"]
        # Explicit zero -> only-target sequence. Never infer isolation from a total alone.
        if state.get("cart_step") == "zero":
            if cart.get('selected_target_only') and cart.get('selected_count') == 1:
                state['cart_step'] = 'read'
            elif cart.get('selected_count') == 0:
                zero_cart = cart
            else:
                cleared = (self._clear_cart_selection(task_id, context, generation, observation, cart)
                           if hasattr(self, '_clear_cart_selection') else None)
                if cleared is not None:
                    observation, zero_cart = cleared
                else:
                    observation, _ = self._drive(task_id, context, generation,
                                         "Deselect all shopping-cart rows so exactly ZERO items are selected. Do not delete, modify, add, or checkout. If already zero, make no action.",
                                         {"target_cart_facts": cart}, max_steps=2)
                    observation, _, zero_cart = self._extract_cart(task_id, context, generation, observation, "verify_zero_selected_rows")
            if state.get('cart_step') != 'read' and zero_cart.get("selected_count") != 0:
                self._human(task_id, context, generation, "platform_verification", "尚不能证实已清空勾选",
                            "请在购物车取消全部商品勾选，然后继续；商品不会被删除。", "cart")
            if state.get('cart_step') != 'read':
                if zero_cart.get('target_found'):
                    cart = zero_cart
                    context[side + '_cart_target'] = cart
                    self._require_cart_quantity(task_id, context, generation, cart)
                state["cart_step"] = "select"
            self._save(task_id, context, generation)
        if state.get('cart_step') != 'read':
            selected = (self._select_recorded_cart_target(task_id, context, generation, cart)
                        if hasattr(self, '_select_recorded_cart_target') else None)
            if selected is not None and selected[1]:
                observation = selected[0]
                state['cart_step'] = 'read'  # Await facts; no isolation claim from the tap receipt.
                self._save(task_id, context, generation)
            else:
                observation, _ = self._drive(task_id, context, generation,
                                     "Select ONLY the checkbox for the exact target product row. Keep every other row unselected. Do not use select-all, choose SKU, change quantity, add or checkout.",
                                     {"target_cart_facts": cart, "expected_product": context.get(side + "_detail")}, max_steps=5,
                                     initial_observation=selected[0] if selected is not None else None)
        return observation, cart

    def _cart_quote(self, task_id, context, generation, observation):
        """Read the selected total, require independent review, and build the side quote."""
        side, state = context["runtime"]["side"].lower(), context["runtime"]
        observation, extracted, cart = self._extract_cart(task_id, context, generation, observation, "read_actual_selected_target_total")
        self._require_cart_quantity(task_id, context, generation, cart)
        review = self._call("evidence_reviewer", task_id, generation,
                            {"subtask": "verify_cart_quote", "expected_product": context.get(side + "_detail"),
                             "expected_quantity": self._expected_cart_quantity(task_id),
                             "actual_cart": cart, "actual_source_selection": context.get("source_selection") if side == "target" else None}, [observation])
        evidence = review["data"]
        user_identity = self._user_confirmed_cart_identity(context, side, cart)
        gate = cart_review_gate(cart, review, self._expected_cart_quantity(task_id), user_identity)
        row = {'product_title': cart.get('product_title'), 'shop': cart.get('shop')}
        context[side + '_cart_quote_draft'] = {'cart': cart, 'review': review, 'review_gate': gate,
            'expected_quantity': self._expected_cart_quantity(task_id), 'observation_id': observation.get('observation_id'),
            'question_row': row, 'user_confirmed_row': row if gate['identity_source'] == 'USER' else None}
        if not gate['passed']:
            feedback = cart_review_feedback(cart, review, gate)
            context[side + '_cart_quote_draft'].update(review_feedback=feedback,
                notes_before_handoff=len(context.get('human_notes') or []),
                identity_question=gate['identity_source'] is None)
            self._quarantine_cart_quote(context, side, 'review_blocked')
            state['cart_step'] = 'quote_review'
            self.store.event(task_id, 'CART_QUOTE_BLOCKED', role='runtime',
                             message='报价复核未通过，保留草稿并停止推进',
                             data={'verdict': evidence.get('verdict'), 'blocking': bool(evidence.get('blocking')),
                                   'gate_blocking': gate['blocking'], 'issues': feedback['issues'], 'conflicts': feedback['conflicts'],
                                   'missing_fields': feedback['missing_fields'], 'summary': feedback['summary'],
                                   'confirmed_facts': feedback['confirmed_facts'], 'category': feedback['category'],
                                   'status': review.get('status'), 'expected_quantity': self._expected_cart_quantity(task_id)})
            self._human(task_id, context, generation, 'platform_verification', '购物车报价尚未通过复核',
                        cart_review_instructions(feedback), 'cart')
        if gate['identity_source'] == 'USER' or gate['unverified']:
            self.store.event(task_id, 'CART_QUOTE_ACCEPTED_WITH_NOTES', role='runtime',
                             message='数量、合计与仅勾选目标已核实；未影响价格的细节记为待核实',
                             data={'identity_source': gate['identity_source'], 'unverified': gate['unverified'],
                                   'verdict': gate['verdict']})
        total = cart.get("total_minor")
        quantity = cart.get("quantity")
        total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
        quantity = quantity if isinstance(quantity, int) and not isinstance(quantity, bool) and quantity > 0 else None
        missing = list(extracted.get("missing_fields", [])) + list(review.get("missing_fields", []))
        if gate['identity_source'] == 'USER':
            missing.append(side + '.identity_user_confirmed')
        configuration = _attributes(cart.get("configuration"))
        if not configuration:
            missing.append(side + ".configuration")
        if quantity is None or not evidence.get("quantity_supported"):
            missing.append(side + ".quantity")
        if total is None or not evidence.get("total_supported"):
            missing.append(side + ".cart_total")
        quote = {"id": uuid.uuid4().hex, "platform": context[side + "_platform"],
                 "product_title": cart.get("product_title"), "shop": cart.get("shop"),
                 "configuration": configuration, "quantity": quantity, "total_minor": total,
                 'expected_quantity': self._expected_cart_quantity(task_id), 'quantity_verified': True,
                 "total_text": cart.get("total_text"), "price_label": cart.get("price_label"),
                 "price_basis": "cart_selected_total", "selection_isolated": True,
                 "conditional_price": bool(evidence.get("conditional_price")),
                 "conditions": list(cart.get("condition_flags", [])) + list(evidence.get("conditions", [])),
                 "evidence": evidence, "review_gate": gate, "unverified_details": gate['unverified'],
                 "missing_fields": list(dict.fromkeys(missing)), "captured_at": observation.get("captured_at"),
                 "screenshot_url": observation.get("screenshot_url"), "observation": observation}
        conditional_text = " ".join(str(value) for value in quote["conditions"] + [quote.get("price_label") or ""])
        if re.search(r"国补|政府补贴|领后|领取.{0,8}后|需.{0,8}资格|会员价|支付.{0,8}优惠|subsidy|conditional", conditional_text, re.I):
            quote["conditional_price"] = True
        return quote

    def _compare(self, task_id, context, generation):
        # Each cart already has an independent identity/quantity/total review.
        # Deliver those observed prices without a second comparison round.
        self._require_valid_source_quote(task_id, context, generation)
        if not self._cart_quote_valid(context.get('target_quote'), self._expected_cart_quantity(task_id)):
            self._quarantine_cart_quote(context, 'target', 'target_quote_not_eligible_for_delivery')
            context['runtime'].update(stage='cart', side='TARGET', cart_step='quote_review')
            self._save(task_id, context, generation, side='TARGET', platform=context.get('target_platform'), phase='CART')
            self._human(task_id, context, generation, 'platform_verification', '目标报价需重新确认',
                        '目标报价的数量、勾选或复核未满足本次要求，已保留证据并返回省钱步骤。请核对后继续。', 'cart')
        self._finish(task_id, context, generation, self._result(context))

    @staticmethod
    def _result(context, matched=None, reviewed=None, summary=None, completed_sides=None):
        source, target = context.get("source_quote"), context.get("target_quote")
        missing, conditions, price_status, offer_review = [], [], {}, {}
        for side, quote in (("source", source), ("target", target)):
            if completed_sides is not None and side not in completed_sides:
                continue
            if quote is None:
                missing.append(side + ".quote")
                price_status[side] = "MISSING"
                continue
            missing.extend(quote.get("missing_fields", []))
            conditions.extend(quote.get("conditions", []))
            evidence = quote.get("evidence") or {}
            valid_total = type(quote.get("total_minor")) is int and quote["total_minor"] >= 0
            gate = quote.get('review_gate')
            supported_review = (gate.get('passed') is True if isinstance(gate, dict)
                                else evidence.get('verdict') == 'SUPPORTED' and not evidence.get('blocking'))
            identity = (evidence.get("target_identity_supported")
                        or (isinstance(gate, dict) and gate.get('identity_source') == 'USER'))
            supported = (supported_review and valid_total and quote.get("selection_isolated")
                         and identity and evidence.get("selected_target_only")
                         and evidence.get("total_supported") and evidence.get("quantity_supported")
                         and type(quote.get("quantity")) is int and quote["quantity"] > 0)
            price_status[side] = ("CONDITIONAL" if supported and quote.get("conditional_price")
                                  else "VERIFIED" if supported and not quote.get("missing_fields")
                                  and not quote.get("unverified_details") else "PARTIAL")
            if not valid_total or not evidence.get("total_supported"):
                missing.append(side + ".cart_total")
            if not supported_review:
                missing.append(side + '.quote_review')
            # Offers are normalized and checked against the observed cart; the cart total
            # itself is never changed and no cross-platform difference is computed.
            offers = (context.get(side + "_detail_offers") or {}).get("data") or {}
            cart_notes = (((context.get("async_promotions") or {}).get(side) or {}).get("data") or {}).get(
                "cart_threshold_notes") or []
            review = review_offers(offers, quote, extra_cart_notes=cart_notes)
            offer_review[side] = review
            for offer in review["offers"]:
                conditions.append({"platform": quote.get("platform"), **offer})
        if summary is None:
            summary = ("已记录两端仅选目标商品的购物车合计，实际规格、数量及优惠条件见各平台报价。"
                       if all(price_status.get(side) == "VERIFIED" for side in ("source", "target"))
                       else "保留已观察的购物车报价；未核实字段和条件价格已单独标记。")
        return {"result_kind": "CART_QUOTES", "source": source, "target": target,
                "price_status": price_status, "conditions": conditions, "offer_review": offer_review,
                "missing_fields": list(dict.fromkeys(missing)), "summary": summary}


    def _detail_promotion_async(self, task_id, side, detail, observation):
        def read_only():
            try:
                response = self.engine.call('promotion', task_id,
                    {'subtask': 'visible_detail_offers_only', 'product': detail, 'observation': observation,
                     'input_refs': [observation.get('observation_id')],
                     'instruction': 'Read only this saved image. Do not request navigation or delay human SKU/add. Unseen conditions remain unknown.'},
                    images=[observation['screenshot_path']],
                    cancelled=lambda: self._stopping.is_set() or self.store.get_task(task_id)['status'] == 'CANCELLED')
                with self._condition:
                    task = self.store.get_task(task_id)
                    if not task or task.get('archived_at') or task['status'] == 'CANCELLED':
                        return
                    context = copy.deepcopy(task['context'])
                    if (context.get(side + '_detail') or {}).get('observation_id') != detail.get('observation_id'):
                        return
                    context.setdefault('async_promotions', {})[side + '_detail'] = response
                    self.store.update_task(task_id, {'context': context})
            except Exception as exc:
                if not self._stopping.is_set():
                    self.store.event(task_id, 'ROLE_EVENT', 'promotion', message='Optional detail offer reading unavailable', data={'error': str(exc)})
        self._submit_background(read_only)

    def _promotion_async(self, task_id, side, quote):
        def read_only():
            try:
                observation = quote["observation"]
                response = self.engine.call("promotion", task_id, {"subtask": "cart_threshold_notes_only", "actual_cart_quote": quote,
                                                                    "observation": observation, "input_refs": [observation.get("observation_id")]},
                                            images=[observation["screenshot_path"]] if observation.get("screenshot_path") else None,
                                            cancelled=lambda: self._stopping.is_set() or self.store.get_task(task_id)["status"] == "CANCELLED")
                with self._condition:
                    task = self.store.get_task(task_id)
                    if not task or task["status"] == "CANCELLED" or (task.get("context", {}).get(side + "_quote") or {}).get("id") != quote["id"]:
                        return
                    context = copy.deepcopy(task["context"])
                    context.setdefault("async_promotions", {})[side] = response
                    self.store.update_task(task_id, {"context": context})
            except Exception as exc:
                if not self._stopping.is_set():
                    self.store.event(task_id, "ROLE_EVENT", "promotion", message="Optional cart offer reading unavailable", data={"error": str(exc)})
        if not self._stopping.is_set():
            self._submit_background(read_only)


    def _diagnose_async(self, task_id, failure):
        def diagnose():
            try:
                task = self.store.get_task(task_id)
                events = self.store.events(task_id)[-80:]
                refs = ["event:%s" % event["id"] for event in events]
                refs += [event["data"].get("screenshot_url") for event in events if isinstance(event.get("data"), dict) and event["data"].get("screenshot_url")]
                response = self.engine.call("diagnosis", task_id, {"subtask": "propose_generic_evidence_backed_revision", "task": task,
                                                                    "failure": failure, "events": events, "input_refs": refs},
                                            cancelled=lambda: self._stopping.is_set())
                for proposal in response.get("data", {}).get("experience_updates", [])[:3]:
                    if not isinstance(proposal, dict) or not proposal.get("content"):
                        continue
                    existing = next((entry for entry in self.store.list_experiences() if entry.get("status") == "draft"
                                     and all(entry.get(key) == proposal.get(key) for key in ("type", "title", "role", "platform", "scope"))), None)
                    evidence_refs = [ref for ref in response.get("evidence_refs", []) if ref in refs]
                    entry = self.store.save_experience({**proposal, "status": "draft",
                                                        "provenance": {"task_id": task_id, "step_id": "diagnosis", "reason": proposal.get("reason", ""),
                                                                       "evidence_refs": evidence_refs},
                                                        "validation": {"verified": False, "status": "requires_bounded_validation", "base_prompts_modified": False}},
                                                       entry_id=existing["id"] if existing else None)
                    self.store.event(task_id, "EXPERIENCE_PROPOSED", "diagnosis", message=entry["title"],
                                     data={"experience_id": entry["id"], "revision": entry["revision"], "status": "draft"})
                    with self._condition:
                        latest = self.store.get_task(task_id)
                        context = copy.deepcopy(latest.get("context") or {})
                        context.setdefault("experience_proposals", []).append(entry["id"])
                        self.store.update_task(task_id, {"context": context})
            except Exception as exc:
                if not self._stopping.is_set():
                    self.store.event(task_id, "ROLE_EVENT", "diagnosis", message="Background diagnosis unavailable", data={"error": str(exc)})
        if not self._stopping.is_set():
            self._submit_background(diagnose)

