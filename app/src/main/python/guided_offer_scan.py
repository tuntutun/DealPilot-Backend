"""Collect visible offer screens while this handoff owns the phone."""
import hashlib

import guided_pages as pages


def surface_name(observation):
    heading = pages.panel_heading(observation)
    if heading:
        return pages.label(heading)
    if observation.get('visual_breakdown') or pages.breakdown(pages.texts(observation)):
        return '商品优惠明细'
    if pages.page(observation) == 'OFFER_PANEL':
        return '优惠面板'
    return None


def viewport(observation, frame):
    heading = pages.panel_heading(observation)
    top = heading['bounds'][3] if heading else int(observation['height'] * .13)
    lines = [(pages.label(n), n['bounds'][1]//12) for n in observation['targets']
             if top <= n['center'][1] <= observation['height']*.91 and pages.label(n)]
    pixels = b''
    if frame:
        try:
            from PIL import Image
            with Image.open(frame['screenshot_path']) as im:
                w, h = im.size
                if w >= 32 and h >= 48:
                    crop = im.crop((w//15, min(int(h*.76), int(top*h/observation['height'])), w*14//15, h*90//100))
                    pixels = bytes(x//16 for x in crop.convert('L').resize((48, 64)).getdata())
        except (OSError, ValueError, ImportError):
            pass
    return hashlib.sha256(repr(lines).encode() + pixels).hexdigest()


class OfferScan:
    def __init__(self, runtime, task_id, context, generation):
        self.runtime, self.args = runtime, (task_id, context, generation)
        self.guide = context['guided']
        self.package = None
        self.visited = set()
        self.root_entry = None
        self.pages_seen = 0
        self.issues = []

    def read(self):
        observation = self.runtime._guide_read(*self.args)
        if self.package and observation['package'] != self.package:
            self.runtime._guide_block(*self.args, '已离开购物平台，已保留本次交接读到的内容。')
        return observation

    def capture(self, observation, scope, section='offers'):
        return self.runtime._handoff_frame(*self.args, observation, section, scope=scope)

    def action(self, observation, action, key):
        return self.runtime._guide_action(*self.args, observation, action, key=key)

    def after(self, predicate):
        observation = self.runtime._guide_after(*self.args, lambda o: o['package'] != self.package or predicate(o))
        if observation['package'] != self.package:
            self.runtime._guide_block(*self.args, '已离开购物平台，已保留本次交接读到的内容。')
        return observation

    def probe(self, observation, scope):
        """Sparse WebViews need one local text read to distinguish inline details from the product."""
        if observation['package'] != self.package or pages.page(observation) not in {'PRODUCT_DETAIL', 'OFFER_PANEL'}:
            return observation, None
        observation, frame = self.capture(observation, scope)
        if frame and observation['package'] == self.package and not surface_name(observation):
            words = self.runtime._frame_words(frame)
            if pages.breakdown([r.get('text', '') for r in words]):
                observation = {**observation, 'visual_breakdown': True}
        return observation, frame

    def find(self, observation, frame):
        for i in range(3):
            if observation['package'] != self.package or pages.page(observation) != 'PRODUCT_DETAIL':
                break
            title = pages.detail_title(observation, self.guide['query'])
            if self.guide.get('title') and title and not pages.matches_title(self.guide['title'], title):
                break
            action = pages.offer_action(observation, bool(frame))
            words = []
            if not action and frame:
                words = self.runtime._frame_words(frame)
                if pages.breakdown([r.get('text', '') for r in words]):
                    return {**observation, 'visual_breakdown': True}, frame
                action = pages.offer_text_action(observation, words)
            if action:
                current = self.read()
                if current['package'] != self.package or pages.page(current) != 'PRODUCT_DETAIL':
                    return current, None
                fresh_title = pages.detail_title(current, self.guide['query'])
                if title and fresh_title and not pages.matches_title(title, fresh_title):
                    break
                rebound = pages.offer_action(current, bool(frame)) or pages.offer_text_action(current, words)
                if not pages.same_control(observation, action, current, rebound):
                    break
                self.root_entry = next((name for name, n in pages.browse_links(current).items()
                                        if n['id'] == rebound['target_id']), None)
                if self.action(current, rebound, 'OPEN_DISCOUNT_PANEL'):
                    current = self.after(lambda o: bool(surface_name(o)))
                if current['package'] == self.package and not surface_name(current):
                    return self.probe(current, 'offer-open-check')
                return current, None
            if i == 2 or pages.at_bottom(observation):
                break
            move = pages.scroll_action(observation, 'FIND_OFFER_ENTRY')
            if not self.action(observation, move, 'find-offers-%d' % i):
                break
            before = viewport(observation, None)
            current = self.after(lambda o: viewport(o, None) != before or bool(surface_name(o)))
            if current['package'] != self.package or pages.page(current) not in {'OFFER_PANEL', 'PRODUCT_DETAIL'}:
                return current, None
            observation, frame = self.probe(current, 'find-offer-%d' % i)
            if surface_name(observation) or viewport(observation, None) == before:
                break
        return observation, frame

    def save(self, observation, frame, route, signature):
        evidence = self.guide.setdefault('offer_evidence', [])
        if any(e['route'] == route and e.get('signature') == signature for e in evidence):
            return
        offers = pages.panel_terms(observation, [])
        empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in pages.texts(observation))
        if not frame:
            self.issues.append('有一屏未能截图')
            native = self.guide.setdefault('offer_text_only', [])
            native.extend(o for o in offers if o not in native)
            self.guide['offers'] = native
            self.guide['offer_status'] = 'partial'
            return
        ref = frame['observation_id']
        self.guide['offer_ref'] = ref
        evidence.append({'ref': ref, 'url': frame['screenshot_url'], 'route': route, 'signature': signature})
        self.guide['message'] = '正在浏览%s，已保存 %d 张优惠图。收集完成后可以加购。' % (route, len(evidence))
        self.runtime._queue_reading(*self.args, 'offers', frame, {'offers': offers, 'empty': empty})

    def browse(self, observation, route, frame=None, parent=None):
        seen = set()
        section = surface_name(observation)
        while observation['package'] == self.package and surface_name(observation) == section and section:
            if self.pages_seen >= 32:
                self.issues.append('已到单次浏览上限，后续内容待核')
                break
            if frame is None:
                observation, frame = self.probe(observation, 'offer:%s:%d' % (route, len(seen)))
            if observation['package'] != self.package or surface_name(observation) != section:
                self.issues.append('优惠页面已切换')
                break
            signature = viewport(observation, frame)
            if signature in seen:
                if not pages.at_bottom(observation):
                    self.issues.append('滑动后内容未变化，未见页底标记')
                break
            seen.add(signature)
            self.pages_seen += 1
            self.save(observation, frame, route, signature)
            if not frame:
                break
            for name in list(pages.browse_links(observation)):
                branch = route + ' / ' + name
                if branch in self.visited or name in route.split(' / ') or name in {section, parent}:
                    continue
                self.visited.add(branch)
                node = pages.browse_links(observation).get(name)
                if not self.action(observation, pages.tap(node, 'OPEN_OFFER_SECTION', name), 'offer-section:'+branch):
                    self.issues.append(name + '未能打开')
                    observation = self.read()
                    continue
                child = self.after(lambda o: surface_name(o) != section or any(
                    pages.label(n) == name and n.get('selected') for n in o['targets']))
                changed_tab = any(pages.label(n) == name and n.get('selected') for n in child['targets'])
                child_name = surface_name(child)
                if child['package'] != self.package or not child_name:
                    self.issues.append(name + '打开后的页面未核实')
                    return child
                if child_name == section and not changed_tab:
                    self.issues.append(name + '打开后的页面未核实')
                    observation = child
                    continue
                child = self.browse(child, route + ' / ' + name, parent=section)
                if child['package'] != self.package or surface_name(child) != child_name:
                    return child
                node = pages.browse_links(child).get(section) if changed_tab else None
                if not node and changed_tab:
                    previous = next((pages.label(n) for n in observation['targets'] if n.get('selected')), '')
                    node = pages.browse_links(child).get(previous)
                node = node or pages.close_control(child)
                if not self.action(child, pages.tap(node, 'CLOSE_OFFER_VIEW', '回到优惠明细'), 'offer-return:'+branch):
                    self.issues.append('无法回到上一层继续浏览')
                    return child
                observation = self.after(lambda o: surface_name(o) == section and not any(
                    pages.label(n) == name and n.get('selected') for n in o['targets']))
                if observation['package'] != self.package or surface_name(observation) != section or (
                        changed_tab and any(pages.label(n) == name and n.get('selected') for n in observation['targets'])):
                    self.issues.append('返回后未核实原优惠页面')
                    return observation
            if pages.at_bottom(observation):
                break
            move = pages.scroll_action(observation, 'SCROLL_OFFER_CONTENT')
            if move and observation.get('visual_breakdown'):
                move['visual_offer_ref'] = frame['observation_id']
            if not self.action(observation, move, 'offer-scroll:'+route+':'+signature):
                self.issues.append('未能继续向下浏览')
                break
            self.runtime._pause(self.args[0], .30)
            observation, frame = self.probe(self.read(), 'offer:%s:%d' % (route, len(seen)))
        else:
            self.issues.append('页面已切换，余下内容待核')
        return observation

    def run(self, observation, frame):
        self.package = observation['package']
        extras = list(pages.browse_links(observation)) if pages.page(observation) == 'PRODUCT_DETAIL' else []
        if not surface_name(observation):
            observation, frame = self.find(observation, frame)
        name = surface_name(observation) if observation['package'] == self.package else None
        if name:
            current = self.browse(observation, name, frame)
            for extra in extras:
                if extra in {name, self.root_entry} or any(path.endswith(' / '+extra) for path in self.visited):
                    continue
                if current['package'] != self.package or not surface_name(current):
                    self.issues.append(extra + '未核实')
                    break
                close = pages.close_control(current)
                if not self.action(current, pages.tap(close, 'CLOSE_OFFER_VIEW', '关闭优惠面板'), 'detail-return:'+extra):
                    self.issues.append(extra + '未核实')
                    break
                detail = self.after(lambda o: pages.page(o) == 'PRODUCT_DETAIL' and not surface_name(o))
                title = pages.detail_title(detail, self.guide['query'])
                if (detail['package'] != self.package or pages.page(detail) != 'PRODUCT_DETAIL' or
                        not pages.matches_title(self.guide.get('title'), title)):
                    self.issues.append(extra + '未核实')
                    break
                link = pages.browse_links(detail).get(extra)
                if not self.action(detail, pages.tap(link, 'OPEN_DISCOUNT_PANEL', extra), 'detail-section:'+extra):
                    self.issues.append(extra + '未能打开')
                    break
                current = self.after(lambda o: bool(surface_name(o)))
                if current['package'] != self.package or not surface_name(current):
                    self.issues.append(extra + '打开后的页面未核实')
                    break
                current = self.browse(current, extra)

        else:
            self.issues.append('未核实到展开的优惠明细')
        count = len(self.guide.get('offer_evidence', []))
        coverage = '已保存 %s 张优惠截图' % count
        coverage += '。' + '。'.join(dict.fromkeys(self.issues)) if self.issues else '，已浏览至页底'
        self.guide.update(offer_coverage_note=coverage, offer_coverage='partial' if self.issues else 'complete')
        if not count and not self.guide.get('offer_text_only'):
            self.guide['offer_status'] = 'unopened'
        self.runtime.store.event(self.args[0], 'GUIDED_OFFER_COVERAGE', message=coverage,
                                 data={'frames': count, 'coverage': self.guide['offer_coverage']})
        return coverage
