"""Read saved handoff images independently of the phone and the user's next step."""
import copy
import time

import guided_pages as pages


def project(context, patch, task):
    """Expose saved facts only on their matching platform and cart capture."""
    current = context['runtime']['side'].lower()
    for side, readings in context.get('guided_readings', {}).items():
        detail, offer, add = (readings.get(name) or {} for name in ('detail', 'offers', 'add'))
        cart = readings.get('cart') or {}
        guide = context['guided'] if side == current else None
        report = context.get('platform_reports', {}).get(side)
        for target in (guide, report):
            if target is None:
                continue
            if detail.get('facts'):
                target['detail_facts'] = detail['facts']
                if target is guide and not guide.get('title'):
                    guide['title'] = detail['facts'].get('title')
            if offer and target.get('offer_status') != 'skipped':
                target['offers'] = offer.get('facts', {}).get('offers', [])
                target['offer_status'] = offer['state']
            if add.get('facts'):
                target['add_evidence'] = {**(target.get('add_evidence') or {}), **add['facts']}
            if cart.get('facts') and target.get('cart_frame_ref') == cart['ref']:
                target['cart'] = cart['facts']
                if target is guide:
                    guide['cart_summary'] = pages.cart_headline(cart['facts'])
                elif target is report:
                    report['strategy']['summary'] = pages.cart_note(cart['facts'])
        if guide is not None:
            visible = [detail, offer, add]
            if cart and guide.get('cart_frame_ref') == cart['ref']:
                visible.append(cart)
            notes = [r['note'] for r in visible if r.get('note')]
            guide['background_note'] = '\n'.join(notes)
            manual = patch.get('manual_request', task.get('manual_request'))
            if notes and manual and manual['type'] == 'guided_shop':
                manual = copy.deepcopy(manual)
                base = manual.setdefault('base_instructions', manual['instructions'])
                manual['instructions'] = base + '\n' + guide['background_note']
                patch['manual_request'] = manual
        result = patch.get('result', task.get('result'))
        if result and report:
            updated = {**result, 'platform_reports': copy.deepcopy(context['platform_reports'])}
            if side == current:
                updated['summary'] = '\n'.join(filter(None, [report['strategy']['summary'], offer.get('note')]))
            patch['result'] = updated


class HandoffReadings:
    def _save(self, task_id, context, generation, **patch):
        if 'guided' not in context:
            return super()._save(task_id, context, generation, **patch)
        with self._condition:
            task = self.store.get_task(task_id)
            saved = (task.get('context') or {}).get('guided_readings')
            if saved:
                context['guided_readings'] = saved
                project(context, patch, task)
            return super()._save(task_id, context, generation, **patch)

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
            previous = readings.get(section)
            if not previous or previous['ref'] != ref:
                readings[section] = {'ref': ref, 'state': 'pending', 'platform': context['guided']['platform'],
                                     'native': native, 'title': context['guided'].get('title'),
                                     'width': frame['width'], 'height': frame['height'],
                                     'note': {'detail': '商品详情识别中', 'offers': '优惠明细识别中',
                                              'add': '加购信息识别中', 'cart': '购物车图片核对中'}[section]}
                self.store.update_task(task_id, {'context': saved})
                self.store.event(task_id, 'GUIDED_READING_QUEUED', message=readings[section]['note'],
                                 data={'section': section, 'frame_ref': ref, 'side': side})
            self._resume_readings(task_id)

    def _resume_readings(self, task_id):
        # A paused/restarted task reuses its saved image; no phone observation is needed.
        with self._condition:
            task = self.store.get_task(task_id)
            if not task or task.get('archived_at') or task['status'] in {'CANCELLED', 'PAUSED'}:
                return
            if not hasattr(self, '_reading_jobs'):
                self._reading_jobs = set()
            for side, readings in task['context'].get('guided_readings', {}).items():
                for section, reading in readings.items():
                    key = (task_id, side, section, reading['ref'])
                    if reading['state'] == 'pending' and key not in self._reading_jobs:
                        self._reading_jobs.add(key)
                        self._submit_background(self._read_saved, key, copy.deepcopy(reading))

    def _read_saved(self, key, reading):
        task_id, side, section, ref = key
        start = time.monotonic()
        def current():
            task = self.store.get_task(task_id) or {}
            item = (task.get('context') or {}).get('guided_readings', {}).get(side, {}).get(section, {})
            return (not self._stopping.is_set() and not task.get('archived_at')
                    and task.get('status') not in {'CANCELLED', 'PAUSED'} and item.get('ref') == ref)
        try:
            if not current():
                return
            path = self.store.data_dir / 'tasks' / task_id / ('screen-' + ref + '.png')
            frame = {'screenshot_path': str(path), 'observation_id': ref, 'width': reading['width'], 'height': reading['height']}
            native = reading['native']
            facts = dict(native)
            status = 'unreadable'
            if section == 'cart':
                facts = native['facts']
                words = self._frame_words(frame)
                if facts['cart_total_minor'] is None:
                    pages.read_cart_total(facts, words, frame['height'], native['quantity'])
                if pages.missing_cart(facts) and current():
                    try:
                        answer = self.engine.call('page_info', task_id,
                            {'subtask': 'CART_FACTS', 'platform': reading['platform'], 'input_refs': [ref],
                             'expected_product': {'product_title': reading['title']}},
                            images=[str(path)], cancelled=lambda: not current())
                        data = answer.get('data') or {}
                        model_page = data.get('page') or {}
                        if model_page.get('platform') == reading['platform'] and model_page.get('page_type') == 'CART':
                            pages.supplement_cart(facts, data.get('cart') or {}, words, reading['title'], native['quantity'])
                    except Exception:
                        pass
                status = 'partial' if pages.missing_cart(facts) else 'read'
                note = '购物车截图：' + pages.cart_headline(facts)
            elif section == 'add':
                words = self._frame_words(frame)
                facts.update({k: v for k, v in pages.add_facts({}, words).items() if v and not facts.get(k)})
                status = 'read' if any(facts.get(k) for k in ('spec', 'quantity', 'receipt')) else 'unreadable'
                note = '加购页：' + '，'.join(filter(None, [facts.get('spec'), '数量 %s' % facts['quantity'] if facts.get('quantity') else None,
                                                        facts.get('receipt') or '未见成功提示']))
            else:
                request = {'subtask': 'READ_OFFERS' if section == 'offers' else 'DETAIL_OFFER_ENTRY',
                           'platform': reading['platform'], 'input_refs': [ref], 'product': {'title': reading['title']}}
                if section == 'detail':
                    request['_parallel_section'] = 'identity'
                try:
                    answer = self.engine.call('page_info', task_id, request, images=[str(path)], cancelled=lambda: not current())
                    data = answer.get('data') or {}
                except Exception:
                    data = {}
                if not current():
                    return
                page = data.get('page') or {}
                if (page.get('platform') != reading['platform'] or page.get('page_type') !=
                        ('OFFER_PANEL' if section == 'offers' else 'PRODUCT_DETAIL') or page.get('page_loaded') is False):
                    data = {}
                if section == 'detail':
                    found = data.get('details') or {}
                    if found.get('identity_supported') and (not facts.get('title') or
                            pages.matches_title(facts['title'], found.get('product_title'))):
                        facts.update(title=found.get('product_title') or facts.get('title'), shop=found.get('shop'),
                                     visible_attributes=found.get('configuration', []))
                    status = 'read' if facts.get('title') else 'unreadable'
                    note = '详情页：' + ' · '.join(filter(None, [facts.get('title') or '商品标题待核', facts.get('shop'),
                        '、'.join(v['value'] for v in facts.get('visible_attributes', []) if v.get('value'))]))
                else:
                    words = self._frame_words(frame)
                    observed = pages.panel_terms({}, words)
                    offers = {o['text']: o for o in native['offers'] + observed}
                    for item in (data.get('discount') or {}).get('offers', []):
                        raw = (item.get('source_text') or '').strip()
                        if raw and item.get('evidence_ref') == ref and pages.TERM.search(raw):
                            offers.setdefault(raw[:200], {'text': raw[:200], 'state': item.get('state')})
                    empty = native['empty'] or any(pages.EMPTY_OFFERS.fullmatch(r.get('text', '').strip()) for r in words)
                    facts = {'offers': list(offers.values())[:24]}
                    status = 'read' if offers else 'empty' if empty else 'unreadable'
                    note = '优惠明细：' + ('；'.join(list(offers)[:4]) if offers else '暂无可用优惠' if empty else '本张图未读清金额或条件')
            with self._condition:
                if not current():
                    return
                task = self.store.get_task(task_id)
                context = task['context']
                item = context['guided_readings'][side][section]
                item.update(state=status, facts=facts, note=note)
                patch = {'context': context}
                project(context, patch, task)
                self.store.update_task(task_id, patch)
                self.store.event(task_id, 'GUIDED_READING_READY', message=note,
                                 duration_ms=round((time.monotonic() - start)*1000),
                                 data={'section': section, 'side': side, 'frame_ref': ref, 'status': status})
                guide = context['guided']
                if (section == 'cart' and status == 'read' and guide.get('cart_frame_ref') == ref
                        and guide['step'] == 'cart_review' and task['status'] == 'HUMAN_WAIT'):
                    self._renew(task_id)
                    guide.update(step='finish', message='已从购物车截图核实报价')
                    self.store.update_task(task_id, {'context': context, 'status': 'QUEUED', 'manual_request': None})
                    if self._active_task_id != task_id and task_id not in self._queue:
                        self._queue.append(task_id)
                    self._condition.notify_all()
        except Exception:
            with self._condition:
                if current():
                    task = self.store.get_task(task_id)
                    context = task['context']
                    item = context['guided_readings'][side][section]
                    if item['state'] == 'pending':
                        label = {'detail': '商品详情', 'offers': '优惠明细', 'add': '加购页', 'cart': '购物车'}[section]
                        item.update(state='unreadable', note=label + '图片未读清，已保留界面文字。',
                                    facts=item['native']['facts'] if section == 'cart' else item['native'])
                        patch = {'context': context}
                        project(context, patch, task)
                        self.store.update_task(task_id, patch)
                        self.store.event(task_id, 'GUIDED_READING_READY', message=item['note'],
                                         data={'section': section, 'frame_ref': ref, 'status': 'unreadable'})
        finally:
            with self._condition:
                self._reading_jobs.discard(key)
