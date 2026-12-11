"""Read saved handoff images independently of the phone and the user's next step."""
import copy
import time
import uuid
from datetime import datetime, timezone

import guided_pages as pages
import guided_cart_image as cart_image
import guided_cart_isolation as cart_isolation
import guided_user_cart as user_cart
from guided_offer_proof import needs_offer_reread, read_offers, display_price, offer_page_supported, merge_repair, detail_subsidies, observed_rewards, observed_redemptions
from guided_offer_regions import regions
from guided_offer_recovery import recover_reward_rows, pending_source_text


def offer_summary(readings, target):
    parts = [r for key, r in readings.items() if key == 'offers' or key.startswith('offers:')]
    detail = readings.get('detail') or {}
    subsidies = (detail.get('facts') or {}).get('subsidy_offers') or []
    benefits = (detail.get('facts') or {}).get('benefit_offers') or []
    subsidy_issues = (detail.get('facts') or {}).get('subsidy_issues') or []
    if not parts and not subsidies and not subsidy_issues and not benefits:
        return {}
    scopes = {e['ref']: e.get('scope', 'detail') for e in target.get('offer_evidence', [])}
    parts = [r for r in parts if not scopes.get(r['ref'], '').startswith('cart:') or
             scopes[r['ref']] == target.get('cart_offer_scope')]
    if not parts and not subsidies and not subsidy_issues and not benefits:
        return {'offers': [], 'state': 'unopened', 'note': ''}
    order = {e['ref']: i for i, e in enumerate(target.get('offer_evidence', []))}
    parts.sort(key=lambda r: order.get(r['ref'], len(order)))
    rows = {}
    for reading in parts:
        facts = reading.get('facts') or {}
        for item in facts.get('offers', []):
            row = rows.setdefault((item['text'], item.get('state')), {**item, 'evidence_refs': []})
            row['application'] = item.get('application') or pages.offer_application(item['text'])
            row['applied_in'] = 'cart' if scopes.get(reading['ref'], '').startswith('cart:') else 'detail_display'
            row['observed_at'] = reading.get('observed_at')
            if reading['ref'] not in row['evidence_refs']:
                row['evidence_refs'].append(reading['ref'])
    for item in subsidies+benefits:
        matching = [row for key,row in rows.items() if key[0] == item['text']]
        if matching:
            for row in matching:
                if detail['ref'] not in row['evidence_refs']:
                    row['evidence_refs'].append(detail['ref'])
            continue
        row = rows.setdefault((item['text'], item.get('state')), {**item, 'evidence_refs': [detail['ref']]})
        row['application'] = item.get('application') or pages.offer_application(item['text'])
        row['applied_in'] = 'detail_display'
        row['observed_at'] = detail.get('observed_at')
    issues = [issue for r in parts for issue in (r.get('facts') or {}).get('issues', [])] + subsidy_issues
    pending = sum(r['state'] == 'pending' for r in parts)
    if pending:
        status, note = 'pending', '优惠截图已保存，另有 %d 张正在识别' % pending
    elif target.get('offer_coverage') == 'partial' or any(r['state'] in {'unreadable', 'partial'} for r in parts):
        status, note = 'partial', '优惠采集未完整' if not rows else '已保留可见优惠，部分条款待补读'
    elif rows:
        status, note = 'read', '优惠明细'
    elif parts and all(r['state'] == 'empty' for r in parts):
        status, note = 'empty', '面板显示暂无可用优惠'
    else:
        status, note = 'unreadable', '优惠条件待核'
    if rows:
        note += '：' + '；'.join(dict.fromkeys(k[0] for k in rows))[:260]
    pending_subsidies = [i['text'] for i in subsidy_issues]
    if pending_subsidies:
        note += '；国补待核：' + '；'.join(dict.fromkeys(pending_subsidies))[:120]
    price = next((r.get('facts', {}).get('display_price') for r in reversed(parts)
                  if r.get('facts', {}).get('display_price') and not scopes.get(r['ref'], '').startswith('cart:')), None)
    unknowns = list(dict.fromkeys(s for r in parts for s in (r.get('facts') or {}).get('unknowns', [])))
    return {'offers': list(rows.values()), 'state': status, 'note': note, 'issues': issues,
            'offer_rules': [rule for r in parts for rule in (r.get('facts') or {}).get('offer_rules', [])],
            'display_price': price, 'unknowns': unknowns,
            'candidates':[o for r in parts for o in (r.get('facts') or {}).get('candidates',[])],
            'missing_information':[{**o,'source_text':pending_source_text({**o,'text':o.get('source_text')})}
                for r in parts for o in (r.get('facts') or {}).get('missing_information',[])] + [
                {'field': 'subsidy_offer', 'reason': i['reason'], 'evidence_ref': i['ref'], 'source_text': i.get('text'),
                 'scope': 'product_detail', 'blocks_cart_quote': False, 'suggested_action': 'confirm_subsidy_row'}
                for i in subsidy_issues]}


def review_selected_cart(runtime, task_id, guide, frame, facts, current):
    """Read opaque user-selection evidence only after reaching the cart."""
    selection = guide.get('add_evidence') or {}
    ref = selection.get('selection_frame_ref')
    if not ref:
        return
    facts['selection_review_required'] = True
    facts['selection_image_supported'] = False
    pages.bind_selected_price(facts)
    key = [ref, (frame or {}).get('observation_id'), facts.get('title'), facts.get('shop'), facts.get('spec'), facts.get('quantity')]
    saved = selection.get('cart_image_review') or {}
    if saved.get('key') == key and saved.get('supported'):
        facts.update(selection_image_supported=True, expected_quantity=facts['quantity'])
        if facts.get('selected') and facts.get('selected_count') == 1:
            facts['target_total_minor'] = facts.get('cart_total_minor')
        pages.bind_selected_price(facts)
        return
    if not frame or not facts.get('title') or not facts.get('quantity'):
        return
    path = runtime.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')
    if not path.is_file():
        return
    try:
        answer = runtime.engine.call('evidence_reviewer', task_id, {
            'subtask': 'verify_user_selection_in_cart', 'input_refs': [ref, frame['observation_id']],
            'expected_product': {'product_title': guide.get('title'),'shop':(guide.get('detail_facts') or {}).get('shop')}, 'cart_facts': facts,
            'image_roles': [{'ref': ref, 'role': 'user_selected_sku'},
                            {'ref': frame['observation_id'], 'role': 'current_cart'}]},
            images=[str(path), frame['screenshot_path']], cancelled=lambda: not current())
        data = answer.get('data') or {}
        supported = (data.get('target_identity_supported') is True and data.get('configuration_supported') is True
                     and data.get('quantity_supported') is True)
    except Exception:
        data, supported = {}, False
    if not current():
        return
    selection['cart_image_review'] = {'key': key, 'supported': supported, 'selection_ref': ref,
                                    'cart_ref': frame['observation_id'], 'issues': data.get('issues', [])}
    facts['selection_image_supported'] = supported
    if supported:
        facts['expected_quantity'] = facts['quantity']
        if facts.get('selected') and facts.get('selected_count') == 1:
            facts['target_total_minor'] = facts.get('cart_total_minor')
        pages.bind_selected_price(facts)
    else:
        facts['target_total_minor'] = None
    pages.bind_selected_price(facts)
    runtime.store.event(task_id, 'GUIDED_SELECTION_CART_REVIEW', message='已在购物车对照用户选择截图',
        data=selection['cart_image_review'])


def project(context, patch, task):
    """Expose saved facts only on their matching platform and cart capture."""
    current = context['runtime']['side'].lower()
    for side, readings in context.get('guided_readings', {}).items():
        detail, add = (readings.get(name) or {} for name in ('detail', 'add'))
        cart = readings.get('cart') or {}
        guide = context['guided'] if side == current else None
        report = context.get('platform_reports', {}).get(side)
        # Coverage belongs to this saved observation, just like the offer text.
        # Older reports omitted it, making the same JD capture look incomplete
        # in the report but partially read in the live guide.
        if (guide is not None and report is not None and guide.get('cart_frame_ref')
                and guide.get('cart_frame_ref') == report.get('cart_frame_ref')
                and guide.get('platform') == report.get('platform')):
            for field in ('offer_tab_coverage', 'offer_tab_transitions'):
                if field in guide:
                    report[field] = copy.deepcopy(guide[field])
        offer = offer_summary(readings, guide or report or {})
        for target in (guide, report):
            if target is None:
                continue
            if detail.get('facts'):
                target['detail_facts'] = detail['facts']
                if target is guide and not guide.get('title'):
                    guide['title'] = detail['facts'].get('title')
            if offer and target.get('offer_status') != 'skipped':
                target['offers'] = offer['offers']
                target['offer_status'] = offer['state']
                target['offer_issues'] = offer.get('issues', [])
                target['display_price'] = offer.get('display_price')
                target['offer_unknowns'] = offer.get('unknowns', [])
                target['offer_candidates'] = offer.get('candidates', [])
                target['offer_missing_information'] = offer.get('missing_information', [])
                target['offer_rules'] = offer.get('offer_rules', [])
            if add.get('facts'):
                evidence = target.setdefault('add_evidence', {}) or {}
                if evidence.get('selection_frame_ref'):
                    if add['ref'] == evidence.get('receipt_frame_ref') and add['facts'].get('receipt') and not evidence.get('receipt'):
                        evidence.update(receipt=add['facts']['receipt'], receipt_source='receipt_image')
                else:
                    evidence.update({k: v for k, v in add['facts'].items() if v is not None})
                target['add_evidence'] = evidence
            if cart.get('facts') and target.get('cart_frame_ref') == cart['ref']:
                target['cart'] = cart['facts']
                target['cart_missing_information'] = pages.cart_gaps(cart['facts'],cart['ref'])
                pages.reconcile_add(target.get('add_evidence'), cart['facts'])
                if target is guide:
                    guide['cart_summary'] = pages.cart_headline(cart['facts'])
                elif target is report:
                    report['strategy']['summary'] = pages.cart_note(cart['facts'])
            from dealpilot_algorithm.purchase import purchase_report
            facts=target.get('cart') or {}
            verified=bool(not target.get('quote_pending') and target.get('cart_frame_ref') and facts and not pages.missing_cart(facts)
                          and (facts.get('quote_scope') == 'user_selected_cart' or
                               facts.get('selected_sku_in_cart') and facts.get('target_total_minor') is not None))
            target['purchase']=purchase_report(target,quote_verified=verified)
        if guide is not None:
            visible = [offer]
            if guide.get('step') in {'detail', 'read_offers', 'picture_offers', 'detail_return', 'add'}:
                visible.insert(0, detail)
            if add.get('facts', {}).get('receipt') and not guide.get('cart_ref'):
                visible.append(add)
            if cart and guide.get('cart_frame_ref') == cart['ref']:
                visible.append(cart)
            notes = [r['note'] for r in visible if r.get('note')]
            guide['background_note'] = '\n'.join(notes + ([guide['cart_offer_note']] if guide.get('cart_offer_note') else []))
            manual = patch.get('manual_request', task.get('manual_request'))
            if notes and manual and manual['type'] == 'guided_shop':
                manual = copy.deepcopy(manual)
                base = manual.setdefault('base_instructions', manual['instructions'])
                manual['instructions'] = base + '\n' + guide['background_note']
                patch['manual_request'] = manual
        import guided_interpretation
        guided_interpretation.project(context)
        result = patch.get('result', task.get('result'))
        if result and report:
            updated = {**result, 'platform_reports': copy.deepcopy(context['platform_reports'])}
            if side == current:
                updated['summary'] = '\n'.join(filter(None, [report['strategy']['summary'],
                    '优惠已保留，详见优惠解读。' if context.get('offer_interpretation_enabled') else offer.get('note'),
                    None if context.get('offer_interpretation_enabled') else report.get('cart_offer_note')]))
                updated['quote_status']='verified' if report['purchase']['baseline']['status']=='verified' else 'incomplete'
            patch['result'] = updated


class HandoffReadings:
    def _settle_cart_reading(self, task_id, side, ref):
        """End the pending display only when this exact saved cart image has finished reading."""
        task = self.store.get_task(task_id)
        context = task['context']
        guide = context['guided']
        reading = context.get('guided_readings', {}).get(side, {}).get('cart', {})
        if (side != context['runtime']['side'].lower() or guide.get('cart_frame_ref') != ref
                or reading.get('ref') != ref or reading.get('state') == 'pending'
                or guide.get('step') not in {'cart_reading', 'cart_review'} or task['status'] != 'HUMAN_WAIT'):
            return
        facts = reading.get('facts') or reading['native']['facts']
        missing = pages.missing_cart(facts)
        if missing and guide.get('selected_add_handoff'):
            from dealpilot_algorithm.guided_contract import execution_contract
            count=guide.get('cart_image_retries',0)
            if count < execution_contract()['retry']['max_attempts']-1 and not facts.get('spec_conflict') and facts.get('matching_rows',0)<2:
                self._renew(task_id)
                guide.update(step='reread_cart', automatic_cart=False, from_add=False, command_id=uuid.uuid4().hex,
                    cart_image_retries=count+1, cart_missing_information=pages.cart_gaps(facts,ref),
                    message='已保留加购记录，正在补读：'+'、'.join(missing))
                self.store.update_task(task_id,{'context':context,'status':'QUEUED','manual_request':None})
                self.store.event(task_id,'GUIDED_CART_REREAD',message=guide['message'],data={'missing':missing,'attempt':count+1})
                if self._active_task_id != task_id and task_id not in self._queue: self._queue.append(task_id)
                self._condition.notify_all()
                return
            hint = '自动核价未完成：' + '、'.join(missing) + '尚未核实。已保存证据，不输出未核实价格。'
            guide.update(step='open_cart', message=hint)
            self.store.update_task(task_id, {'context': context, 'status': 'ERROR', 'error': hint, 'manual_request': None})
            return
        if missing:
            hint = '已读完购物车截图。请让' + '、'.join(missing) + '可见后重新读取。'
            guide.update(step='cart_review', message=hint)
            self.store.update_task(task_id, {'context': context, 'manual_request': {
                'id': uuid.uuid4().hex, 'type': 'guided_shop', 'platform': guide['platform'],
                'title': '已进入购物车，报价待核', 'instructions': hint,
                'retry_choice': 'reread_cart',
                'buttons': [{'id': 'reread_cart', 'label': '重新读取购物车'}, {'id': 'finish', 'label': '保留已有结果'}]}})
            return
        self._renew(task_id)
        guide.update(step='finish', message='已从购物车截图核实报价')
        self.store.update_task(task_id, {'context': context, 'status': 'QUEUED', 'manual_request': None})
        if self._active_task_id != task_id and task_id not in self._queue:
            self._queue.append(task_id)
        self._condition.notify_all()

    def _save(self, task_id, context, generation, **patch):
        if 'guided' not in context:
            return super()._save(task_id, context, generation, **patch)
        with self._condition:
            task = self.store.get_task(task_id)
            latest = task.get('context') or {}
            if latest.get('offer_interpretations'):
                context['offer_interpretations'] = copy.deepcopy(latest['offer_interpretations'])
            saved = latest.get('guided_readings')
            if saved:
                context['guided_readings'] = saved
                project(context, patch, task)
            result = super()._save(task_id, context, generation, **patch)
            import guided_interpretation
            guided_interpretation.resume(self, task_id)
            return result

    def _preference_after_cart(self, task_id, side):
        """A finished side whose cart rows were still being read records its choice now."""
        import guided_preferences
        task = self.store.get_task(task_id) or {}
        context = task.get('context') or {}
        report = (context.get('platform_reports') or {}).get(side) or {}
        if not report.pop('preference_pending', False):
            return
        self.store.update_task(task_id, {'context': context})
        guided_preferences.record_later(self.store, task_id, side)

    def _queue_reading(self, task_id, context, generation, section, frame, native):
        if not frame:
            return
        side = context['runtime']['side'].lower()
        ref = frame['observation_id']
        with self._condition:
            self._check(task_id, generation)
            task = self.store.get_task(task_id)
            saved = task['context']
            readings = saved.setdefault('guided_readings', {}).setdefault(side, {})
            key = section
            if section == 'offers' and key in readings and readings[key]['ref'] != ref:
                key = section + ':' + ref
            previous = readings.get(key)
            if not previous or previous['ref'] != ref:
                readings[key] = {'section': section, 'ref': ref, 'state': 'pending', 'platform': context['guided']['platform'],
                                     'observed_at':datetime.now(timezone.utc).isoformat(),
                                     'native': native, 'title': context['guided'].get('title'),
                                     'width': frame['width'], 'height': frame['height'],
                                     'note': {'detail': '商品详情识别中', 'offers': '优惠明细识别中',
                                              'add': '加购信息识别中', 'cart': '购物车图片核对中'}[section]}
                if section == 'offers':
                    saved['guided'].update(offer_ref=ref, message=context['guided']['message'], offer_evidence=copy.deepcopy(context['guided'].get('offer_evidence', [])))
                self.store.update_task(task_id, {'context': saved})
                self.store.event(task_id, 'GUIDED_READING_QUEUED', message=readings[key]['note'],
                                 data={'section': section, 'frame_ref': ref, 'side': side})
            self._resume_readings(task_id)

    def _resume_readings(self, task_id):
        # A paused/restarted task reuses its saved image; no phone observation is needed.
        with self._condition:
            task = self.store.get_task(task_id)
            if not task or task.get('archived_at') or task['status'] in {'CANCELLED', 'PAUSED'}:
                return
            import guided_interpretation
            guided_interpretation.resume(self, task_id)
            if not hasattr(self, '_reading_jobs'):
                self._reading_jobs = set()
            epoch=task['context']['guided'].get('reading_epoch')
            batches={}
            for side, readings in task['context'].get('guided_readings', {}).items():
                for section, reading in readings.items():
                    key = (task_id, side, section, reading['ref'])
                    if reading['state'] != 'pending' or key in self._reading_jobs:
                        continue
                    scope=(reading.get('native') or {}).get('batch_scope')
                    if scope:
                        # Offer screens of one scan are read together once the
                        # scan has finished; no worker waits for the phone.
                        if (task_id, side, scope) not in getattr(self, '_offer_scans_open', set()):
                            batches.setdefault((side, scope), []).append((key, reading))
                        continue
                    self._reading_jobs.add(key)
                    job=copy.deepcopy(reading)
                    job['reading_epoch']=epoch
                    # Cart rows feed the other platform's search: ahead of offer work.
                    self._submit_background(self._read_saved, key, job, task_ids=(task_id,))
            for (side, scope), items in batches.items():
                for key, _ in items:
                    self._reading_jobs.add(key)
                jobs=[(key, {**copy.deepcopy(reading), 'reading_epoch': epoch}) for key, reading in items]
                self._submit_background(self._read_offer_batch, task_id, side, scope, jobs, task_ids=(task_id,))
            # Reading facts and updating the handoff are separate durable writes.
            # Recover if the app stopped between them, without another screenshot.
            if task['context']['guided'].get('step') == 'cart_reading':
                side = task['context']['runtime']['side'].lower()
                ref = task['context']['guided'].get('cart_frame_ref')
                if ref:
                    self._settle_cart_reading(task_id, side, ref)

    def open_offer_scan(self, task_id, side, scope):
        with self._condition:
            if not hasattr(self, '_offer_scans_open'):
                self._offer_scans_open = set()
            self._offer_scans_open.add((task_id, side, scope))

    def close_offer_scan(self, task_id, side, scope):
        with self._condition:
            getattr(self, '_offer_scans_open', set()).discard((task_id, side, scope))
            self._resume_readings(task_id)

    def _read_offer_batch(self, task_id, side, scope, jobs):
        """One offer_reader call for every saved screen of a finished scan.

        Each screen is then completed by the ordinary per-screen path with the
        rows that cite it; a failed call leaves every screen OCR-only.
        """
        import offer_batch
        rows, prices, failure = {}, {}, None
        try:
            frames = []
            for (_, _, _, ref), reading in jobs:
                path = self.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')
                frame = {'screenshot_path': str(path), 'observation_id': ref,
                         'width': reading['width'], 'height': reading['height']}
                frames.append((ref, self._frame_words(frame)))
            request, index = offer_batch.build_input(jobs[0][1]['platform'], jobs[0][1].get('title'), frames)
            epoch = jobs[0][1].get('reading_epoch')
            def alive():
                task = self.store.get_task(task_id) or {}
                return (not self._stopping.is_set() and not task.get('archived_at')
                        and task.get('status') not in {'CANCELLED', 'PAUSED'}
                        and (task.get('context') or {}).get('guided', {}).get('reading_epoch') == epoch)
            if any(frame['lines'] for frame in request['frames']):
                answer = self.engine.call('offer_reader', task_id, request, cancelled=lambda: not alive())
                data = answer.get('data') or {}
                rows = offer_batch.split(data, index)
                prices = offer_batch.split(data, index, 'display_prices')
                unknowns = data.get('unknowns') or []
            else:
                unknowns = []
        except Exception as error:
            failure, unknowns = type(error).__name__, []
        for key, reading in jobs:
            ref = key[3]
            reading['batch_result'] = {'ok': failure is None, 'error': failure, 'offers': rows.get(ref, []),
                                       'display_price': next(iter(prices.get(ref, [])), None), 'unknowns': unknowns}
            self._read_saved(key, reading)

    def _read_saved(self, key, reading):
        task_id, side, storage_key, ref = key
        section = reading.get('section', storage_key)
        start = time.monotonic()
        def current():
            task = self.store.get_task(task_id) or {}
            item = (task.get('context') or {}).get('guided_readings', {}).get(side, {}).get(storage_key, {})
            return (not self._stopping.is_set() and not task.get('archived_at')
                    and task.get('status') not in {'CANCELLED', 'PAUSED'} and item.get('ref') == ref
                    and item.get('state') == 'pending'
                    and (task.get('context') or {}).get('guided',{}).get('reading_epoch') == reading.get('reading_epoch'))
        try:
            if not current():
                return
            path = self.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')
            frame = {'screenshot_path': str(path), 'observation_id': ref, 'width': reading['width'], 'height': reading['height']}
            native = reading['native']
            facts = dict(native)
            status = 'unreadable'
            if section == 'cart' and native.get('user_cart'):
                # A user-owned cart quote is already shown from its footer; only item rows remain.
                facts = user_cart.read_items_later(self, task_id, reading['platform'], frame, native['facts'], current)
                if facts is None:
                    return
                status = 'read'
                note = '购物车商品：' + pages.cart_headline(facts)
            elif section == 'cart':
                facts = native['facts']
                words = self._frame_words(frame)
                if facts['cart_total_minor'] is None or facts['selected_count'] is None:
                    pages.read_cart_total(facts, words, frame['height'], native['quantity'])
                if pages.missing_cart(facts) and current():
                    try:
                        saved_context=self.store.get_task(task_id)['context']
                        guide=saved_context['guided']
                        if saved_context['runtime']['side'].lower()!=side:
                            guide={'platform':reading['platform'],'title':reading['title']}
                        request,images=cart_isolation.image_request(self,task_id,guide,frame)
                        request.update(_reading_frame=ref,platform=reading['platform'])
                        request['missing_information']=pages.cart_gaps(facts,ref)
                        answer = self.engine.call('page_info', task_id,request,
                            images=images, cancelled=lambda: not current())
                        data = answer.get('data') or {}
                        model_page = data.get('page') or {}
                        if (model_page.get('platform') == reading['platform'] and model_page.get('page_type') == 'CART'
                                and model_page.get('page_loaded') is not False
                                and not any(o.get('blocking') for o in model_page.get('overlays',[]))):
                            diagnostic=cart_image.supplement(facts, data.get('cart') or {}, words, frame, reading['title'], native['quantity'],
                                read_crop=self.text_reader.read_crop,allow_other_rows=len(images)>1)
                            self.store.event(task_id,'GUIDED_CART_IMAGE_EVIDENCE',message='购物车图像证据校验',data=diagnostic)
                            pages.supplement_cart(facts, data.get('cart') or {}, words, reading['title'], native['quantity'])
                    except Exception as error:
                        self.store.event(task_id,'GUIDED_CART_IMAGE_PENDING',message='购物车图片读取尚未完成',
                            data={'frame_ref':ref,'reason':type(error).__name__,'detail':str(error)[:180]})
                guide = self.store.get_task(task_id)['context']['guided']
                if guide.get('platform') == reading['platform']:
                    review_selected_cart(self, task_id, guide, frame, facts, current)
                status = 'partial' if pages.missing_cart(facts) else 'read'
                note = '购物车截图：' + pages.cart_headline(facts)
            elif section == 'add':
                words = self._frame_words(frame)
                facts.update({k: v for k, v in pages.add_facts({}, words).items() if v and not facts.get(k)})
                status = 'read' if any(facts.get(k) for k in ('spec', 'quantity', 'receipt')) else 'unreadable'
                note = '，'.join(filter(None, [facts.get('spec'), '数量 %s' % facts['quantity'] if facts.get('quantity') else None,
                                              facts.get('receipt') or '本张截图未读到平台回执，继续核对购物车']))
            else:
                request = {'_reading_frame': ref, 'subtask': 'READ_OFFERS' if section == 'offers' else 'DETAIL_OFFER_ENTRY',
                           'platform': reading['platform'], 'input_refs': [ref], 'product': {'title': reading['title']}}
                if section == 'offers':
                    words = self._frame_words(frame)
                    request.update(image_dimensions={'width':frame['width'],'height':frame['height']},
                        visible_offer_regions=regions(words), observed_viewer=native.get('surface'))
                if section == 'detail':
                    request['_parallel_section'] = 'identity'
                if section == 'detail' and native.get('title'):
                    # The accessibility tree already names this product (and usually its shop)
                    # on a page the flow classified as a product detail: no model call.
                    data = {'page': {'platform': reading['platform'], 'page_type': 'PRODUCT_DETAIL', 'page_loaded': True,
                                     'overlays': []},
                            'details': {'product_title': native['title'], 'shop': native.get('shop'), 'configuration': [],
                                        'identity_supported': True, 'source': 'android_accessibility'}}
                elif section == 'offers' and native.get('batch_scope'):
                    batch = reading.get('batch_result') or {}
                    words = self._frame_words(frame)
                    shown = bool(native.get('surface') or native.get('viewer_name')
                                 or pages.breakdown([r.get('text','') for r in words]))
                    # The scan bound this screen to an offer viewer before saving it;
                    # the text call cannot see pixels, so it never vouches for the page.
                    data = {'page': {'platform': reading['platform'], 'page_type': 'OFFER_PANEL' if shown else 'UNKNOWN',
                                     'page_loaded': True, 'overlays': []},
                            'discount': {'offers': batch.get('offers', []), 'unknowns': batch.get('unknowns', []),
                                         'display_price': batch.get('display_price')}} if batch.get('ok') else {}
                else:
                    try:
                        answer = self.engine.call('page_info', task_id, request, images=[str(path)], cancelled=lambda: not current())
                        data = answer.get('data') or {}
                    except Exception:
                        data = {}
                if not current():
                    return
                page = data.get('page') or {}
                independently_visible = section == 'offers' and bool(native.get('surface') or pages.breakdown([r.get('text','') for r in words]))
                valid_page = (page.get('platform') == reading['platform'] and page.get('page_loaded') is not False
                    and (page.get('page_type') == ('OFFER_PANEL' if section == 'offers' else 'PRODUCT_DETAIL')
                         or independently_visible and page.get('page_type') == 'PRODUCT_DETAIL')
                    and not any(o.get('blocking') and o.get('type') in {'LOGIN','VERIFICATION'} for o in page.get('overlays',[])))
                if section == 'offers':
                    valid_page=offer_page_supported(page,reading['platform'],independently_visible)
                if not valid_page and section == 'detail':
                    data = {}
                if section == 'detail':
                    found = data.get('details') or {}
                    if found.get('identity_supported') and (not facts.get('title') or
                            pages.matches_title(facts['title'], found.get('product_title'))):
                        facts.update(title=found.get('product_title') or facts.get('title'), shop=found.get('shop'),
                                     visible_attributes=found.get('configuration', []))
                    # A separately claimable subsidy sits on the product page, outside the
                    # offer drawer. It is proven against this saved image like drawer rows.
                    subsidy = detail_subsidies(native.get('subsidies') or [], self._frame_words(frame), ref, frame)
                    facts.update(subsidy_offers=subsidy['offers'], subsidy_issues=subsidy['issues'])
                    if valid_page:
                        words = self._frame_words(frame)
                        facts['benefit_offers'] = observed_rewards(words,ref,frame)+observed_redemptions(words,ref,frame)
                    status = 'read' if facts.get('title') else 'unreadable'
                    note = '详情页：' + ' · '.join(filter(None, [facts.get('title') or '商品标题待核', facts.get('shop'),
                        '、'.join(v['value'] for v in facts.get('visible_attributes', []) if v.get('value'))]))
                else:
                    words = self._frame_words(frame)
                    raw_offers = (data.get('discount') or {}).get('offers', [])
                    facts, empty = read_offers(native, words, raw_offers if valid_page else [], ref,frame,
                                              allow_observed_rewards=valid_page)
                    if not valid_page:
                        facts['candidates'] = raw_offers
                        facts['issues'].append({'source':'page','reason':'viewer_not_confirmed','ref':ref})
                    discount = data.get('discount') or {}
                    facts['display_price'] = display_price(discount.get('display_price'), words, ref,frame) if valid_page else None
                    facts['unknowns'] = discount.get('unknowns') or []
                    if (independently_visible and valid_page and not native.get('batch_scope')
                            and needs_offer_reread(facts, discount)):
                        from dealpilot_algorithm.guided_contract import execution_contract
                        for attempt in range(execution_contract()['offers']['evidence_repair_attempts']):
                            if not current(): return
                            repair = {**request, 'repair': {'attempt':attempt+1,'issues':facts['issues'],
                                'candidate_offers':facts.get('candidates',[]),'display_price':discount.get('display_price'),
                                'ocr_records':words,'required_fields':['amount_minor','threshold_minor','source_fragments','evidence_bounds']}}
                            try:
                                corrected = self.engine.call('page_info',task_id,repair,images=[str(path)],cancelled=lambda:not current()).get('data') or {}
                                corrected_page=corrected.get('page') or {}
                                if not offer_page_supported(corrected_page,reading['platform'],independently_visible): break
                                extra, _ = read_offers({},words,(corrected.get('discount') or {}).get('offers',[]),ref,frame)
                                merge_repair(facts,extra)
                                facts['display_price'] = facts['display_price'] or display_price((corrected.get('discount') or {}).get('display_price'),words,ref,frame)
                                self.store.event(task_id,'GUIDED_OFFER_REREAD',message='已按缺失字段补读原优惠截图',data={'frame_ref':ref,'accepted':len(extra['offers'])})
                            except Exception as error:
                                facts['issues'].append({'source':'repair','reason':'reread_failed','detail':str(error)[:180],'ref':ref})
                    if valid_page:
                        recover_reward_rows(facts,words,frame,getattr(self.text_reader,'read_crop',None))
                        if facts.get('region_rereads'):
                            self.store.event(task_id,'GUIDED_OFFER_REGION_REREAD',message='已复核原图中的局部权益文字',
                                             data={'frame_ref':ref,'attempts':facts['region_rereads']})
                    facts['missing_information'] = [{'field':'offer_evidence','reason':i['reason'],'evidence_ref':ref,
                        'source_text':pending_source_text(i),'scope':'saved_offer_region','blocks_cart_quote':False,
                        'suggested_action':'reread_saved_region'} for i in facts['issues']]
                    offers = facts['offers']
                    status = 'partial' if facts['issues'] else 'read' if offers else 'empty' if empty else 'unreadable'
                    note = '优惠明细：' + ('；'.join(o['text'] for o in offers[:4]) if offers else '暂无可用优惠' if empty else '本张图的优惠金额或条件尚未核实')
                    if facts['issues']:
                        note += '；部分证据待补读，已识别内容保留'
                        self.store.event(task_id, 'GUIDED_OFFER_EVIDENCE_PENDING', message='优惠证据待补读',
                                         data={'frame_ref': ref, 'issues': facts['issues']})
            with self._condition:
                if not current():
                    return
                task = self.store.get_task(task_id)
                context = task['context']
                item = context['guided_readings'][side][storage_key]
                item.update(state=status, facts=facts, note=note)
                patch = {'context': context}
                project(context, patch, task)
                self.store.update_task(task_id, patch)
                self.store.event(task_id, 'GUIDED_READING_READY', message=note,
                                 duration_ms=round((time.monotonic() - start)*1000),
                                 data={'section': section, 'side': side, 'frame_ref': ref, 'status': status})
                if section == 'cart':
                    self._settle_cart_reading(task_id, side, ref)
                    self._preference_after_cart(task_id, side)
        except Exception as error:
            with self._condition:
                if current():
                    task = self.store.get_task(task_id)
                    context = task['context']
                    item = context['guided_readings'][side][storage_key]
                    if item['state'] == 'pending':
                        label = {'detail': '商品详情', 'offers': '优惠明细', 'add': '加购页', 'cart': '购物车'}[section]
                        item.update(state='unreadable', note=label + '图片未读清，已保留界面文字。',
                                    facts=item['native']['facts'] if section == 'cart' else item['native'])
                        patch = {'context': context}
                        project(context, patch, task)
                        self.store.update_task(task_id, patch)
                        self.store.event(task_id, 'GUIDED_READING_READY', message=item['note'],
                                         data={'section': section, 'frame_ref': ref, 'status': 'unreadable', 'reason': type(error).__name__, 'detail': str(error)[:240]})
                        if section == 'cart':
                            self._settle_cart_reading(task_id, side, ref)
                            self._preference_after_cart(task_id, side)
        finally:
            with self._condition:
                self._reading_jobs.discard(key)
                import guided_interpretation
                guided_interpretation.resume(self, task_id)
                task=self.store.get_task(task_id) or {}
                epoch=(task.get('context') or {}).get('guided',{}).get('reading_epoch')
                if epoch != reading.get('reading_epoch'):
                    self._resume_readings(task_id)
