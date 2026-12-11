"""Collect visible offer screens while this handoff owns the phone."""
import hashlib
import uuid

import guided_pages as pages
import guided_offer_surface as viewer
from guided_offer_semantic import SemanticOfferBrowse, page_kind, image_signature, complete as semantic_complete

OPEN_WAITS = (.25, .45, .8)


def surface_name(observation):
    if observation.get('offer_surface'):
        return observation['offer_surface']['name']
    heading = pages.panel_heading(observation)
    if heading:
        return pages.label(heading)
    if observation.get('visual_breakdown') or pages.breakdown(pages.texts(observation)):
        return '商品优惠明细'
    if pages.page(observation) == 'OFFER_PANEL':
        return '优惠面板'
    if page_kind(observation) == 'OFFER_PANEL':
        return '优惠内容'
    return None


def viewport(observation, frame):
    bound = viewer.signature(observation, frame)
    if bound:
        return bound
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


# The cart total is already read from OCR. Finding or auditing the cart's detail
# viewer by model cost 14.4 s in the 0.5.71 run and changed no quote; an entry the
# rules miss is recorded as 待核 instead.
USE_MODEL_IN_CART = False
# Missing native/OCR captions get one bounded read-only image proposal and its
# fresh-image verification. No purchase/claim control is authorized by this flag.
USE_MODEL_FOR_MISSING_ENTRY = True
MISSING_ENTRY_INSPECTIONS = 2


class OfferScan:
    def __init__(self, runtime, task_id, context, generation, scope='detail'):
        self.runtime, self.args = runtime, (task_id, context, generation)
        self.guide = context['guided']
        self.package = None
        self.visited = set()
        self.root_entry = None
        self.pages_seen = 0
        self.issues = []
        self.scope = scope
        self.observation = None
        self.completed_routes = set()
        self.expanded_routes = {}
        self.expansion_gaps = set()
        self.tab_coverage = {}
        self.cart_capture = None
        self.cart_probe_count = 0
        self.identity_conflict = False
        self.semantic = SemanticOfferBrowse(runtime,task_id,context,generation)
        self.last_frame = None
        self.saved_image_signatures = set()
        # A drawer drawn as a web layer leaves the product page in the accessibility
        # tree; once one was seen, only a fresh picture can show it has closed.
        self.seen_visual_drawer = False
        self.entry_result = None
        self.opened_surface = False
        self.needs_manual_recovery = False
        # Per-run telemetry only: an old receipt or a model inspection is not
        # evidence that this scan opened the viewer.
        self.entry_actions = []
        self.entry_mode = None
        self.batch_open = None

    def complete_route(self, route):
        if route not in self.expansion_gaps:
            self.completed_routes.add(route)

    def product_changed(self, observation, expected=None):
        """Reject a known different detail product, including a title behind its drawer."""
        if self.scope != 'detail':
            return False  # A user-owned cart can legitimately contain multiple products.
        if self.identity_conflict:
            return True
        # In a drawer, only explicit title anchors count. Coupon text matching a
        # search word is not a product title, and a hidden title remains unknown.
        query = self.guide.get('query', '') if pages.page(observation) == 'PRODUCT_DETAIL' and not surface_name(observation) else ''
        title = pages.detail_title(observation, query)
        # Keep the same live title source used to bind the detail page. The
        # image navigator transcribes badges/OCR and must not replace an
        # available native title merely because it also proposes an entry.
        # This is deliberately local to read-only offers, not fuzzy matching
        # shared with claiming, selecting a SKU, or adding to the cart.
        semantic = observation.get('semantic_offer') or {}
        if (not title and page_kind(observation)=='PRODUCT_DETAIL'
                and semantic.get('valid') is True
                and semantic.get('frame_ref') == observation.get('observation_id')):
            title = semantic.get('product_title')
        if title and any(anchor and not pages.matches_title(anchor, title)
                         for anchor in (self.guide.get('title'), expected)):
            self.identity_conflict = True
            self.issues.append('商品已变化，已停止本次优惠采集，请回到原商品后重试')
        return self.identity_conflict

    def read(self):
        observation = self.runtime._guide_read(*self.args)
        if self.package and observation['package'] != self.package:
            self.runtime._guide_block(*self.args, '已离开购物平台，已保留本次交接读到的内容。')
        self.product_changed(observation)
        return observation

    def capture(self, observation, scope, section='offers', readonly_offer=False):
        prefix = '' if self.scope == 'detail' else self.scope + ':'
        from dealpilot_algorithm.guided_contract import execution_contract
        original_title = pages.detail_title(observation, self.guide.get('query', '') if not surface_name(observation) else '')
        attempts = execution_contract()['retry']['max_attempts']
        for attempt in range(attempts):
            if self.product_changed(observation, original_title):
                return observation, None
            observation, frame = self.runtime._handoff_frame(*self.args, observation, section,
                scope=prefix + scope + (':retry:%d' % attempt if attempt else ''),
                **({'readonly_offer':True} if readonly_offer else {}))
            if frame:
                self.last_frame = frame
            if self.product_changed(observation, original_title):
                return observation, None
            if frame or readonly_offer or observation['package'] != self.package or pages.page(observation) not in {'PRODUCT_DETAIL', 'OFFER_PANEL', 'CART'}:
                return observation, frame
            if attempt == attempts - 1:
                return observation, None
            self.runtime._pause(self.args[0], .25)
            # A rejected capture may still hold the old text snapshot. Re-read
            # before retrying; never keep comparing fresh pixels to stale text.
            observation = self.read()
        return observation, None

    def action(self, observation, action, key):
        if self.product_changed(observation):
            return False
        prefix = '' if self.scope == 'detail' else self.scope + ':'
        previous = self.guide.get('last_offer_action')
        accepted = self.runtime._guide_action(*self.args, observation, action, key=prefix + key)
        intent = (action or {}).get('native_intent')
        origin = ('native' if intent == 'OPEN_DISCOUNT_PANEL' else
                  'visual' if intent == 'BROWSE_OFFER_READONLY' and
                  (action.get('readonly_offer') or {}).get('purpose') == 'OPEN_OFFERS' else None)
        if origin:
            receipt = self.guide.get('last_offer_action') or {}
            bound = (receipt is not previous and receipt.get('key') == prefix + key
                     and receipt.get('source') == observation.get('observation_id')
                     and receipt.get('intent') == intent)
            self.entry_actions.append({'origin': origin, 'key': prefix + key,
                'source': observation.get('observation_id'),
                'confirmed': bool(bound and accepted is True and receipt.get('accepted') is True
                                  and receipt.get('sent') is True)})
        return accepted

    def note_entry_surface(self, observation):
        """Attribute an observed viewer without changing its existing page proof."""
        if self.entry_mode is not None:
            return
        if not self.entry_actions:
            self.entry_mode = 'already_open'
            return
        entry = self.entry_actions[-1]
        fresh = bool(observation.get('observation_id') and entry['source']
                     and observation['observation_id'] != entry['source'])
        self.entry_mode = ('native_action_verified' if entry['origin'] == 'native'
                           and entry['confirmed'] and fresh else 'unknown')

    def note_visual_entry_verified(self, entry, observation):
        # Only called after the existing semantic transition verifier succeeds.
        # Expansion/tab actions and mere inspections never count as opening.
        if entry['action']['readonly_offer']['purpose'] != 'OPEN_OFFERS':
            return
        receipt_key = entry.get('receipt_key', entry['key'])
        confirmed = any(action['origin'] == 'visual' and action['key'] == receipt_key
                        and action['source'] == entry['frame_ref'] and action['confirmed']
                        and observation.get('observation_id')
                        and observation['observation_id'] != action['source']
                        for action in self.entry_actions)
        self.entry_mode = 'visual_action_verified' if confirmed else 'unknown'

    def after(self, predicate, waits=None):
        observation = self.runtime._guide_after(*self.args, lambda o: o['package'] != self.package or predicate(o), waits)
        if observation['package'] != self.package:
            self.runtime._guide_block(*self.args, '已离开购物平台，已保留本次交接读到的内容。')
        self.product_changed(observation)
        return observation

    def probe(self, observation, scope):
        """Sparse WebViews need one local text read to distinguish inline details from the product."""
        from guided_user_cart import same_capture
        cart_bound = self.cart_capture and same_capture(self.cart_capture, observation.get('native_state'))
        if observation['package'] != self.package or (not cart_bound and pages.page(observation) not in {'PRODUCT_DETAIL', 'OFFER_PANEL'}):
            return observation, None
        if cart_bound:
            self.cart_probe_count += 1
            scope += ':cart-live:%d' % self.cart_probe_count
        observation, frame = self.capture(observation, scope)
        if frame and observation['package'] == self.package and not surface_name(observation):
            words = self.runtime._frame_words(frame)
            if pages.breakdown([r.get('text', '') for r in words]):
                observation = {**observation, 'visual_breakdown': True}
        if frame:
            if cart_bound:
                observation = {**observation, 'cart_offer_probe': True}
            observation = viewer.bind(observation, frame, self.runtime._frame_words(frame))
            self.seen_visual_drawer = self.seen_visual_drawer or bool(observation.get('offer_surface'))
            if cart_bound and not surface_name(observation) and pages.cart_photo_kind(frame,self.runtime._frame_words(frame)) == 'cart_screenshot':
                observation = {**observation, 'verified_cart_photo': True}
        return observation, frame

    def frame_bound(self, observation, scope):
        """Picture the screen whatever the native page type says, then bind a visible viewer.

        JD's offer drawer leaves the native tree as an UNKNOWN page, which probe()
        never pictures; 0.5.109 then fell back to the model and left the drawer open.
        """
        observation, frame = self.capture(observation, scope)
        if frame and observation['package'] == self.package:
            observation = viewer.bind(observation, frame, self.runtime._frame_words(frame))
            self.seen_visual_drawer = self.seen_visual_drawer or bool(observation.get('offer_surface'))
        return observation, frame

    def entry_diagnostic(self, observation, frame, reason, action=None, previous=None, rebound=None):
        """Record only entry controls, not the product title or the whole screen."""
        def control(view, proposal):
            if not proposal:
                return None
            node=next((n for n in view.get('targets',[]) if n['id']==proposal.get('target_id')),None)
            return {'id':proposal.get('target_id'), 'text':pages.label(node) if node else proposal.get('target_text'),
                    'bounds':node.get('bounds') if node else None}
        candidates=[{'id':n['id'],'text':pages.label(n),'bounds':n['bounds']}
                    for n in observation.get('targets',[]) if pages.label(n) in pages.ENTRY][:8]
        # Absence counts only when the rules also read a current picture (OCR entries).
        self.entry_result = reason if reason != 'entry_not_found' or (
            frame and frame.get('observation_id') == observation.get('observation_id')) else 'entry_not_found_unpictured'
        data={'scope':self.scope, 'source':observation.get('observation_id'),
              'frame_ref':(frame or {}).get('observation_id'), 'page':pages.page(observation),
              'frame_current':bool(frame and frame.get('observation_id')==observation.get('observation_id')),
              'reason':reason, 'candidates':candidates,
              'action':control(previous or observation,action), 'rebound':control(observation,rebound)}
        if previous:
            data['previous_source']=previous.get('observation_id')
        if reason=='action_rejected':
            receipt=self.guide.get('last_offer_action') or {}
            data['receipt']={k:receipt.get(k) for k in ('key','sent','accepted','error')}
        self.runtime.store.event(self.args[0],'GUIDED_OFFER_ENTRY_DIAGNOSTIC',
                                 message='优惠入口尚未打开，已记录定位原因',data=data)

    def find(self, observation, frame):
        prior = self.guide.get('last_offer_action') or {}
        entry_key = 'OPEN_DISCOUNT_PANEL'
        # A new explicit retry may replace only a proven-unsent entry request.
        # Keep sent/uncertain receipts reserved, even across user handoffs.
        if (self.guide.get('step') == 'picture_offers' and self.guide.get('command_id')
                and prior.get('intent') == entry_key and prior.get('sent') is False
                and prior.get('accepted') is False):
            entry_key += ':handoff:' + self.guide['command_id']
        obscured_retried = False
        for i in range(3):
            if self.product_changed(observation):
                self.entry_diagnostic(observation,frame,'identity_changed')
                return observation, None
            if observation['package'] != self.package or pages.page(observation) != 'PRODUCT_DETAIL':
                self.entry_diagnostic(observation,frame,'not_product_detail')
                break
            title = pages.detail_title(observation, self.guide['query'])
            action = pages.offer_action(observation, bool(frame))
            words = []
            jd_ocr_entry = False
            if not action and frame:
                words = self.runtime._frame_words(frame)
                if pages.breakdown([r.get('text', '') for r in words]):
                    # A manually opened WebView can leave the native detail tree
                    # unchanged. Bind its actual modal/close bounds before run()
                    # decides whether this frame enters browse/save. A name alone
                    # previously skipped both browsing and semantic recovery.
                    return viewer.bind(observation, frame, words), frame
                action = pages.offer_text_action(observation, words)
                jd_ocr_entry = bool(action and observation['package']=='com.jingdong.app.mall')
                if jd_ocr_entry and (not frame.get('observation_id')
                        or frame['observation_id']!=observation.get('observation_id')):
                    self.entry_diagnostic(observation,frame,'stale_entry_frame',action)
                    break
            if action:
                current = self.read()
                if self.product_changed(current, title):
                    self.entry_diagnostic(current,frame,'identity_changed_after_read',action,observation)
                    return current, None
                if current['package'] != self.package or pages.page(current) != 'PRODUCT_DETAIL':
                    self.entry_diagnostic(current,frame,'page_changed_after_read',action,observation)
                    return current, None
                if jd_ocr_entry and not pages.same_capture_surface(observation,current):
                    self.entry_diagnostic(current,frame,'page_changed_after_read',action,observation)
                    return current,None
                rebound = pages.offer_action(current, bool(frame)) or pages.offer_text_action(current, words)
                if not pages.same_control(observation, action, current, rebound):
                    self.entry_diagnostic(current,frame,'control_changed',action,observation,rebound)
                    break
                self.root_entry = next((name for name, n in pages.browse_links(current).items()
                                        if n['id'] == rebound['target_id']), None)
                key=entry_key+(':retry:%d'%i if i else '')
                if self.action(current, rebound, key):
                    # Opaque drawers never show up in the native tree, so a long
                    # native wait only delays the image probe below (~3.5 s observed).
                    current = self.after(lambda o: bool(surface_name(o)), OPEN_WAITS)
                else:
                    receipt=self.guide.get('last_offer_action') or {}
                    full_key=('' if self.scope=='detail' else self.scope+':')+key
                    obscured = receipt.get('error') == 'input_point_obscured'
                    if (i<2 and receipt.get('key')==full_key and receipt.get('source')==current.get('observation_id')
                            and receipt.get('sent') is False and receipt.get('error') in
                            {'guided_page_changed','page_state_changed','target_changed','input_point_obscured'}
                            and (not obscured or not obscured_retried)):
                        self.runtime.store.event(self.args[0],'GUIDED_OFFER_RELOCATE',
                            message='优惠点击尚未发送，重新读取页面并定位入口',
                            data={'attempt':i+1,'source':current['observation_id'],'error':receipt['error']})
                        self.runtime._pause(self.args[0],.25)
                        observation=self.read();frame=None
                        if self.product_changed(observation, title):
                            self.entry_diagnostic(observation,frame,'identity_changed_after_retry')
                            return observation,None
                        if surface_name(observation):return observation,None
                        if obscured:
                            # One fresh-picture relocation only. Native still has
                            # to prove the target is unobscured before sending.
                            obscured_retried = True
                            observation, frame = self.probe(observation, 'offer-obscured-retry:' + uuid.uuid4().hex)
                            if not frame:
                                self.entry_diagnostic(observation, frame, 'obscured_retry_unpictured')
                                return observation, None
                            if surface_name(observation):return observation,frame
                        continue
                    self.entry_diagnostic(current,frame,'action_rejected',action,observation,rebound)
                if self.product_changed(current, title):
                    self.entry_diagnostic(current,frame,'identity_changed_after_action',action,observation,rebound)
                    return current,None
                if current['package'] == self.package and not surface_name(current):
                    checked,checked_frame=self.probe(current, 'offer-open-check')
                    if not surface_name(checked) and checked['package'] == self.package:
                        # JD's drawer slides in; 0.5.107 pictured the page beneath it once.
                        self.runtime._pause(self.args[0], .6)
                        checked,checked_frame=self.frame_bound(self.read(), 'offer-open-recheck')
                    if not surface_name(checked):
                        self.entry_diagnostic(checked,checked_frame or frame,'opened_surface_unconfirmed',action,observation)
                    return checked,checked_frame
                return current, None
            self.entry_diagnostic(observation,frame,'entry_not_found')
            break  # Entry search never scrolls the underlying product detail.
        return observation, frame

    def save(self, observation, frame, route, signature, force=False):
        if self.product_changed(observation):
            return
        self.note_entry_surface(observation)
        self.opened_surface = True
        evidence = self.guide.setdefault('offer_evidence', [])
        if any(e['route'] == route and e.get('scope', 'detail') == self.scope
               and (e.get('ref') == (frame or {}).get('observation_id') or not force and e.get('signature') == signature)
               for e in evidence):
            return
        offers = pages.panel_terms(observation, [])
        empty = any(pages.EMPTY_OFFERS.fullmatch(s) for s in pages.texts(observation))
        if not frame:
            self.issues.append('有一屏未能截图')
            native = self.guide.setdefault('offer_text_only', [])
            native.extend(o for o in offers if o not in native)
            self.guide['offers'] = []
            self.guide['offer_status'] = 'partial'
            return
        ref = frame['observation_id']
        self.last_frame = frame
        digest=image_signature(frame)
        if digest:self.saved_image_signatures.add(digest)
        self.guide['offer_ref'] = ref
        tabs=viewer.tabs(observation,frame,self.runtime._frame_words(frame))
        selected=tabs.get('selected') if tabs else None
        evidence.append({'ref': ref, 'url': frame['screenshot_url'], 'route': route, 'signature': signature, 'scope': self.scope,
                         'tab':selected, 'tab_selection_verified':bool(selected),'image_signature':digest})
        self.guide['message'] = '正在浏览%s，已保存 %d 张优惠图。' % (route, len(evidence))
        side = str((self.args[1].get('runtime') or {}).get('side') or 'source').lower()
        if not self.batch_open and callable(getattr(self.runtime, 'open_offer_scan', None)):
            self.runtime.open_offer_scan(self.args[0], side, self.scope)
            self.batch_open = side
        self.runtime._queue_reading(*self.args, 'offers', frame, {'offers': offers, 'empty': empty, 'surface': observation.get('offer_surface'),
                                                                 'batch_scope': self.scope if self.batch_open else None,
                                                                 'viewer_name': surface_name(observation)})

    def close_batch(self):
        """Hand every screen saved by this scan to one background text read."""
        side, self.batch_open = self.batch_open, None
        if side:
            self.runtime.close_offer_scan(self.args[0], side, self.scope)

    def note_unreviewed_history(self):
        """A last-screen audit cannot certify other saved screens by tab metadata."""
        evidence=[e for e in self.guide.get('offer_evidence',[]) if e.get('scope','detail')==self.scope]
        inspected=[data for data in self.semantic.state['inspections'].values() if data.get('valid')]
        refs={data.get('frame_ref') for data in inspected}
        digests={data.get('image_digest') for data in inspected if data.get('image_digest')}
        pending=[e['ref'] for e in evidence if e['ref'] not in refs
                 and (not e.get('image_signature') or e['image_signature'] not in digests)]
        # One known native viewer retains its existing page proof. Multiple
        # distinct frames need explicit image review, not stationary-scroll or
        # old tab-completed metadata. This records a gap without another action.
        distinct={e.get('image_signature') or e['ref'] for e in evidence}
        if pending and len(distinct)>1:
            note='其他已存页面完整性未逐页核实'
            if note not in self.issues:self.issues.append(note)
            self.guide.setdefault('offer_unreviewed_frames',{})[self.scope]=pending

    def semantic_flow(self, observation, frame=None, allow_legacy=False):
        observation = self._semantic_flow(observation, frame, allow_legacy)
        data = observation.get('semantic_offer') or {}
        if (data.get('valid') and data.get('page_kind') == 'OFFER_PANEL' and data.get('boundary') == 'CONTINUES'
                and observation.get('package') == self.package and not self.semantic.state.get('stopped')):
            observation = self.readonly_scroll(observation, data)
        return observation

    def readonly_scroll(self, observation, data, limit=4):
        """Scroll a popup that exposes no native nodes, without asking the model again.

        0.6.1 JD: the detail offer popup (2 native nodes) said "可再享优惠" was
        cut off, but the read-only path could only tap. Each swipe is bound to a
        fresh read-only capture, stays inside the model's offer regions, and
        stops when the measured movement stalls.
        """
        regions = [r['bounds'] for r in data.get('offer_regions') or [] if isinstance(r.get('bounds'), list)]
        w, h = observation.get('width'), observation.get('height')
        if not regions or not w or not h:
            return observation
        l, t = max(0, min(b[0] for b in regions)), max(int(h * .15), min(b[1] for b in regions))
        r, b = min(w, max(b[2] for b in regions)), min(int(h * .92), max(b[3] for b in regions))
        if r - l < w * .3 or b - t < h * .15:
            return observation
        x, y1, y2 = (l + r) // 2, int(t + (b - t) * .8), int(t + (b - t) * .2)
        previous = None
        for step in range(limit + 1):
            observation, frame = self.capture(observation, 'semantic-scroll:%d' % step, readonly_offer=True)
            if not frame:
                self.issues.append('优惠弹窗滑动后未能截图，后续内容待核')
                return observation
            if previous is not None:
                shift = viewer.content_shift(previous, frame, [l, t, r, b], y1 - y2)
                self.runtime.store.event(self.args[0], 'GUIDED_OFFER_SCROLL_MEASURED', message='已测量优惠弹窗滑动距离',
                    data={'frame_ref': frame['observation_id'], 'requested_px': y1 - y2, 'readonly': True,
                          'shift_px': (shift or {}).get('shift_px'), 'match_error': (shift or {}).get('error'),
                          'scroll_events': (observation.get('native_state') or {}).get('scrollSinceGesture'),
                          'package': observation.get('package')})
                if viewer.scroll_stalled(shift, y1 - y2):
                    if abs(shift['shift_px']) > 4 and image_signature(frame) not in self.saved_image_signatures:
                        self.save(observation, frame, '优惠只读浏览', viewport(observation, frame), force=True)
                    self.runtime.store.event(self.args[0], 'GUIDED_OFFER_END', message='优惠弹窗已到底',
                        data={'frame_ref': frame['observation_id'], 'basis': 'readonly_scroll_stalled',
                              'shift_px': shift['shift_px'], 'requested_px': y1 - y2})
                    return observation
            if image_signature(frame) not in self.saved_image_signatures:
                self.save(observation, frame, '优惠只读浏览', viewport(observation, frame), force=True)
            if step == limit:
                break
            action = {'type': 'swipe', 'native_intent': 'SCROLL_OFFER_READONLY', 'target_text': '浏览优惠弹窗',
                      'x1': x, 'x2': x, 'y1': y1, 'y2': y2, 'duration_ms': 410,
                      'readonly_offer': {'frame_ref': frame['observation_id'], 'handoff_id': self.semantic.command,
                                         'bounds': [l, t, r, b], 'purpose': 'SCROLL_CONTENT'}}
            if not self.action(observation, action, 'semantic-scroll:%s:%d' % (frame['observation_id'], step)):
                self.issues.append('优惠弹窗未能继续向下浏览，后续内容待核')
                return observation
            self.runtime._pause(self.args[0], .35)
            previous = frame
            observation = self.read() if self.scope == 'detail' else (self.optional_cart_current() or observation)
            if observation.get('package') != self.package:
                return observation
        self.issues.append('优惠弹窗已达单次浏览上限，后续内容待核')
        return observation

    def _semantic_flow(self, observation, frame=None, allow_legacy=False):
        """Fallback for an unknown page/entry or an unproven end of known browsing."""
        if not (frame and (observation.get('semantic_offer') or {}).get('frame_ref')==frame.get('observation_id')):
            observation,frame=self.capture(observation,'semantic-inspect',readonly_offer=True)
        if not frame:
            self.issues.append('当前优惠页面未能保存新图，展开状态待核')
            return observation
        coverage={'tabs':self.tab_coverage,'completed_routes':sorted(self.completed_routes),
                  'issues':list(self.issues),'saved_frames':[
                      {k:e.get(k) for k in ('ref','route','tab','tab_selection_verified')}
                      for e in self.guide.get('offer_evidence',[]) if e.get('scope','detail')==self.scope]}
        purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION']
        observation=self.semantic.inspect(observation,frame,coverage=coverage,purposes=purposes)
        for _ in range(3):  # Inspection plus at most two dispatches in this handoff.
            data=observation.get('semantic_offer') or {}
            if self.product_changed(observation):return observation
            if not data.get('valid'):
                self.issues.append('当前优惠区域或前后变化尚未核实')
                return observation
            if data.get('page_kind')=='OFFER_PANEL':
                if image_signature(frame) not in self.saved_image_signatures:
                    self.save(observation,frame,'优惠只读核实',viewport(observation,frame),force=True)
            if semantic_complete(data):return observation
            entry=self.semantic.reserve(observation,frame)
            if not entry:
                reason = (observation.get('semantic_offer') or {}).get('proposal_rejection')
                states = {a.get('state') for a in self.semantic.state['attempts']}
                if states.intersection({'pending', 'sent', 'unknown', 'unconfirmed'}):
                    self.issues.append('此前优惠点击的结果尚未核实，未重复点击，请确认页面后继续读取')
                elif 'rejected' in states:
                    self.issues.append('优惠点击未发送，当前页面或控件校验未通过，请手动展开后继续读取')
                elif not self.semantic.can_inspect() or len(self.semantic.state['attempts']) >= 2:
                    self.issues.append('本次自动浏览次数已用完，已保留截图，请手动展开后继续读取')
                elif data.get('image_digest') and any(a.get('digest') == data['image_digest']
                        for a in self.semantic.state['attempts']):
                    self.issues.append('当前画面已处理，未重复点击，请手动展开后继续读取')
                elif reason:
                    self.issues.append('已识别优惠区域，但建议动作与当前页面不符，未发送点击，请手动展开后继续读取')
                elif data.get('proposal'):
                    self.issues.append('已识别优惠入口，但未能核实当前按钮位置，未发送点击，请手动展开后继续读取')
                else:
                    self.issues.append('未找到可核实的优惠展开入口，请手动展开后继续读取')
                return observation
            before=frame
            entry['receipt_key']=('' if self.scope=='detail' else self.scope+':')+entry['key']
            accepted=self.action(observation,entry['action'],entry['key'])
            if not self.semantic.receipt(entry,accepted):
                self.issues.append('只读操作未确认发送结果，已停止且不会重放')
                return observation
            self.runtime._pause(self.args[0],.3)
            current=self.read() if self.scope=='detail' else self.optional_cart_current()
            if current is None:
                self.semantic.state['stopped']=True;self.semantic.persist()
                return observation
            if current['package']!=self.package:return current
            observation,frame=self.capture(current,'semantic-after:'+str(len(self.semantic.state['attempts'])),readonly_offer=True)
            if not frame:
                self.semantic.state['stopped']=True;self.semantic.persist()
                self.issues.append('操作后的优惠页面未能截图，结果待核且不重放')
                return observation
            observation=self.semantic.inspect(observation,frame,previous={
                'frame':before,'digest':entry['digest'],'action':entry['action']},coverage=coverage,purposes=purposes)
            if not self.semantic.verify(entry,before,observation,frame):
                if page_kind(observation)=='OFFER_PANEL':
                    self.save(observation,frame,'优惠操作后待核',viewport(observation,frame),force=True)
                self.issues.append('只读操作后的语义目的未证实，已保存画面待核')
                return observation
            self.note_visual_entry_verified(entry, observation)
            # A newly opened familiar viewer retains its established multi-tab
            # tour. This is allowed once, only after the generic open is proven.
            if (allow_legacy and entry['action']['readonly_offer']['purpose']=='OPEN_OFFERS'
                    and (observation.get('offer_surface') or pages.page(observation)=='OFFER_PANEL')):
                allow_legacy=False
                # A broad read-only capture cannot authorize legacy visual
                # controls. Re-establish the ordinary viewer's capture guard.
                ordinary_source=self.read()
                ordinary,ordinary_frame=self.probe(ordinary_source,'semantic-known-viewer:'+
                    str(ordinary_source.get('observation_id') or '')+':'+uuid.uuid4().hex)
                if not ordinary_frame or not surface_name(ordinary):
                    self.issues.append('新优惠面板尚未通过既有浏览证明，已保留图片')
                    return observation
                observation=self.browse(ordinary,surface_name(ordinary),ordinary_frame)
                observation,frame=self.capture(observation,'semantic-end-audit',readonly_offer=True)
                if not frame:
                    self.issues.append('优惠末屏未能截图确认完整性');return observation
                observation=self.semantic.inspect(observation,frame,coverage={
                    **coverage,'tabs':self.tab_coverage,'completed_routes':sorted(self.completed_routes),'issues':list(self.issues)},purposes=purposes)
        self.issues.append('已用完本次只读操作次数，未读内容待核')
        return observation

    def semantic_close(self,current,kind):
        """Optional explicit close, with the same budget and fresh-image proof."""
        if (self.semantic.state['stopped'] or len(self.semantic.state['attempts'])>=2
                or not self.semantic.can_inspect()):return False
        current,frame=self.capture(current,'semantic-close',readonly_offer=True)
        if not frame:return False
        current=self.semantic.inspect(current,frame,purposes=['CLOSE_VIEW'])
        entry=self.semantic.reserve(current,frame)
        if not entry or entry['action']['readonly_offer']['purpose']!='CLOSE_VIEW':return False
        entry['receipt_key']=('' if self.scope=='detail' else self.scope+':')+entry['key']
        accepted=self.action(current,entry['action'],entry['key'])
        if not self.semantic.receipt(entry,accepted):return False
        self.runtime._pause(self.args[0],.3)
        current_after=self.read() if self.scope=='detail' else self.optional_cart_current()
        if current_after is None:return False
        after,after_frame=self.capture(current_after,'semantic-close-after',readonly_offer=True)
        if not after_frame:return False
        after=self.semantic.inspect(after,after_frame,previous={
            'frame':frame,'digest':entry['digest'],'action':entry['action']},purposes=['CLOSE_VIEW'])
        self.observation=after
        return self.semantic.verify(entry,frame,after,after_frame) and page_kind(after)==kind

    def optional_cart_current(self,require_cart=False):
        """Optional offer work never changes an already saved quote's outcome."""
        from runtime import _Interrupted
        from guided_user_cart import same_capture
        task,context,generation=self.args
        try:
            current=self.runtime.device.observe(task,context['runtime'].get('serial'),
                guided=self.guide['platform'],picture=False,surface=self.guide['step'])
        except _Interrupted:
            raise
        except Exception:
            current=None
        self.runtime._check(task,generation)
        raw=(current or {}).get('native_state') or {}
        if (not current or current.get('ok') is not True or raw.get('screenReady') is not True
                or current.get('package')!=self.package or raw.get('protectedShop')
                or pages.page(current)=='PROTECTED' or require_cart and not
                same_capture(self.guide.get('cart_capture_binding'),raw)):
            self.issues.append('购物车优惠补读已暂停，已保存的合计不受影响')
            return None
        return current

    def scroll_move(self, observation, frame):
        """JD probes stay below the fixed tab strip and inside the actual viewer."""
        if observation['package'] != 'com.jingdong.app.mall':
            return viewer.scroll(observation) or pages.scroll_action(observation, 'SCROLL_OFFER_CONTENT')
        surface = observation.get('offer_surface')
        if surface and frame and surface.get('ref') == frame.get('observation_id'):
            content = surface.get('content_bounds')
            if not viewer.inside(content, surface['bounds']):
                return None
            left, top, right, bottom = content
            group = viewer.tabs(observation, frame, self.runtime._frame_words(frame))
            controls = (group or {}).get('controls') or {}
            if controls:
                top = max(top, max(box[3] for box in controls.values()) + int(frame['height']*.025))
            if bottom - top < frame['height']*.12:
                return None
            scoped = {**observation, 'offer_surface': {**surface, 'content_bounds': [left, top, right, bottom]}}
            return viewer.scroll(scoped)
        # Never fall back to the product's full-screen scroll container behind
        # an opaque drawer. A native scroll needs its own visible panel heading.
        heading, area = pages.panel_heading(observation), pages.scroll_area(observation)
        if (not heading or not area or area['bounds'][1] < heading['bounds'][3]
                or not area.get('native_target', {}).get('scrollForward')):
            return None
        return pages.scroll_action(observation, 'SCROLL_OFFER_CONTENT')

    def scroll_stalled(self, before, before_frame, after, frame, move, route):
        """Finish when the gesture barely moved the content (measured, not hashed).

        A tail of a few new pixels is still saved; an unmoved frame is not, so
        it is neither stored nor read again. Collapsed 店铺优惠 still blocks.
        """
        surface = before.get('offer_surface') or {}
        area = pages.scroll_area(before) or {}
        bounds = surface.get('content_bounds') or move.get('offer_bounds') or area.get('bounds')
        requested = (move.get('y1') or 0) - (move.get('y2') or 0)
        if not requested:
            return False
        shift = viewer.content_shift(before_frame, frame, bounds, requested)
        # Measured movement beside what the system reported (C2): tells whether
        # scroll events could replace the image comparison on each surface.
        self.runtime.store.event(self.args[0], 'GUIDED_OFFER_SCROLL_MEASURED', message='已测量优惠抽屉滑动距离',
            data={'frame_ref': frame['observation_id'], 'requested_px': requested,
                  'shift_px': (shift or {}).get('shift_px'), 'match_error': (shift or {}).get('error'),
                  'scroll_events': (after.get('native_state') or {}).get('scrollSinceGesture'),
                  'package': after.get('package')})
        if not viewer.scroll_stalled(shift, requested):
            return False
        if abs(shift['shift_px']) > 4:
            self.pages_seen += 1
            self.save(after, frame, route, viewport(after, frame), force=True)
        if viewer.cart_discount_state(after, self.runtime._frame_words(frame)) in {'collapsed', 'unknown'}:
            self.issues.append('金额明细中的店铺优惠尚未核实展开，已保留原图')
            return True
        self.runtime.store.event(self.args[0], 'GUIDED_OFFER_END', message='优惠抽屉已到底',
            data={'frame_ref': frame['observation_id'], 'basis': 'viewer_scroll_stalled',
                  'shift_px': shift['shift_px'], 'requested_px': requested, 'match_error': shift['error'],
                  'saved_tail': abs(shift['shift_px']) > 4, 'surface': after.get('offer_surface')})
        self.complete_route(route)
        return True

    def tab_after_scroll(self, before, before_frame, after, frame, route):
        """JD tabs are anchors in one scrollable drawer, not separate pages."""
        group=viewer.tabs(after,frame,self.runtime._frame_words(frame)) if frame else None
        selected=(group or {}).get('selected');previous=route.split(' / ')[-1]
        if selected==previous:
            return False
        saved_route=route.rsplit(' / ',1)[0]+' / '+(selected or '上滑后页签待核')
        if frame:
            self.save(after,frame,saved_route,viewport(after,frame),force=True)
        proof=None
        a,b=before.get('offer_surface'),after.get('offer_surface')
        if (a and b and previous in viewer.OFFER_TABS and selected in viewer.OFFER_TABS
                and viewer.OFFER_TABS.index(selected)==viewer.OFFER_TABS.index(previous)+1
                and abs(a['bounds'][1]-b['bounds'][1])<frame['height']*.04
                and abs(a['close_bounds'][0]-b['close_bounds'][0])<frame['width']*.04):
            old_group=viewer.tabs(before,before_frame,self.runtime._frame_words(before_frame))
            if old_group and old_group.get('selected')==previous and old_group.get('controls'):
                tab_bottom=max(box[3] for box in old_group['controls'].values())
                from guided_offer_regions import valid_records
                body=[row for row in valid_records(self.runtime._frame_words(before_frame))
                      if viewer.inside(row['bounds'],a['bounds']) and row['bounds'][3]<=a['content_bounds'][3]
                      and row['bounds'][1]>max(a['content_bounds'][1],tab_bottom+20)]
                starts=[row for row in body if row['text'].strip().replace('亨','享').startswith(previous)]
                ends=[row for row in body if row['text'].strip().replace('亨','享').startswith(selected)]
                if len(starts)==1 and len(ends)==1 and starts[0]['bounds'][3]<ends[0]['bounds'][1]:
                    proof={'route':route,'scope':self.scope,'from_tab':previous,'to_tab':selected,
                           'before_ref':before_frame['observation_id'],'after_ref':frame['observation_id'],
                           'section_start_bounds':starts[0]['bounds'],'next_section_bounds':ends[0]['bounds'],
                           'surface_bounds':a['bounds']}
        if proof:
            self.guide.setdefault('offer_tab_transitions',[]).append(proof)
            self.complete_route(route)
            self.runtime.store.event(self.args[0],'GUIDED_OFFER_TAB_BOUNDARY',
                message='已保存分区末尾，上滑进入下一优惠分区，继续核对其余页签',data=proof)
        else:
            self.issues.append(previous+'上滑后进入其他分区，原分区边界尚未完整核实')
        return True

    def browse_tabs(self, observation, route, frame, group):
        viewer_name=surface_name(observation)
        coverage={'expected':group['expected'], 'visited':[], 'completed':[], 'evidence_refs':{}}
        self.tab_coverage[route]=coverage
        field='offer_tab_coverage' if self.scope=='detail' else 'cart_offer_tab_coverage'
        self.guide[field]=self.tab_coverage
        if not group['controls']:
            self.save(observation,frame,route,viewport(observation,frame))
        initial=group.get('selected')
        order=([initial] if initial else [])+[name for name in group['expected'] if name!=initial]
        for name in order:
            if self.pages_seen>=32:
                self.issues.append('已到单次浏览上限，后续页签待核')
                break
            if not group or name not in group['controls']:
                self.issues.append(name+'页签未能定位，覆盖不完整')
                continue
            if group.get('selected')!=name:
                action=viewer.tab_action(observation,group,name)
                if not action or not self.action(observation,action,'offer-tab:'+route+':'+name):
                    self.issues.append(name+'页签未能打开')
                    continue
                self.runtime._pause(self.args[0],.3)
                observation,frame=self.probe(self.read(),'offer-tab:'+route+':'+name)
                group=viewer.tabs(observation,frame,self.runtime._frame_words(frame)) if frame else None
            if not group or group.get('selected')!=name:
                self.issues.append(name+'页签选中状态未由截图确认')
                continue
            branch=route+' / '+name
            ref=frame['observation_id']
            observation=self.browse(observation,branch,frame,parent=surface_name(observation),tab_pass=True)
            saved=[e for e in self.guide.get('offer_evidence',[]) if e['route']==branch
                   and e.get('scope','detail')==self.scope and e.get('tab')==name and e.get('tab_selection_verified') is True]
            if saved:
                coverage['visited'].append(name)
                coverage['evidence_refs'][name]=list(dict.fromkeys(e['ref'] for e in saved))
            if branch in self.completed_routes:
                coverage['completed'].append(name)
            if observation['package']!=self.package or surface_name(observation)!=viewer_name:
                self.issues.append('优惠页面已切换，余下页签待核')
                break
            # Image binding intentionally strips unverified native controls.
            # Re-read the native state rather than classifying that filtered
            # snapshot as if it were a new native screen (often UNKNOWN).
            observation,frame=self.probe(self.read(),'offer-tab-next:'+route+':'+name)
            if frame and surface_name(observation)!=viewer_name:
                self.issues.append('优惠页面已切换，余下页签待核')
                break
            group=viewer.tabs(observation,frame,self.runtime._frame_words(frame)) if frame else None
        missing=[name for name in coverage['expected'] if name not in coverage['visited'] or name not in coverage['completed']]
        if missing:
            self.issues.append('优惠页签尚未完整核实：'+'、'.join(missing))
        else:
            self.complete_route(route)
        return observation

    def initial_viewer_binding(self, before, after, frame):
        """The first saved JD tab image can refine its native '优惠' heading.

        This is a one-time image binding, not permission to follow a different
        viewer. Native capture already checks the snapshot; additionally retain
        the same window, exact heading and saved-frame tab-strip evidence here.
        """
        surface=after.get('offer_surface') or {}
        if (before.get('offer_surface') or before.get('package')!='com.jingdong.app.mall'
                or after.get('package')!=before['package'] or not frame
                or surface.get('name')!='京东优惠明细'
                or surface.get('ref')!=frame.get('observation_id')
                or after.get('observation_id')!=frame.get('observation_id')):
            return False
        old,new=before.get('native_state') or {},after.get('native_state') or {}
        if any(key not in old or key not in new or old[key]!=new[key]
               for key in ('observerEpoch','packageName','windowId','width','height')):
            return False
        a=pages.panel_heading(before)
        # Image binding removes unsupported native controls, including a close
        # icon with no text. Match the retained title directly; panel_heading
        # itself requires that now-filtered native close control.
        b=next((node for node in after.get('targets',[]) if a and node.get('id')==a.get('id')),None)
        bounds=surface.get('bounds')
        if (not a or not b or pages.label(a)!='优惠' or pages.label(a)!=pages.label(b)
                or any(a.get(key)!=b.get(key) for key in ('resource_id','class','bounds'))
                or not isinstance(bounds,list) or len(bounds)!=4
                or not viewer.inside(b['bounds'],bounds)):
            return False
        group=viewer.tabs(after,frame,self.runtime._frame_words(frame))
        return bool(group and len(group['controls'])>=2)

    def browse(self, observation, route, frame=None, parent=None, tab_pass=False):
        seen = set()
        # This probe is for the product's long JD drawer and its anchored tabs.
        # Separate native cart subviews with an explicit bottom retain their
        # independent read-only link tour; they are not that product drawer.
        needs_first_scroll = observation['package'] == 'com.jingdong.app.mall' and (self.scope=='detail' or tab_pass)
        if frame:
            observation = viewer.bind(observation, frame, self.runtime._frame_words(frame))
            self.seen_visual_drawer = self.seen_visual_drawer or bool(observation.get('offer_surface'))
        stationary = 0
        section = surface_name(observation)
        while observation['package'] == self.package and surface_name(observation) == section and section:
            if self.product_changed(observation):
                break
            if self.pages_seen >= 32:
                self.issues.append('已到单次浏览上限，后续内容待核')
                break
            if frame is None:
                unbound=observation
                observation, frame = self.probe(observation, 'offer:%s:%d' % (route, len(seen)))
                if (not seen and surface_name(observation)!=section
                        and self.initial_viewer_binding(unbound,observation,frame)):
                    section=surface_name(observation)
            if self.product_changed(observation):
                break
            if observation['package'] != self.package or surface_name(observation) != section:
                self.issues.append('优惠页面已切换')
                break
            if frame and tab_pass:
                current_tabs = viewer.tabs(observation, frame, self.runtime._frame_words(frame))
                selected = (current_tabs or {}).get('selected')
                if selected != route.split(' / ')[-1]:
                    saved_route = route.rsplit(' / ', 1)[0] + ' / ' + (selected or '上滑后页签待核')
                    self.save(observation, frame, saved_route, viewport(observation, frame), force=True)
                    self.issues.append(route.split(' / ')[-1]+'浏览中的页签状态变化，覆盖待核')
                    break
            if frame and not tab_pass:
                group=viewer.tabs(observation,frame,self.runtime._frame_words(frame))
                if group:
                    return self.browse_tabs(observation,route,frame,group)
            signature = viewport(observation, frame)
            if signature in seen:
                stationary += 1
                from dealpilot_algorithm.guided_contract import execution_contract
                if pages.at_bottom(observation) or observation.get('offer_surface') and stationary >= execution_contract()['offers']['unchanged_viewer_scrolls_to_finish']:
                    if viewer.cart_discount_state(observation,self.runtime._frame_words(frame)) in {'collapsed','unknown'}:
                        self.issues.append('金额明细中的店铺优惠尚未核实展开，已保留原图')
                        break
                    self.runtime.store.event(self.args[0], 'GUIDED_OFFER_END', message='优惠抽屉已无新增内容',
                        data={'frame_ref': frame['observation_id'], 'basis': 'viewer_unchanged_after_bounded_scrolls',
                              'surface': observation.get('offer_surface')})
                    self.complete_route(route)
                    break
                if not observation.get('offer_surface'):
                    self.issues.append('优惠内容未变化，尚未确认页底')
                    break
            else:
                stationary = 0
            seen.add(signature)
            self.pages_seen += 1
            self.save(observation, frame, route, signature)
            if not frame:
                break
            # Expand a visible read-only row before scrolling can move past its
            # anchored section. A successful expansion still gets the JD scroll
            # check below, and each label is attempted only once per section.
            if self.scope == 'detail':
                # Repeated labels belong to separate anchored sections. The
                # per-scan ledger resets when the user retries this step.
                expanded = (self.expanded_routes.setdefault(route, []) if tab_pass else
                            self.guide.setdefault('offer_expanded_controls', []))
            else:
                # A fresh cart handoff may reopen the same collapsed section.
                # Keep attempted controls within their screenshot/quote scope.
                expanded = self.guide.setdefault('offer_expanded_controls_by_scope', {}).setdefault(self.scope, [])
            expand = viewer.expand(observation, self.runtime._frame_words(frame), expanded)
            if expand:
                expanded.append(expand['target_text'])
                if self.action(observation, expand, 'offer-expand:'+route+':'+expand['target_text']):
                    self.runtime._pause(self.args[0], .3)
                    observation, frame = self.probe(self.read(), 'offer-expand:'+expand['target_text'])
                    if not frame or viewport(observation,frame) == signature:
                        self.issues.append(expand['target_text']+'展开效果未确认')
                        self.expansion_gaps.add(route)
                        seen.discard(signature)
                    else:
                        remaining=viewer.expand(observation,self.runtime._frame_words(frame),[])
                        if remaining and remaining['target_text']==expand['target_text']:
                            self.issues.append(expand['target_text']+'仍有未展开内容，覆盖待核')
                            self.expansion_gaps.add(route)
                    continue
                self.issues.append(expand['target_text']+'未能展开')
                self.expansion_gaps.add(route)
            if needs_first_scroll:
                move = self.scroll_move(observation, frame)
                if not move or not self.action(observation, move, 'offer-first-scroll:'+route):
                    self.issues.append('京东优惠内容尚未完成上滑核验，覆盖不完整')
                    break
                self.runtime._pause(self.args[0], .30)
                previous, previous_frame = observation, frame
                observation, frame = self.probe(self.read(), 'offer-first-scroll:'+route)
                if not frame or observation['package'] != self.package or surface_name(observation) != section:
                    self.issues.append('上滑后的京东优惠页面未能截图核实')
                    break
                if viewer.background_moved(previous, previous_frame, observation, frame):
                    self.issues.append('优惠上滑落到了商品背景，覆盖不完整')
                    break
                if tab_pass and self.tab_after_scroll(previous,previous_frame,observation,frame,route):
                    break
                # Preserve the post-gesture frame even if its visible contents
                # are unchanged; only now may a bottom/fit signal finish it.
                self.save(observation, frame, route, viewport(observation, frame), force=True)
                needs_first_scroll = False
                continue
            for name in list(pages.browse_links(observation)):
                if name in viewer.OFFER_TABS:
                    continue  # These tabs require saved-image selection proof above.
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
                if viewer.cart_discount_state(observation,self.runtime._frame_words(frame)) in {'collapsed','unknown'}:
                    self.issues.append('金额明细中的店铺优惠尚未核实展开，已保留原图')
                    break
                self.complete_route(route)
                break
            if observation['package'] != 'com.jingdong.app.mall' and viewer.content_ended(observation, self.runtime._frame_words(frame)):
                # Two proof scrolls of a drawer that already fits on screen cost ~6 s.
                self.runtime.store.event(self.args[0], 'GUIDED_OFFER_END', message='优惠抽屉内容已全部可见',
                    data={'frame_ref': frame['observation_id'], 'basis': 'viewer_content_fits',
                          'surface': observation.get('offer_surface')})
                self.complete_route(route)
                break
            move = self.scroll_move(observation, frame)
            if move and observation.get('visual_breakdown'):
                move['visual_offer_ref'] = frame['observation_id']
            if not self.action(observation, move, 'offer-scroll:'+route+':'+signature+':'+str(stationary)):
                self.issues.append('未能继续向下浏览')
                break
            self.runtime._pause(self.args[0], .30)
            previous, previous_frame = observation, frame
            observation, frame = self.probe(self.read(), 'offer:%s:%d:%d' % (route, len(seen), stationary))
            if viewer.background_moved(previous, previous_frame, observation, frame):
                # The drawer did not move but the page behind it did: the drawer is
                # at its end and the gesture passed through (0.5.109 Taobao). Finish.
                self.runtime.store.event(self.args[0], 'GUIDED_OFFER_END', message='优惠抽屉已到底',
                    data={'frame_ref': frame['observation_id'], 'basis': 'viewer_end_background_moved',
                          'surface': observation.get('offer_surface')})
                self.complete_route(route)
                break
            if tab_pass and frame and surface_name(observation)==section and self.tab_after_scroll(previous,previous_frame,observation,frame,route):
                break
            if (frame and observation['package'] == self.package and surface_name(observation) == section
                    and self.scroll_stalled(previous, previous_frame, observation, frame, move, route)):
                break
        else:
            self.issues.append('页面已切换，余下内容待核')
        return observation

    def run(self, observation, frame):
        try:
            return self._run(observation, frame)
        finally:
            self.close_batch()

    def _run(self, observation, frame):
        self.entry_actions = []
        self.entry_mode = None
        self.guide.pop('offer_entry_mode', None)
        self.package = observation['package']
        self.guide.pop('offer_entry_absent', None)
        prior_receipt=self.guide.get('last_offer_action')
        if not surface_name(observation):
            observation, frame = self.find(observation, frame)
        current = observation
        name = surface_name(observation) if observation['package'] == self.package else None
        self.opened_surface = bool(name) and not self.product_changed(observation)
        if self.opened_surface:
            self.note_entry_surface(observation)
        if name and (observation.get('offer_surface') or pages.page(observation)=='OFFER_PANEL') and not self.product_changed(observation):
            current = self.browse(observation, name, frame)
        receipt=self.guide.get('last_offer_action') or {}
        if (not name and receipt and (receipt is not prior_receipt or receipt.get('intent') == 'OPEN_DISCOUNT_PANEL') and
                (receipt.get('sent') is not False or receipt.get('error') in {'input_point_obscured', 'overlay_not_hidden'})):
            # A legacy open already sent but not observed is not permission to
            # click its model-located equivalent a second time.
            self.semantic.state['stopped']=True;self.semantic.persist()
        # Model use is a bounded fallback/end audit, not a replacement for each
        # screen of the known browser. Never infer completeness from stillness.
        # Model inspection is only for a drawer the rules could not find. A known
        # drawer's end is decided by page change (bottom marker, content fits, no
        # change after bounded scrolls); its gaps stay recorded as 待核. An audit
        # costs a picture and a ~15 s model call (0.5.71 cart: 14.4 s).
        no_entry = (self.entry_result == 'entry_not_found' and current is observation
                    and not USE_MODEL_FOR_MISSING_ENTRY)
        if no_entry:
            # Rules saw the product page (tree + picture) and no entry; nothing was tapped.
            if '页面未显示优惠入口' not in self.issues:
                self.issues.append('页面未显示优惠入口')
            self.guide['offer_entry_absent'] = True
        elif current['package']==self.package and not self.product_changed(current) and not name:
            if self.entry_result == 'entry_not_found':
                self.semantic.limit_inspections(MISSING_ENTRY_INSPECTIONS)
            current=self.semantic_flow(current,frame if current is observation else None,
                                       allow_legacy=not bool(name))
        self.observation = current
        self.note_unreviewed_history()
        count = len([e for e in self.guide.get('offer_evidence', []) if e.get('scope', 'detail') == self.scope])
        if not count and '未核实到展开的优惠明细' not in self.issues:
            self.issues.append('未核实到展开的优惠明细')
        obstruction = {'input_point_obscured': '优惠入口被遮挡，请移动悬浮控件后重试',
                       'overlay_not_hidden': '悬浮指引尚未收起，请稍后重试'}.get(receipt.get('error'))
        if not self.opened_surface and obstruction:
            self.issues.insert(0, obstruction)
        coverage = '已保存 %s 张优惠截图' % count if count else '未保存到优惠明细截图'
        coverage += '。' + '。'.join(dict.fromkeys(self.issues)) if self.issues else '，已浏览可见优惠页签与各页内容'
        self.guide.update(offer_coverage_note=coverage, offer_coverage='partial' if self.issues else 'complete')
        if not count and not self.guide.get('offer_text_only'):
            self.guide['offer_status'] = 'unopened'
        self.needs_manual_recovery = not self.opened_surface or not count or self.identity_conflict
        entry_mode = (self.entry_mode or 'unknown') if self.opened_surface and not self.identity_conflict else 'unopened'
        self.guide['offer_entry_mode'] = entry_mode
        self.guide['offer_scan_result'] = {
            'opened': self.opened_surface, 'frames': count,
            'needs_manual_recovery': self.needs_manual_recovery,
            'entry_result': self.entry_result,
        }
        self.runtime.store.event(self.args[0], 'GUIDED_OFFER_COVERAGE', message=coverage,
                                 data={'frames': count, 'coverage': self.guide['offer_coverage'],
                                       'tabs':self.tab_coverage, 'entry_mode': entry_mode})
        return coverage

    def restore(self, kind):
        """Close only visible viewer controls and verify the destination before handing over."""
        current = self.observation or self.read()
        if self.product_changed(current):
            return False
        def ready(view):
            if view['package'] != self.package:
                return False
            if kind == 'CART':
                return pages.page(view) == 'CART' and not surface_name(view)
            inline = (not pages.panel_heading(view) and not pages.close_control(view)
                      and '加入购物车' in pages.texts(view) and
                      len({'客服', '店铺', '购物车', '收藏'}.intersection(pages.texts(view))) >= 2)
            if page_kind(view) not in {'PRODUCT_DETAIL', 'SKU_PANEL'} and not inline:
                return False
            title = pages.detail_title(view, self.guide.get('query', ''))
            return not title or not self.guide.get('title') or pages.matches_title(title, self.guide['title'])
        if self.seen_visual_drawer and not current.get('offer_surface') and current.get('surface')!='offer_readonly':
            # 0.5.71 Taobao: the last picture failed, the tree showed the product page
            # under the still-open drawer, and the phone was handed back with it open.
            checked, checked_frame = self.probe(self.read(), 'restore-check:' + uuid.uuid4().hex)
            if not checked_frame:
                # Without a picture only a page that left the product/offer view (a SKU
                # sheet, the cart) is known to be free of the drawer.
                self.observation = checked
                return ready(checked) and pages.page(checked) not in {'PRODUCT_DETAIL', 'OFFER_PANEL'}
            current = checked
        if current.get('surface')=='offer_readonly' and not ready(current):
            fresh=self.read()
            if ready(fresh):
                self.observation=fresh
                return True
            if surface_name(fresh) and pages.page(fresh)=='OFFER_PANEL':
                ordinary,ordinary_frame=self.probe(fresh,'semantic-restore-known:'+
                    str(fresh.get('observation_id') or '')+':'+uuid.uuid4().hex)
                if ordinary_frame and surface_name(ordinary):current=ordinary
                else:return self.semantic_close(current,kind)
            else:
                # A drawer recognized in its own picture closes by its ✕, no model needed.
                bound,_=self.frame_bound(fresh,'restore-visual:'+uuid.uuid4().hex)
                if not surface_name(bound):return self.semantic_close(current,kind)
                current=bound
        for _ in range(3):
            if ready(current) and not current.get('offer_surface'):
                self.observation = current
                return True
            if not surface_name(current):
                break
            close = pages.close_control(current)
            action = viewer.close(current) or pages.tap(close, 'CLOSE_OFFER_VIEW', '关闭优惠页面')
            if not action:
                return self.semantic_close(current,kind)
            if not action or not self.action(current, action,
                                            'restore:' + str(self.guide.get('command_id') or '') + ':' + kind + ':' + viewport(current, None)):
                break
            before = viewport(current, None)
            if self.cart_capture and action.get('visual_offer_close'):
                self.runtime._pause(self.args[0], .3)
                current = self.read()
            else:
                current = self.after(lambda o: ready(o) or viewport(o, None) != before)
            if action.get('visual_offer_close'):
                current, _ = self.probe(current, 'viewer-close-check')
        self.observation = current
        return ready(current) and not current.get('offer_surface')

    def cart(self, observation, frame=None):
        try:
            return self._cart(observation, frame)
        finally:
            self.close_batch()

    def _cart(self, observation, frame=None):
        """Visit explicit read-only viewers on the cart; never follow a claim or add-item link."""
        self.package = observation['package']
        self.observation = observation
        links = pages.browse_links(observation)
        entry = pages.entry(observation)
        if entry and entry.get('clickable') and pages.label(entry) in pages.ENTRY:
            links.setdefault(pages.label(entry), entry)
        visual = None
        if frame and frame['observation_id'] == observation['observation_id']:
            words = self.runtime._frame_words(frame)
            if not links:
                visual = viewer.cart_entry(frame, words)
                # A small footer label may fail even when the independent
                # checkout/amount anchors are readable. Ask the shared native
                # OCR path to enlarge that saved region; strict parsing below
                # must then establish the whole cart identity and safe control.
                if not visual and pages.cart_photo_kind(frame,words)!='protected':
                    reader=getattr(getattr(self.runtime,'text_reader',None),'read_cart_offer',None)
                    refined=reader(frame) if callable(reader) else None
                    if isinstance(refined,dict) and refined.get('source_frame_ref')==frame['observation_id']:
                        candidate_words=refined.get('records') or []
                        visual=viewer.cart_entry(frame,candidate_words)
                        if visual:
                            words=candidate_words
                        self.runtime.store.event(self.args[0],'GUIDED_CART_OFFER_ENTRY_DIAGNOSTIC',
                            message='已复核购物车明细入口' if visual else '购物车明细入口仍待核实',
                            data={'frame_ref':frame['observation_id'],'located':bool(visual),
                                  'footer_ocr':refined.get('footer_ocr'),
                                  'entry_bounds':visual.get('visual_cart_offer_entry') if visual else None})
            if pages.cart_photo_kind(frame, words) == 'cart_screenshot':
                from guided_user_cart import capture_binding
                self.cart_capture = capture_binding(frame)
                if visual:
                    observation={**observation,'verified_cart_photo':True}
        names = list(links)
        if visual:
            names.append(visual['target_text'])
        from guided_user_cart import same_capture
        semantic_cart=bool(self.guide.get('cart_ref') and self.guide.get('cart_capture_binding')
            and same_capture(self.guide['cart_capture_binding'],observation.get('native_state')))
        if not names and semantic_cart and USE_MODEL_IN_CART:
            fresh=self.optional_cart_current(require_cart=True)
            if fresh is None:
                note='购物车优惠：'+'。'.join(dict.fromkeys(self.issues))
                self.guide.update(cart_offer_note=note,cart_offer_coverage='partial')
                return note
            before_count=len(self.guide.get('offer_evidence',[]))
            self.observation=self.semantic_flow(fresh,allow_legacy=True)
            if len(self.guide.get('offer_evidence',[]))>before_count:
                names.append('优惠只读核实')
                if not self.restore('CART'):
                    self.issues.append('优惠图已保留，请自行回到购物车；已核实合计仍保留')
            self.note_unreviewed_history()
            # This fallback is a single tour. Never return to the entry loop and
            # reinterpret the model's display name as another native action.
            note='购物车优惠：'+('。'.join(dict.fromkeys(self.issues)) if self.issues else
                '已保存可见优惠说明' if names else '优惠明细尚未核实')
            self.guide.update(cart_offer_note=note,cart_offer_coverage='partial' if self.issues else 'complete' if names else 'pending')
            self.runtime.store.event(self.args[0],'GUIDED_CART_OFFER_COVERAGE',message=note,
                data={'coverage':self.guide['cart_offer_coverage'],'viewers':names,'tabs':self.tab_coverage})
            return note
        if names:
            self.guide['offer_status'] = 'pending'
        for name in names:
            if self.pages_seen >= 32:
                self.issues.append('已到单次浏览上限，后续内容待核')
                break
            # A native read creates a new observation and invalidates the saved
            # image action. Dispatch this one against its original current frame.
            current = observation if visual else self.read()
            if pages.page(current) != 'CART' or current['package'] != self.package:
                self.issues.append('购物车已切换，后续优惠待核')
                self.observation = current
                break
            if (observation['native_state'].get('cartSignature') and current['native_state'].get('cartSignature')
                    != observation['native_state']['cartSignature']):
                self.issues.append('购物车内容已变动，当前报价保留交接截图的数值，请更新购物车后再核价')
                self.observation = current
                break
            live = pages.browse_links(current).get(name)
            if not live:
                possible = pages.entry(current)
                live = possible if possible and pages.label(possible) == name else None
            action = visual or pages.tap(live, 'OPEN_DISCOUNT_PANEL', name)
            if not action or not self.action(current, action, 'cart-view:' + name):
                self.issues.append(name + '未能打开')
                continue
            if visual:
                self.runtime._pause(self.args[0], .3)
                opened = self.read()
            else:
                opened = self.after(lambda o: bool(surface_name(o)))
            opened_frame = None
            if not surface_name(opened) and self.cart_capture:
                opened, opened_frame = self.probe(opened, 'cart-view-open:' + name)
            if not surface_name(opened):
                self.issues.append(name + '打开后的页面未核实')
                self.observation = opened
                break
            self.observation = self.browse(opened, '购物车 / ' + name, opened_frame)
            if semantic_cart and USE_MODEL_IN_CART and (self.issues or not self.completed_routes):
                self.observation=self.semantic_flow(self.observation)
            if not self.restore('CART'):
                self.issues.append('优惠截图已保留，请自行关闭优惠页面返回购物车')
                break
        self.note_unreviewed_history()
        note = '购物车优惠：' + ('。'.join(dict.fromkeys(self.issues)) if self.issues else
                              '已保存可见优惠说明' if names else '当前画面尚未定位优惠说明入口，优惠明细待核')
        self.guide.update(cart_offer_note=note, cart_offer_coverage='partial' if self.issues else 'complete' if names else 'pending')
        self.runtime.store.event(self.args[0], 'GUIDED_CART_OFFER_COVERAGE', message=note,
                                 data={'coverage': self.guide['cart_offer_coverage'], 'viewers': names, 'tabs':self.tab_coverage})
        return note
