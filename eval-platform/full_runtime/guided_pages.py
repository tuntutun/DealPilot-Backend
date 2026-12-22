"""Read visible shopping facts; none of these functions dispatch input."""
from decimal import Decimal
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import unicodedata

import native_navigation as nav
import guided_search as search
import guided_cart_footer as cart_footer
from cart_perception import PACKAGES, assess_cart, cart_activity

CART_IDENTITY = json.loads(Path(__file__).with_name('cart_identity_policy.json').read_text())


SENSITIVE = re.compile(
    r'请.{0,5}(?:完成验证|验证身份|输入验证码)|验证码|京东验证|快速验证|请(?:先)?登录|登录后继续|拖动滑块|滑动验证|安全验证|操作.{0,4}频繁|访问.{0,3}受限|账号.{0,3}异常|确认订单|提交订单|收银台|支付密码|密码登录|短信登录|手机号登录'
)
OFFER = re.compile(r'红包|优惠券|满\s*\d|立减|补贴|已抵扣|已抵减|减\s*[¥￥]?\d|券后|\d+(?:\.\d+)?折')
MONEY = r'([0-9]+(?:\.[0-9]{1,2})?)'
GAP = re.compile(
    r'(?:还差|再买|再购|再凑|再购满)\s*[¥￥]?\s*' + MONEY + r'\s*元?[^。；;\n]{0,22}?(?:可再减|可减|多减|再减|再省|立减)\s*[¥￥]?\s*' + MONEY
)
SECTION = {'国家补贴详情', '国补详情', '国补规则', '国家补贴规则', '红包详情', '红包明细', '红包规则', '红包使用规则', '红包使用说明', '查看红包', '查看红包明细', '查看红包详情', '优惠规则', '优惠说明', '补贴详情', '政府补贴详情', '补贴规则', '活动细则', '凑单规则', '满减详情', '满减规则', '活动详情'}
ENTRY = {'查看优惠', '优惠详情', '优惠明细', '价格明细', '优惠管理', '查看优惠明细', '更多优惠', '全部优惠', '查看全部优惠', '优惠详情页', '优惠信息'} | SECTION
HEADINGS = ENTRY | {'优惠', '优惠券', '商品优惠', '可用优惠', '领券中心', '红包', '我的红包', '价格详情', '金额明细', '优惠与服务', '优惠活动', '优惠权益', '优惠明细及规则'}
DISMISS = {'关闭', '收起', '关闭优惠', '关闭弹窗', '关闭面板', '关闭窗口', '关闭浮层', '关闭按钮', '返回', '返回上一页'}
BOTTOM = re.compile(r'^(?:已经到底(?:了|啦)?|已到底(?:部)?|到底[了啦]|没有更多(?:了|优惠|红包|内容|数据)?|暂无更多(?:优惠|红包|内容|数据)|已(?:展示|显示)全部(?:优惠|红包|内容)?)$')
RECEIPT = re.compile(r'^(?:商品|宝贝)?(?:(?:已)?成功加入购物车|已加入购物车|加入购物车成功|已成功加购|加购成功)[！!。]?$')
SPEC = re.compile(r'^(?:已选(?:择)?|规格|型号|商品规格|颜色分类|机身内存|存储容量)[:：]\s*(\S.*)')
EMPTY_OFFERS = re.compile(r'^(?:暂无|没有|无)(?:可用|可享|可领取|更多)?(?:优惠券?|优惠活动|优惠明细|红包)[。！!]?$')
TERM = re.compile(r'[\d¥￥]|可领取|已领取|已抵扣|已抵减|已使用|限(?:本|购|领|新)|不可叠加|可叠加')
SUBSIDY = re.compile(r'国家补贴|国补|政府补贴|政府消费补贴|消费券补贴|(?:以旧换新|家电|数码|地方)补贴')
# Government subsidies are often a separate row with only a claim button and no amount yet.
CLAIM = re.compile(r'(?<!已)(?:领取|去领|立即领|可领|待领|需领|申领|领资格|领补贴|领国补|领(?:国家|政府)补贴)')


SUBSIDY_AMOUNT = re.compile(r'[¥￥]\s*\d|\d+(?:\.\d+)?\s*(?:元|%|折)|[减补贴省]\s*[¥￥]?\d')
SUBSIDY_PRICE = re.compile(r'(?:国补|补贴)后|国补价|到手价|券后')


def subsidy_claim(text):
    """A subsidy row with a claim control or its own amount; never a 国补后 price or a title."""
    text = str(text or '')
    if not SUBSIDY.search(text) or len(text) > 80:
        return False
    return bool(CLAIM.search(text) or SUBSIDY_AMOUNT.search(text) and not SUBSIDY_PRICE.search(text))


def label(node):
    value = re.sub(r'^[^\u4e00-\u9fffA-Za-z0-9¥￥]+\s*', '', str(node.get('text') or '').strip())
    return re.sub(r'[,，、\s]*按钮$', '', value).strip()


def texts(observation):
    return list(
        dict.fromkeys(t['text'].strip() for t in observation.get('targets', []) if t.get('text', '').strip())
    )


def breakdown(lines):
    """Taobao can expand its price breakdown inside the product page, above its purchase bar."""
    text = '\n'.join(lines)
    return (any('更多优惠' in s for s in lines)
            and bool(re.search(r'已享.{0,6}优惠|券后.{0,28}(?:红包|权益)|(?:红包|权益).{0,20}券后', text))
            and bool(re.search(r'优惠券|预估|可享|叠加', text)))


def cart_arrival(observation):
    state = observation.get('native_state') or {}
    shop = PACKAGES.get(observation.get('package'))
    if not shop or state.get('packageName') != observation['package']:
        return None
    reason = state.get('cartPageEvidence')
    if reason == 'cart_activity' and cart_activity(observation, shop):
        return reason
    if reason in {'cart_heading_controls', 'cart_footer'}:
        return reason
    return None


def cart_contents_visible(observation):
    return any(re.search(r'结算|合计|全选|商品数量|购物车.{0,4}(?:空空如也|暂无商品|还是空的)|^[×xX]\s*\d+', label(n))
               for n in observation.get('targets', []))


def cart_footer_records(words, height):
    """Repair only a known label spelling, beside an independent checkout control.

    Amount characters are never corrected. The original OCR record is retained.
    """
    from guided_offer_regions import valid_records
    records=valid_records(r for r in (words or []) if isinstance(r,dict) and isinstance(r.get('text'),str))
    checkout=cart_footer.checkout_records(records,height)
    for row in records:
        box=row['bounds']; original=row.get('text','').strip()
        text=re.sub(r'^[|｜丨¦\s]+', '', original)
        if (box[1]>=height*.73 and re.match(r'^(?:台计|合计|总计)[:：\s]*[¥￥]',text)
                and any(min(box[3],c['bounds'][3])>max(box[1],c['bounds'][1]) for c in checkout)):
            corrected=('合计'+text[2:]) if text.startswith('台计') else text
            if corrected != original:
                row.update(text=corrected, original_text=original, label_repair='cart_total_label')
    return records


def cart_photo_kind(frame, words):
    if not frame:
        return None
    words = cart_footer_records(words, frame['height'])
    lines = [r.get('text', '').strip() for r in words]
    if any(SENSITIVE.search(line) or re.search(r'请先登录|登录后继续|请输入验证码', line) for line in lines):
        return 'protected'
    assessment = assess_cart(frame, {'observation_id': frame['observation_id'], 'records': words})
    if assessment:
        return 'obstructed' if assessment['overlays'] else 'cart_screenshot'
    from guided_offer_surface import jd_cart_footer_proof
    if jd_cart_footer_proof(frame,words):
        return 'cart_screenshot'
    # An empty cart has neither a subtotal nor a checkout button.
    header = any(len(r.get('bounds', [])) == 4 and r['bounds'][1] < frame['height']*.20 and
                 r['bounds'][0] < frame['width']*.65 and re.fullmatch(r'(?:我的)?购物车(?:[（(]\d+[)）])?', label(r))
                 for r in words)
    bottom = [r.get('text', '').strip() for r in words if len(r.get('bounds', [])) == 4
              and r['bounds'][1] > frame['height']*.73]
    bar = ''.join(bottom)
    has_total = re.search(r'(?:合计|总计)[:：\s]*[¥￥]?\s*\d', bar)
    checkout = re.search(r'(?:去)?结算|去下单', bar)
    if header and (any(re.search(r'购物车.{0,4}(?:空空如也|暂无商品|还是空的|没有商品)', line) for line in lines)
                   or (has_total and checkout)):
        return 'cart_screenshot'
    return None


def page(observation):
    labels = [label(t) for t in observation.get('targets', [])]
    value = '\n'.join(labels)
    if SENSITIVE.search(value) or ('登录' in labels and re.search(r'密码|验证码|手机号', value)):
        return 'PROTECTED'
    if panel_heading(observation) or breakdown(labels):
        return 'OFFER_PANEL'
    if any('全选' in t for t in labels) and any('结算' in t for t in labels):
        return 'CART'
    if (selected_sku(observation) and selected_operation(observation) != 'entry') or (any(SPEC.match(s) for s in labels) and any(s in {'确定', '确认规格', '完成选择'} for s in labels)
            and any(s in {'数量', '购买数量', '加入购物车'} or s.startswith('商品数量') for s in labels)):
        return 'SKU_PANEL'
    assessed = search.assess(observation)
    if any(item.get('blocking') for item in assessed.get('overlays', [])):
        return 'BLOCKED'
    if assessed.get('page_type') in {'VERIFICATION', 'LOGIN'}:
        return 'PROTECTED'
    if cart_arrival(observation) or observation.get('verified_cart_photo'):
        return 'CART'
    if any(RECEIPT.fullmatch(s) for s in labels):
        return 'ADD_RECEIPT'
    if assessed.get('page_type') in {'HOME', 'SEARCH_INPUT', 'SEARCH_RESULTS', 'OFFER_PANEL', 'CART'}:
        return assessed['page_type']
    if '加入购物车' in labels and len({'购物车', '店铺', '客服', '收藏'}.intersection(labels)) >= 2:
        return 'PRODUCT_DETAIL'
    if taobao_readonly_detail(observation) or jd_readonly_detail(observation):
        return 'PRODUCT_DETAIL'
    return assessed.get('page_type') or 'UNKNOWN'


def jd_readonly_detail(observation):
    """A JD education product shell can replace purchasing with authentication.

    This only proves the saved-detail surface. The authentication button is
    never returned as an action; the offer arrow retains its separate binding.
    Keep equivalent to GuidedSurface.jdReadOnlyDetail.
    """
    if (observation.get('package')!='com.jingdong.app.mall'
            or (observation.get('native_state') or {}).get('protectedShop')):return False
    w,h=observation.get('width',0),observation.get('height',0)
    if w<=0 or h<=0:return False
    nodes=[n for n in observation.get('targets',[]) if isinstance(n.get('bounds'),list)
           and len(n['bounds'])==4 and all(type(v) is int for v in n['bounds'])
           and 0<=n['bounds'][0]<n['bounds'][2]<=w and 0<=n['bounds'][1]<n['bounds'][3]<=h]
    if any(SENSITIVE.search(label(n)) for n in nodes):return False
    def product(n):return str(n.get('resource_id') or '').startswith('com.jd.lib.productdetail.feature:id/')
    shell=any(product(n) and str(n.get('class') or '') in {
        'androidx.drawerlayout.widget.DrawerLayout','androidx.viewpager.widget.ViewPager'}
        and n['bounds'][2]-n['bounds'][0]>=w*.8 and n['bounds'][3]-n['bounds'][1]>=h*.5 for n in nodes)
    galleries=[n for n in nodes if re.fullmatch(r'商品图片\d*',label(n))
        and str(n.get('class') or '')=='android.widget.ImageView'
        and n['bounds'][1]<h*.1 and n['bounds'][3]<h*.6 and n['bounds'][2]-n['bounds'][0]>=w*.8]
    if len(galleries)!=1:return False
    image_bottom=galleries[0]['bounds'][3]
    counter=any(re.match(r'^图集\d+/\d+(?:\s|$)',label(n))
        and image_bottom-h*.15<=n['bounds'][1] and n['bounds'][3]<=image_bottom+h*.02 for n in nodes)
    prices=[n for n in nodes if product(n) and re.match(r'^[¥￥]\s*\d',label(n))
        and n['bounds'][1]>=image_bottom-h*.02 and n['bounds'][3]<h*.85]
    if not prices:return False
    price_top=min(n['bounds'][1] for n in prices)
    price_bottom=max(n['bounds'][3] for n in prices if n['bounds'][1]==price_top)
    titles=[n for n in nodes if product(n) and n.get('class')=='android.widget.TextView'
        and len(label(n))>=15 and not re.search(r'[¥￥]',label(n))
        and n['bounds'][1]>price_bottom and n['bounds'][3]<h*.9 and n['bounds'][2]-n['bounds'][0]>=w*.6]
    if not titles:return False
    title_top=min(n['bounds'][1] for n in titles)
    if sum(n['bounds'][1]==title_top for n in titles)!=1:return False
    headings={label(n).rstrip(':：') for n in nodes if price_bottom<=n['bounds'][1]
              and n['bounds'][3]<=title_top and n['bounds'][0]<w*.35
              and label(n).rstrip(':：') in {'已享受','可再享','开通享'}}
    footer=[n for n in nodes if n['bounds'][1]>=h*.9]
    navigation={label(n) for n in footer}
    authentication=any(label(n)=='立即认证' and product(n) and n.get('class')=='android.widget.Button'
        and n['bounds'][0]>w*.5 for n in footer)
    return bool(shell and counter and len(headings)>=2
                and {'店铺','客服','购物车'}.issubset(navigation) and authentication)


def taobao_readonly_detail(observation):
    """A native product shell can have only a purchase CTA, never an Add button.

    This proves a read-only detail surface. The CTA is not an input target;
    offer navigation still needs its own exact small control and current frame.
    Keep the same evidence requirements as GuidedSurface.taobaoReadOnlyDetail.
    """
    if (observation.get('package') not in {'com.taobao.taobao', 'com.tmall.wireless'}
            or (observation.get('native_state') or {}).get('protectedShop')):
        return False
    w,h=observation.get('width',0),observation.get('height',0)
    if w<=0 or h<=0:
        return False
    nodes=[n for n in observation.get('targets',[]) if isinstance(n.get('bounds'),list)
           and len(n['bounds'])==4 and all(type(v) is int for v in n['bounds'])
           and 0<=n['bounds'][0]<n['bounds'][2]<=w and 0<=n['bounds'][1]<n['bounds'][3]<=h]
    if any(SENSITIVE.search(label(n)) for n in nodes):
        return False
    shell=any(str(n.get('resource_id') or '').endswith(':id/tt_scrollerLayout')
              and n['bounds'][2]-n['bounds'][0]>=w*.8 and n['bounds'][3]-n['bounds'][1]>=h*.5 for n in nodes)
    gallery=any(str(n.get('class') or '')=='com.taobao.android.detail.ttdetail.widget.TTViewPager'
                and n['bounds'][1]<h*.25 and n['bounds'][2]-n['bounds'][0]>=w*.8 for n in nodes)
    footer=[n for n in nodes if n['bounds'][1]>=h*.85]
    navigation={label(n) for n in footer}.intersection({'店铺','客服','收藏'})
    purchase=any(label(n) in {'领券购买','立即购买'} and n['bounds'][2]-n['bounds'][0]>=w*.35
                 and n['bounds'][2]>=w*.75 for n in footer)
    price=any(h*.25<n['bounds'][1]<h*.85 and re.search(r'[¥￥]\s*\d',label(n)) for n in nodes)
    offer=any(label(n)=='查看优惠' and _narrow_offer(n,observation) for n in nodes)
    return bool(shell and gallery and len(navigation)>=2 and purchase and price and offer)


def _narrow_offer(node, observation):
    left,top,right,bottom=node['bounds'];w,h=observation['width'],observation['height']
    return (left>=w*.7 and 0<right-left<=w*.1 and h*.25<top<bottom<h*.85
            and bottom-top<=h*.06)


def _taobao_offer_rows(observation, matches):
    """Resolve two named chevrons by their own visible offer row, not DOM order."""
    if observation.get('package') not in {'com.taobao.taobao','com.tmall.wireless'} or len(matches)!=2:
        return None
    if len({node.get('parent_id') for node in matches})!=1:
        return None
    rows={}
    for node in matches:
        if label(node)!='查看优惠' or not _narrow_offer(node,observation) or not node.get('parent_id'):
            return None
        left,top,_,bottom=node['bounds']
        siblings=[n for n in observation['targets'] if n.get('parent_id')==node['parent_id']]
        headings=[label(n).rstrip(':：') for n in siblings
                  if label(n).rstrip(':：') in {'已享受','可再享'} and n['bounds'][2]<observation['width']*.35
                  and min(bottom,n['bounds'][3])-max(top,n['bounds'][1])>=min(bottom-top,n['bounds'][3]-n['bounds'][1])*.5]
        if len(headings)>1:
            return None
        siblings_ids={n['id'] for n in siblings}
        benefits=[n for n in observation['targets'] if n['id'] in siblings_ids or n.get('parent_id') in siblings_ids]
        terms=[n for n in benefits if n['bounds'][2]<=left and top<=(n['bounds'][1]+n['bounds'][3])/2<=bottom
               and re.search(r'\d',label(n)) and OFFER.search(label(n))]
        if not terms:
            return None
        kind=headings[0] if headings else 'price_row'
        if kind in rows:
            return None
        if not headings:
            # Another recorded layout has no applied heading: its compact
            # discount strip sits immediately below the product price. Bind
            # the read-only arrow there without inferring application status.
            if (len([n for n in terms if not CLAIM.search(label(n))])<2
                    or not any(0<=top-n['bounds'][3]<=observation['height']*.05 and n['bounds'][2]<=left
                        and re.search(r'(?:优惠前|补后|到手|售价|价格|券后).*?[¥￥]\s*\d',label(n)) for n in siblings)):
                return None
        rows[kind]=node
    if set(rows)=={'已享受','可再享'}:
        return rows['已享受']
    if set(rows)=={'price_row','可再享'} and rows['price_row']['bounds'][3]<rows['可再享']['bounds'][1]:
        return rows['price_row']
    return None


def same_capture_surface(before, after):
    def identity(o):
        raw = o['native_state']
        return (o['package'], raw.get('windowId'), raw.get('observerEpoch'), o['width'], o['height'], page(o))
    return identity(before) == identity(after) and page(after) in {'PRODUCT_DETAIL', 'OFFER_PANEL', 'SKU_PANEL', 'ADD_RECEIPT'}


def detail_title(observation, query):
    nodes = observation.get('targets', [])
    named = [
        label(n)
        for n in nodes
        if re.search(
            r'(?:ware_?name|product_?name|item_?title|detail_?title|sku_?name)$',
            str(n.get('resource_id') or ''),
            re.I,
        )
        and len(label(n)) >= 4
    ]
    if named:
        return max(named, key=len)[:180]
    for index, node in enumerate(nodes[:-1]):
        following = nodes[index + 1]
        text = label(following)
        if (
            label(node) == '查看优惠'
            and node.get('parent_id') == following.get('parent_id')
            and following['bounds'][1] >= node['bounds'][3]
            and 8 <= len(text) <= 180
            and not re.search(r'领取|[¥￥]|^优惠', text)
        ):
            return text
    keywords = set(re.findall(r'[a-z]+|\d+[a-z]*|[\u4e00-\u9fff]{2,}', str(query).casefold()))

    def score(text):
        return sum(len(term) for term in keywords if term in text.casefold())

    possible = [
        label(n)
        for n in nodes
        if 5 <= len(label(n)) <= 180 and not re.search(r'^AI|评价|推荐|猜你喜欢|[¥￥]|人已购|收藏|满\d+减|\n', label(n), re.I)
    ]
    ranked = sorted((t for t in possible if score(t)), key=lambda t: (-score(t), -len(t)))
    return ranked[0] if ranked else None


def _visible_offer_entry(node, observation):
    native = node.get('native_target') or {}
    if any(source.get(key) is False for source in (node, native)
           for key in ('enabled', 'visible', 'visibleToUser')):
        return False
    left, top, right, bottom = node['bounds']
    return 0 <= left < right <= observation['width'] and 0 <= top < bottom <= observation['height']


def _first_offer_entry(observation, matches):
    """Multiple explicit viewers are alternatives, not an ambiguous business action.

    Keep row-aware selection first, then choose one visible viewer in screen order.
    A named narrow arrow is preferable to promoting it into a broad parent row.
    Opening and reading its contents still have to be verified by OfferScan.
    """
    candidates = []
    for node in matches:
        if label(node) not in ENTRY - SECTION or not _visible_offer_entry(node, observation):
            continue
        target = node if node.get('clickable') or _narrow_offer(node, observation) else _click_target(node, observation)
        if (not _visible_offer_entry(target, observation)
                or not target.get('clickable') and not _narrow_offer(target, observation)):
            continue
        candidates.append(target)
    # Identically bounded parent/child wrappers describe the same visible entry.
    candidates = [n for n in candidates if not any(
        other.get('parent_id') == n['id'] and other['bounds'] == n['bounds']
        for other in candidates)]
    if not candidates:
        return None
    def order(node):
        left, top, right, bottom = node['bounds']
        return top, left, (right-left)*(bottom-top), label(node)
    return {**min(candidates, key=order), 'offer_entry_fallback': True}


def entry(observation):
    matches = [t for t in observation.get('targets', []) if label(t) in ENTRY and _visible_offer_entry(t, observation)]
    node = nav.offer_entry_target(observation)
    if node and not label(node) and not node.get('preferred_point'):
        left, top, right, bottom = node['bounds']
        contained = {tuple(t['bounds']) for t in matches
                     if left <= t['bounds'][0] < t['bounds'][2] <= right
                     and top <= t['bounds'][1] < t['bounds'][3] <= bottom}
        # Several named children do not turn their shared blank container into
        # one viewer. Choose an actual entry below instead of tapping the row.
        if len(contained) > 1:
            node = None
    if node and _visible_offer_entry(node, observation):
        if node.get('preferred_point'):
            arrows = [
                t
                for t in observation.get('targets', [])
                if t.get('clickable')
                and t.get('parent_id') == node['id']
                and t['center'] == node['preferred_point']
                and str(t.get('class') or '').endswith('ImageView')
            ]
            if len(arrows) == 1:
                return arrows[0]
        else:
            return _click_target(node, observation)
    primary = [t for t in matches if label(t) not in SECTION]
    matches = primary or matches
    if len(matches) != 1:
        paired=_taobao_offer_rows(observation,matches)
        if paired:
            return paired
        for name in dict.fromkeys(label(t) for t in matches):
            group = [n for n in matches if label(n) == name]
            if len(group) == 1 and name in SECTION and _click_target(group[0], observation).get('clickable'):
                return _click_target(group[0], observation)
        return _first_offer_entry(observation, matches)
    target = matches[0]
    parent = next((t for t in observation.get('targets', []) if t['id'] == target.get('parent_id')), None)
    if parent and parent.get('clickable') and parent['bounds'] == target['bounds'] and not label(parent):
        return parent
    return _click_target(target, observation)


def _dismiss_label(node):
    return label(node) in DISMISS or str(node.get('text', '')).strip() in {'×', '✕', '✖'}


def panel_heading(observation):
    nodes = observation.get('targets', [])
    width, height = observation.get('width', 0), observation.get('height', 0)
    close = any(_dismiss_label(n) and label(n) not in {'返回', '返回上一页'} for n in nodes)
    back = any(label(n) in {'返回', '返回上一页'} for n in nodes)
    for n in sorted(nodes, key=lambda n: n.get('center', [0, 0])[1]):
        name = label(n)
        if name not in HEADINGS or name.startswith('查看'):
            continue
        x, y = n.get('center', [0, 0])
        # A purchase page can show a back arrow and a right-aligned offer link together.
        # A sheet title stays separate from that link and from the underlying footer.
        aligned = width * .27 < x < width * .73
        if (close and (aligned or name in {'优惠', '商品优惠', '可用优惠'})) or (back and aligned and y < height * .17):
            return n
    return None


def _click_target(node, observation):
    if node.get('clickable'):
        return node
    parent = next((n for n in observation['targets'] if n['id'] == node.get('parent_id')), None)
    if parent and parent.get('clickable') and (not label(parent) or label(parent) == label(node)):
        a, b = node['bounds'], parent['bounds']
        if (b[0] <= a[0] < a[2] <= b[2] and b[1] <= a[1] < a[3] <= b[3]
                and b[3] - b[1] <= observation['height'] * .11 and b[2]-b[0] <= observation['width'] * .46):
            return parent
    return node


def is_cart_button(node):
    pattern = r'(?:去|查看|进入|打开我的|打开|我的)?购物车(?:[（(]?\d+\+?(?:件(?:商品)?)?[)）]?)?'
    return bool(re.fullmatch(pattern, re.sub(r'[,，\s]', '', label(node))))


def cart_entry(observation, explicit_only=False):
    matches = [t for t in observation['targets'] if is_cart_button(t)]
    explicit = [t for t in matches if re.match(r'去|查看|进入|打开', label(t))]
    candidates = explicit if explicit_only else (explicit or matches)
    targets = {n['id']: n for n in (_click_target(t, observation) for t in candidates)}
    return next(iter(targets.values())) if len(targets) == 1 else None


def cart_action(observation, explicit_only=False):
    n = cart_entry(observation, explicit_only)
    if not n:
        return None
    action = tap(n, 'OPEN_CART', '打开购物车')
    if n.get('clickable'):
        return action
    l, t, r, b = n['bounds']
    if r-l <= observation['width'] * .29 and b-t <= observation['height'] * .10:
        return {**action, 'visual_entry': True}
    return None


def close_control(observation):
    nodes = [n for n in observation['targets'] if _dismiss_label(n)]
    # Prefer the sheet's own X over the underlying product page Back.
    explicit = [n for n in nodes if label(n) not in {'返回', '返回上一页'}]
    controls = {_click_target(n, observation)['id']: _click_target(n, observation) for n in explicit or nodes}
    return next((n for n in controls.values() if n.get('clickable')), None) if len(controls) == 1 else None


def browse_links(observation):
    heading = panel_heading(observation)
    result = {}
    for n in observation['targets']:
        name = label(n)
        if name not in SECTION | {'红包', '优惠券', '我的红包', '优惠明细', '价格明细'} or n == heading or n.get('selected'):
            continue
        target = _click_target(n, observation)
        # Bare tab labels require a tab role or a selected-state sibling.
        if name in {'红包', '优惠券', '我的红包'} and not ('tab' in str(n.get('class') or '').lower()
                or any(s.get('parent_id') and s.get('parent_id') == n.get('parent_id') and s.get('selected')
                       for s in observation['targets'])):
            continue
        if target.get('clickable'):
            result.setdefault(name, target)
    return result


def scroll_area(observation):
    width, height = observation['width'], observation['height']
    heading = panel_heading(observation)
    top = heading['bounds'][3] if heading else height * .14
    candidates = []
    for n in observation['targets']:
        raw = n.get('native_target', {})
        l, t, r, b = n['bounds']
        if raw.get('scrollable') and raw.get('verticalScroll', True) and r-l >= width * .45 and b-max(t, top) >= height * .15:
            candidates.append(n)
    # A full-screen product container can sit behind a sheet. Its scroll/bottom
    # state says nothing about the content in front of it.
    if heading:
        candidates = [n for n in candidates if n['bounds'][1] >= top-height*.10]
    return max(candidates, key=lambda n: n['bounds'][3]-n['bounds'][1], default=None)


def scroll_action(observation, intent):
    w, h = observation['width'], observation['height']
    area = scroll_area(observation)
    heading = panel_heading(observation)
    if intent == 'SCROLL_OFFER_CONTENT' and not heading:
        return None  # Opaque drawers must supply a screenshot-bound viewer rectangle.
    top = heading['bounds'][3] if heading else int(h*.17)
    if area:
        l, t, r, b = area['bounds']
        top = max(t, top)
    else:
        l, r, b = 0, w, int(h*.89)
        if intent == 'FIND_OFFER_ENTRY' and any(label(n) in {'猜你喜欢', '为你推荐'} for n in observation['targets']):
            return None
    bottom = min(b, int(h*.91))
    if bottom-top < h*.12:
        return None
    x = (l+r)//2
    action = {'type': 'swipe', 'native_intent': intent, 'target_text': '向下浏览内容',
              'x1': x, 'y1': int(bottom-(bottom-top)*.09), 'x2': x, 'y2': int(top+(bottom-top)*.15),
              'duration_ms': 410}
    if area and area['native_target'].get('scrollForward'):
        action['target_id'] = area['id']
        return action
    unsafe = [n['bounds'] for n in observation['targets'] if re.search(
        r'领取|领券|领红包|拆红包|收下|加入购物车|购买|结算|支付', label(n))]
    for fraction in (.5, .33, .67):
        x = int(l+(r-l)*fraction)
        if not any(left <= x < right and t <= action['y1'] < b for left, t, right, b in unsafe):
            return {**action, 'x1': x, 'x2': x}
    return None


def at_bottom(observation):
    heading = panel_heading(observation)
    if any(BOTTOM.fullmatch(label(n)) and (not heading or n['center'][1] >= heading['bounds'][3])
           for n in observation['targets']):
        return True
    area = scroll_area(observation)
    return bool(area and area['native_target'].get('scrollBackward') and area['native_target'].get('scrollForward') is False)


def _jd_applied_row(observation):
    """JD's "已享受：…红包共抵9.09元" row, when the whole row is one live control.

    Recorded 2026-11-26 (小米18pro): no 查看优惠 label and no arrow icon; the row
    itself opens the offer drawer on its 已享受 tab. Only a full-width single-line
    row that shows an amount and no claim/buy wording qualifies.
    """
    if observation.get('package') != 'com.jingdong.app.mall' or page(observation) != 'PRODUCT_DETAIL':
        return None
    w, h = observation['width'], observation['height']
    rows = []
    for n in observation.get('targets', []):
        text = re.sub(r'[\s,，:：]+', '', label(n))
        l, t, r, b = n['bounds']
        if (n.get('clickable') and n.get('enabled', True) and text.startswith('已享受') and len(text) > 3
                and re.search(r'\d', text) and (OFFER.search(text) or re.search(r'\d元', text))
                and not re.search(r'领取|领券|领红包|购买|开通|加入购物车|结算', text)
                and r - l >= w * .7 and 0 < b - t <= h * .06 and h * .2 < t < b < h * .85):
            rows.append(n)
    return rows[0] if len(rows) == 1 else None


def offer_action(observation, captured):
    target = entry(observation) or _jd_applied_row(observation)
    if not target:
        return None
    action = tap(target, 'OPEN_DISCOUNT_PANEL', '查看优惠明细')
    if target.get('clickable'):
        return action
    if not captured or label(target) not in ENTRY:
        return None
    # A captured, explicitly named narrow arrow can open one of several viewers
    # even when their surrounding offer rows use an unfamiliar layout.
    left, top, right, bottom = target['bounds']
    if not (left >= observation['width'] * .7 and 0 < right - left <= observation['width'] * .10
            and 0 < bottom - top <= observation['height'] * .06):
        return None
    if target.get('offer_entry_fallback') and label(target) in ENTRY - SECTION:
        return {**action, 'visual_entry': True}
    siblings = {n['id'] for n in observation['targets'] if n.get('parent_id') == target.get('parent_id')}
    by_id = {n['id']: n for n in observation['targets']}
    def same_offer_group(node):
        # A carousel can wrap each benefit in several nested containers. Its
        # text must still descend from this arrow's own sibling group; geometry
        # below independently keeps evidence on the arrow's visible row.
        seen = set()
        while node and node['id'] not in seen:
            if node['id'] in siblings:
                return True
            seen.add(node['id'])
            node = by_id.get(node.get('parent_id'))
        return False
    for node in observation['targets']:
        x1, y1, x2, y2 = node['bounds']
        text = label(node)
        if (same_offer_group(node) and x2 <= left and top <= (y1 + y2) / 2 <= bottom
                and re.search(r'\d', text) and (OFFER.search(text) or re.search(r'补后约\s*[¥￥]', text))):
            return {**action, 'visual_entry': True}
    return None


def _jd_offer_text_action(observation, records):
    """Bind a visible JD offer-row caption to its own live, semantic arrow.

    Some JD trees omit 可再享 while retaining the row and its arrow. The local
    OCR spelling 可再亨 is accepted only with two matching native offer texts
    inside that same row; it is never a global label correction.
    """
    if observation.get('package') != 'com.jingdong.app.mall' or page(observation) != 'PRODUCT_DETAIL':
        return None
    from guided_offer_regions import valid_records
    w,h=observation['width'],observation['height']
    captions=[r for r in valid_records(records) if re.match(r'^可再[享亨]\s*[:：]',r['text'].strip())
              and r['bounds'][0]<=w*.1 and h*.25<r['bounds'][1]<r['bounds'][3]<h*.85]
    if len(captions)!=1:
        return None
    caption=captions[0]; box=caption['bounds']
    nodes=observation['targets']; by_id={n['id']:n for n in nodes}
    compact=re.sub(r'\s+','',caption['text'])
    found={}
    for arrow in nodes:
        left,top,right,bottom=arrow['bounds']
        if (not arrow.get('clickable') or not arrow.get('enabled',True)
                or not (arrow.get('native_target') or {}).get('enabled',True) or label(arrow)
                or not str(arrow.get('class','')).endswith('ImageView')
                or not (left>w*.85 and 0<right-left<w*.1 and 0<bottom-top<h*.06
                        and top<=((box[1]+box[3])/2)<=bottom and box[2]<left)):
            continue
        row=by_id.get(arrow.get('parent_id'))
        if (not row or not row.get('clickable') or not row.get('enabled',True)
                or not (row.get('native_target') or {}).get('enabled',True)):
            continue
        l,t,r,b=row['bounds']
        if not (r-l>=w*.7 and 0<b-t<=h*.12 and l<=box[0]<box[2]<=left<right<=r
                and t<=min(top,box[1])<max(bottom,box[3])<=b):
            continue
        def descendant(node):
            for _ in range(8):
                if node.get('parent_id')==row['id']:
                    return True
                node=by_id.get(node.get('parent_id'))
                if not node:
                    break
            return False
        proof=[label(n) for n in nodes if descendant(n) and len(label(n))>=4
               and (OFFER.search(label(n)) or re.search(r'贴息|息费',label(n)))
               and re.sub(r'\s+','',label(n)) in compact
               and l<=n['bounds'][0]<n['bounds'][2]<left and t<=n['bounds'][1]<n['bounds'][3]<=b
               and min(box[3],n['bounds'][3])>max(box[1],n['bounds'][1])
               and not re.search(r'领取|领券|购买|开通|加入购物车',label(n))]
        if len(set(proof))>=2 and any(re.search(r'\d',s) and (OFFER.search(s) or '折' in s) for s in proof):
            found[arrow['id']]=tap(arrow,'OPEN_DISCOUNT_PANEL','查看优惠明细')
    return next(iter(found.values())) if len(found)==1 else None


def _jd_compact_offer_text_action(observation, records):
    """Bind JD's captionless benefit strip to its own native row, not pixels.

    Some detail trees expose the clickable strip but omit its chevron. A
    same-row OCR chevron and two independently matching passive benefit labels
    identify this narrow case. The large product container is never a target.
    """
    if observation.get('package') != 'com.jingdong.app.mall' or page(observation) != 'PRODUCT_DETAIL':
        return None
    from guided_offer_regions import valid_records
    w,h=observation['width'],observation['height']
    if w<=0 or h<=0:
        return None
    nodes=observation.get('targets',[])
    words=valid_records(records)
    def box(n):
        b=n.get('bounds')
        return (isinstance(b,list) and len(b)==4 and all(type(v) is int for v in b)
                and 0<=b[0]<b[2]<=w and 0<=b[1]<b[3]<=h)
    def inside(a,b):
        return b[0]<=a[0]<a[2]<=b[2] and b[1]<=a[1]<a[3]<=b[3]
    def compact(text):
        return re.sub(r'\s+','',text)
    # These are descriptions of passive benefits, not claim/purchase commands.
    amount=r'\d+(?:\.\d+)?'
    passive=re.compile(r'(?:满'+amount+r'(?:已)?减'+amount+r'元?|白条减'+amount+r'元|下单返'+amount+r'折券)')
    interactive=re.compile(r'EditText|CheckBox|RadioButton|Switch|SeekBar|NumberPicker')
    def selectable(n):
        return any(source.get('editable') or source.get('checkable') or source.get('selected')
                   or source.get('checked') is not None for source in (n,n.get('native_target') or {}))
    found=[]
    for row in nodes:
        if (not box(row) or label(row) or not row.get('clickable')
                or not _visible_offer_entry(row,observation)
                or row.get('class')!='android.view.ViewGroup' or selectable(row)):
            continue
        l,t,r,b=area=row['bounds']
        if not (l<=w*.1 and r>=w*.9 and r-l>=w*.8 and 0<b-t<=h*.06 and h*.2<t<b<h*.8):
            continue
        local=[n for n in nodes if n is not row and box(n) and inside(n['bounds'],area)]
        # Same-sized duplicate rows, active labels, or controls inside the strip
        # make a parent ACTION_CLICK ambiguous. Empty nested layouts are allowed.
        if any(n['bounds']==area or selectable(n)
               or interactive.search(str(n.get('class','')))
               or (label(n) and (n.get('clickable') or not passive.fullmatch(compact(label(n)))))
               or (n.get('clickable') and not str(n.get('class','')).endswith(('Layout','ViewGroup')))
               for n in local):
            continue
        arrows=[x for x in words if re.fullmatch(r'[>〉》＞›»]',x['text'].strip()) and box(x)
                and inside(x['bounds'],area) and x['bounds'][0]>=w*.85
                and x['bounds'][2]-x['bounds'][0]<=w*.04 and x['bounds'][3]-x['bounds'][1]<=h*.03]
        if len(arrows)!=1:
            continue
        arrow=arrows[0]['bounds']
        terms=[n for n in local if label(n) and not n.get('clickable')
               and passive.fullmatch(compact(label(n))) and n['bounds'][2]<arrow[0]
               and min(n['bounds'][3],arrow[3])>max(n['bounds'][1],arrow[1])]
        supported=[]
        for term in terms:
            if any(box(x) and inside(x['bounds'],area) and x['bounds'][2]<arrow[0]
                   and min(x['bounds'][3],term['bounds'][3])>max(x['bounds'][1],term['bounds'][1])
                   and compact(label(term)) in compact(x['text']) for x in words):
                supported.append(label(term))
        if len(set(supported))<2:
            continue
        # The strip must be between a current displayed price and the adjacent
        # product title; a delivery, specification, or unrelated card is excluded.
        price=any(box(n) and 0<=t-n['bounds'][3]<=h*.13
                  and n['bounds'][0]<w*.3 and re.search(r'[¥￥]\s*\d',label(n)) for n in nodes)
        title=any(box(n) and 0<=n['bounds'][1]-b<=h*.04 and n['bounds'][2]-n['bounds'][0]>=w*.6
                  and 20<=len(label(n))<=180 and not re.search(r'[¥￥]|领取|开通|购买|加入购物车|^已选',label(n))
                  for n in nodes)
        if price and title:
            found.append(tap(row,'OPEN_DISCOUNT_PANEL','查看优惠明细'))
    return found[0] if len(found)==1 else None


def offer_text_action(observation, records):
    # Match an exact navigational caption to one small live clickable node.
    # A word inside a large picture or an adjacent claim button is insufficient.
    candidates = {}
    for r in records:
        name = label(r)
        bounds = r.get('bounds') or []
        if name not in ENTRY or len(bounds) != 4:
            continue
        x, y = (bounds[0]+bounds[2])//2, (bounds[1]+bounds[3])//2
        for n in observation['targets']:
            l, t, right, bottom = n['bounds']
            if (n.get('clickable') and (not label(n) or label(n) == name)
                    and l <= bounds[0] < bounds[2] <= right and t <= bounds[1] < bounds[3] <= bottom
                    and right-l <= observation['width']*.48 and bottom-t <= observation['height']*.11
                    and not any(re.search(r'领取|领券|领红包|收下|去使用|加入购物车|购买', label(row)) and
                        row['bounds'][0] <= x < row['bounds'][2] and row['bounds'][1] <= y < row['bounds'][3] and
                        (row['bounds'][2]-row['bounds'][0])*(row['bounds'][3]-row['bounds'][1]) < observation['width']*observation['height']*.4
                        for row in observation['targets'])):
                candidates[n['id']] = tap(n, 'OPEN_DISCOUNT_PANEL', name)
    if candidates:
        return next(iter(candidates.values())) if len(candidates) == 1 else None
    return _jd_offer_text_action(observation, records) or _jd_compact_offer_text_action(observation, records)


def same_control(before, action, after, rebound):
    def anchor(o, a):
        n = next((n for n in o['targets'] if n['id'] == a['target_id']), {})
        return n.get('text'), n.get('resource_id'), n.get('class'), n.get('bounds')
    return bool(action and rebound and anchor(before, action) == anchor(after, rebound))


def add_facts(observation, records):
    lines = texts(observation) + [r.get('text', '').strip() for r in records]
    specifications = list(dict.fromkeys(s for s in lines if SPEC.match(s)))
    quantities = {int(m[1]) for s in lines if (m := re.fullmatch(r'(?:购买数量|商品数量|数量)[:： ]*(\d+)\s*件?', s))}
    return {'spec': '、'.join(specifications) or None, 'quantity': next(iter(quantities)) if len(quantities) == 1 else None,
            'receipt': next((s for s in lines if RECEIPT.fullmatch(s)), None)}


def selected_operation(observation):
    return (observation.get('native_state') or {}).get('selectedSkuAdd', {}).get('operation', 'add')


def selected_sku(observation):
    bound = (observation.get('native_state') or {}).get('selectedSkuAdd') or {}
    spec, quantity = bound.get('spec'), bound.get('quantity')
    spec = spec.strip() if isinstance(spec, str) and spec.strip() else None
    quantity = quantity if type(quantity) is int and quantity > 0 else None
    if bound.get('visual'):
        box = bound.get('bounds') or []
        if (bound.get('targetRef') != 'visual:selected-add' or len(box) != 4
                or not all(type(v) is int for v in box)):
            return None
        node = {'id': bound['targetRef'], 'text': bound.get('text', ''), 'bounds': box,
                'center': [(box[0]+box[2])//2, (box[1]+box[3])//2], 'clickable': True}
        return node, spec, quantity
    nodes = [n for n in observation.get('targets', []) if n.get('id') == bound.get('targetRef')
             and n.get('clickable') and (n.get('native_target') or {}).get('enabled', True)
             and n['bounds'][2]-n['bounds'][0] >= observation['width']*.25
             and n['center'][1] > observation['height']*.75]
    return (nodes[0], spec, quantity) if len(nodes) == 1 else None


def same_spec(actual, expected):
    def canonical(value):
        raw = unicodedata.normalize('NFKC', str(value or '')).casefold()
        raw = re.sub(r'(?:已选择?|商品规格|规格|型号|颜色分类|机身内存|存储容量)\s*:\s*', '', raw)
        return re.findall(r'[a-z]+|\d+(?:\.\d+)?|[\u4e00-\u9fff]+', raw)
    left, right = canonical(actual), canonical(expected)
    # Keep numeric dimensions in order (e.g. RAM and storage). A single capacity
    # and colour may be listed in either order on the SKU sheet and cart row.
    if left and left == right:
        return True
    return (len([x for x in left if x[0].isdigit()]) == 1 and sorted(left) == sorted(right))


def bind_selected_price(facts):
    conflict = spec_conflict(facts.get('spec'), facts.get('expected_spec'))
    facts['spec_conflict'] = conflict
    confirmed = (facts.get('title') and not conflict
                 and (not facts.get('selection_review_required') or facts.get('selection_image_supported'))
                 and facts.get('quantity') is not None
                 and facts.get('quantity') == facts.get('expected_quantity', facts.get('quantity')))
    facts['selected_sku_in_cart'] = bool(confirmed)
    if not confirmed:
        facts['target_total_minor'] = None
        facts['threshold'] = None


def spec_conflict(actual, expected):
    """Missing/truncated SKU text is fine; reject only comparable explicit contradictions."""
    if not actual or not expected or same_spec(actual, expected):
        return False
    def dimensions(value):
        raw = unicodedata.normalize('NFKC', value).casefold()
        capacity = re.findall(r'(\d+(?:\.\d+)?)\s*(tb|gb|mb|t|g)(?![a-z])', raw)
        return [Decimal(n) * {'tb': 1024, 't': 1024, 'gb': 1, 'g': 1, 'mb': Decimal(1)/1024}[u] for n, u in capacity]
    left, right = dimensions(actual), dimensions(expected)
    if left and right:
        if len(left) == len(right) and left != right:
            return True
        if any(v not in right for v in left):
            return True
    colors = {'黑色', '白色', '蓝色', '绿色', '紫色', '粉色', '银色', '金色', '深空灰', '星光色'}
    a, b = {c for c in colors if c in actual}, {c for c in colors if c in expected}
    return bool(a and b and a.isdisjoint(b))


def sku_cart_quantity(observation):
    amounts = {int(match[1]) for text in texts(observation) if (match := re.fullmatch(
        r'(?:该|此|当前)规格(?:购物车中?|在购物车中?)已有\s*(\d+)\s*件', text.strip()))}
    return amounts.pop() if len(amounts) == 1 else None


def reconcile_add(evidence, facts):
    if not evidence or not evidence.get('selection_frame_ref') or not facts:
        return
    matched = bool(facts.get('title') and not facts.get('spec_conflict'))
    evidence['cart_quantity'] = facts.get('quantity') if matched else None
    previous, current = evidence.get('prior_cart_quantity'), evidence['cart_quantity']
    if (not evidence.get('receipt') and evidence.get('dispatch') in {'sent', 'uncertain'}
            and same_spec(evidence.get('spec'), facts.get('spec'))
            and type(previous) is int and type(current) is int and type(evidence.get('quantity')) is int
            and current == previous + evidence['quantity']):
        evidence.update(receipt='同规格购物车数量由 %d 件增至 %d 件' % (previous, current), receipt_source='cart_quantity')


def panel_terms(observation, records):
    items = offers(observation) + offers({'targets': records})
    return list({o['text']: o for o in items if TERM.search(o['text']) or subsidy_claim(o['text'])}.values())[:24]


def offer_application(text):
    if re.search(r'未使用|未抵扣|可领取|待领取|未领取|需领取|需凑单|还差|再买|再凑|满\s*\d', text) or (
            SUBSIDY.search(text) and CLAIM.search(text)):
        # A threshold may also be explicitly applied in this cart.
        return 'applied' if re.search(r'已抵扣|已抵减|已使用|已减', text) and not re.search(r'未使用|未抵扣', text) else 'conditional'
    if re.search(r'已抵扣|已抵减|已使用|已减|已享优惠|已计入', text):
        return 'applied'
    return 'observed'


def search_caption(observation):
    candidates = [
        node
        for node in observation['targets']
        if nav.top(node, observation)
        and not node.get('editable')
        and (
            str(node.get('resource_id') or '').endswith('/searchEdit')
            or re.match(r'.+?\s+搜索栏内容', node.get('text', ''))
        )
    ]
    return candidates[0] if len(candidates) == 1 else None


def search_scope(observation, assessment):
    header = [label(t) for t in observation['targets'] if nav.top(t, observation)]
    if any(re.search(r'外卖搜索|搜附近门店|附近门店搜索|小时达搜索|秒送搜索|即时零售搜索', text) for text in header):
        return 'LOCAL_DELIVERY'
    return assessment.get('search_scope', 'UNKNOWN')


def result_query(observation, assessment):
    caption = search_caption(observation) or {}
    raw = assessment.get('search_query') or caption.get('value') or caption.get('text') or ''
    return raw.split('搜索栏内容')[0].strip()


def empty_results(observation):
    return any(re.fullmatch(r'(?:暂[时未无]*|没有|未能|未|没)(?:搜到|找到|搜索到)?(?:相关|匹配|符合条件的|符合搜索条件的)(?:商品|宝贝|结果)[哦呢~～！!。]*', label(t))
               for t in observation.get('targets', []))


def tap(node, intent, description):
    if not node:
        return None
    point = node.get('preferred_point') or node['center']
    return {
        'type': 'tap',
        'target_id': node['id'],
        'target_text': description,
        'native_intent': intent,
        'x': point[0],
        'y': point[1],
    }


def offers(observation):
    result = []
    nodes = observation.get('targets', [])
    groups = {}
    for node in nodes:
        if node.get('parent_id') and node.get('text'):
            groups.setdefault(node['parent_id'], []).append(node['text'].strip())
    for node in nodes:
        line = node.get('text', '').strip()
        if not OFFER.search(line) or label({'text': line}) in ENTRY:
            continue
        siblings = groups.get(node.get('parent_id'), [])
        if 1 < len(siblings) <= 6 and sum(bool(re.search(r'优惠券|红包', s)) for s in siblings) <= 1:
            details = [
                s
                for s in siblings
                if s != line
                and re.fullmatch(r'(?:[¥￥]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?元|可领取|已领取|已抵扣|限领\d+张|满\d+元可用'
                                 r'|\d+(?:\.\d+)?%|(?:至高|最高)(?:立?减|补贴?)?\s*[¥￥]?\d+(?:\.\d+)?元?'
                                 r'|立即领取|去领取|去领|立即领|领取资格|领取补贴)', s)
            ]
            line = '，'.join([line, *details])
        state = (
            '已抵扣'
            if re.search(r'已抵扣|已抵减|已使用', line)
            else '已领取'
            if '已领' in line
            else '可领取'
            if re.search(r'可领|领取|待领', line)
            else '是否已使用未知'
        )
        item = {'text': line[:200], 'state': state}
        if item not in result:
            result.append(item)
    return result[:24]


def _key(value):
    return re.sub(r'[\W_]+', '', str(value or '').casefold())


# A shop badge drawn before a title is read from a screenshot as "天猫 小米18Pro…".
# Only a badge set apart by a space is dropped: "天猫精灵…" is a brand and
# "京东自营小米…" carries no separate badge evidence.
SEPARATE_TITLE_BADGE = re.compile(r'^\s*(?:天猫国际|天猫超市|天猫|淘宝|京东超市|京东自营|京东|自营)\s+')


def matches_title(left, right):
    left, right = (_key(SEPARATE_TITLE_BADGE.sub('', str(v or ''))) for v in (left, right))
    return (len(left) >= 4 and left == right) or (
        min(len(left), len(right)) >= 8 and (left.startswith(right) or right.startswith(left))
    )


def cart_title_key(value):
    text=unicodedata.normalize('NFKC',str(value or '')).casefold()
    for alias, canonical in CART_IDENTITY['brand_aliases'].items():
        text=re.sub(r'(?<![a-z])'+re.escape(alias)+r'(?![a-z])',canonical,text)
    for observed, canonical in CART_IDENTITY['title_word_variants'].items():
        text=text.replace(observed,canonical)
    # Retailer names alone cannot identify a product, even when the detail
    # title includes the retailer as a suffix.
    for suffix in CART_IDENTITY['retailer_suffixes']:
        text=text.replace(suffix,'')
    return _key(text)


CART_TITLE_OCR_RATIO = .85


def _cart_model_key(value):
    # Removing spaces must not turn "Max 2亿像素" into model "Max2".
    # Marketing measurements are not product generations; actual model digits
    # (17/18, X90/X80, Pro2/Pro3) remain part of the conflict check.
    text=unicodedata.normalize('NFKC',str(value or '')).casefold()
    text=re.sub(r'\d+(?:\.\d+)?\s*(?:(?:亿|万)?\s*像素|英寸|寸|mah|毫安时?|hz|赫兹|尼特|nit)', '', text)
    return cart_title_key(text)


def cart_name_matches(known, visible):
    """Match a meaningful visible fragment; cart titles need not repeat the full detail title."""
    # A quantity merged by OCR is not part of the product model.
    visible = str(visible or '')
    # X90/X80 can be a model suffix, not an OCR-merged quantity. Only strip an
    # ambiguous ASCII multiplier when the known model has no such X generation.
    has_x_model=bool(re.search(r'[a-z]*x\d+',_cart_model_key(known)))
    quantity_pattern=r'×\s*\d+(?:件)?\s*$' if has_x_model else r'(?:\s+[xX]|×)\s*\d+(?:件)?\s*$'
    visible = re.sub(quantity_pattern, '', visible)
    left, right = cart_title_key(known), cart_title_key(visible)
    if not left or not right:
        return False
    # Similar model names (e.g. iPhone 17 vs 18) must not match by brand alone.
    pattern = r'([a-z]{2,}|小米|华为|荣耀|红米)(\d+)'
    model_left,model_right=_cart_model_key(known),_cart_model_key(visible)
    known_models = re.findall(pattern, model_left)
    complete = set()
    for token in re.finditer(pattern, model_right):
        brand, number = token.groups()
        expected = {n for b, n in known_models if b == brand}
        if not expected or number in expected:
            complete.add((brand, number))
            continue
        # A repeated brand can be cut at the right edge: 小米18 Pro小米1.
        # Require the whole visible title to be a prefix and a prior COMPLETE
        # occurrence; a lone 小米1 or a different full model still conflicts.
        clipped = (CART_IDENTITY.get('truncated_repeated_model') == 'known_title_prefix_with_prior_complete_model'
                   and token.end() == len(model_right) and model_left.startswith(model_right)
                   and any(n.startswith(number) and (brand, n) in complete for n in expected))
        if not clipped:
            return False
    match = SequenceMatcher(None, left, right, autojunk=False).find_longest_match()
    overlap = left[match.a:match.a + match.size]
    minimum = CART_IDENTITY['minimum_product_fragment'] if len(re.findall(r'[\u4e00-\u9fff]', overlap)) >= 4 else 8
    shortest = min(len(left), len(right))
    if match.size >= minimum and (match.size == shortest if shortest < 8 else match.size / shortest >= CART_IDENTITY['minimum_fragment_ratio']):
        return True
    # OCR misreads a letter or two inside the same title (2026-11-27 Taobao cart:
    # "小米17utra侠卡版" for "小米17ultra徕卡版" dropped the user's selected row). Model
    # numbers were already required to agree above.
    return shortest >= 8 and SequenceMatcher(None, left, right, autojunk=False).ratio() >= CART_TITLE_OCR_RATIO


def _amount(value):
    return int(Decimal(value) * 100)


def yuan(minor):
    return format(Decimal(minor) / 100, 'f')


def money_matches(text, minor):
    return any(_amount(match[1]) == minor for match in re.finditer(r'(?:[¥￥]|合计[:：\s]*)\s*' + MONEY, text))


def footer_selection(lines):
    counts = set()
    for line in lines:
        count=cart_footer.checkout_count(line)
        if count is not None:
            counts.add(count)
        hit = re.fullmatch(r'已(?:选(?:择)?|勾选)(?:商品)?[：:\s]*(\d+)\s*件(?:商品|宝贝)?', line.strip())
        if hit:
            counts.add(int(hit[1]))
    return counts.pop() if len(counts) == 1 else None


def cart_facts(observation, title, quantity, selected_spec=None):
    nodes = observation.get('targets', [])
    by_id = {n['id']: n for n in nodes}

    def ancestors(node):
        result = []
        while node and node['id'] not in result and len(result) < 40:
            result.append(node['id'])
            node = by_id.get(node.get('parent_id'))
        return result

    paths = {n['id']: ancestors(n) for n in nodes}
    candidates = [n for n in nodes if not re.search(r'全选|结算|合计|商品数量', label(n))
                  and cart_name_matches(title, label(n))]
    candidate_ids = {n['id'] for n in candidates}
    candidates = [n for n in candidates if not candidate_ids.intersection(paths[n['id']][1:])]
    def find_row(candidate):
        for ancestor in paths[candidate['id']]:
            group = [n for n in nodes if ancestor in paths[n['id']]]
            if any('全选' in label(n) or '结算' in label(n) for n in group):
                break
            controls = [n for n in group if re.search(r'商品数量\s*\d+件|^数量[:： ]*\d+$|^[×xX]\s*\d+$', label(n))]
            if len(controls) == 1:
                return group, ancestor
        return [], None

    def row_spec(group):
        return next((label(n) for n in group if label(n) and (
            str(n.get('resource_id') or '').endswith(('/j_', '/sku', '/sku_info'))
            or SPEC.match(label(n)))), None)

    rows = [(candidate, *find_row(candidate)) for candidate in candidates]
    # A confirmed handoff SKU can disambiguate same-title rows, but not duplicate exact SKUs.
    if len(rows)>1 and selected_spec:
        exact=[r for r in rows if same_spec(row_spec(r[1]),selected_spec)]
        if len(exact)==1:rows=exact
    candidate, row, scope = rows[0] if len(rows) == 1 else (None, [], None)
    row_text = [label(n) for n in row]
    qty = next(
        (
            int(re.search(r'\d+', s).group())
            for s in row_text
            if re.search(r'商品数量\s*\d+件|^数量[:： ]*\d+$|^[×xX]\s*\d+$', s)
        ),
        None,
    )
    spec = row_spec(row)
    selected = any(n.get('checked') is True or re.search(r'^已选中[,，].*复选框', label(n)) for n in row)
    count = footer_selection(label(n) for n in nodes if n['center'][1] >= observation['height']*.65
                             or re.match(r'^(?:去)?结算\s*[(（]\d+[)）]', label(n)))
    totals = set()
    for n in nodes:
        if n['bounds'][1] < observation['height'] * 0.65:
            continue
        raw = label(n)
        found = re.match(r'^(?:合计|总计|合計)[:：\s]*[¥￥]?\s*' + MONEY, raw)
        if not found and str(n.get('resource_id') or '').endswith('/s9'):
            found = re.match(r'^[¥￥]\s*' + MONEY, raw)
        if found:
            totals.add(_amount(found[1]))
    total = next(iter(totals)) if len(totals) == 1 else None
    threshold = None
    if scope:
        evidence = list(row)
        for parent in paths[scope][1:]:
            group = [n for n in nodes if parent in paths[n['id']]]
            if any('全选' in label(n) or '结算' in label(n) for n in group):
                break
            markers = [n for n in group if (n['id'] == parent or n.get('parent_id') == parent)
                       and re.search(r'活动商品|参与活动|本组|本店满减', label(n))]
            if len(markers) == 1:
                marker = markers[0]['id']
                evidence = row + [n for n in group if n['id'] == marker or n.get('parent_id') == parent
                                  or (marker != parent and marker in paths[n['id']])]
                break
        matches = {
            m.group(0): (m[1], m[2])
            for n in evidence
            if not re.search(r'开通|会员专享|以旧换新', label(n)) and (m := GAP.search(label(n)))
        }
        if len(matches) == 1:
            raw, (gap, saving) = next(iter(matches.items()))
            threshold = {'text': raw, 'gap_minor': _amount(gap), 'saving_minor': _amount(saving)}
    facts = {
        'title': label(candidate) if row else None,
        'row_bounds': [min(n['bounds'][0] for n in row), min(n['bounds'][1] for n in row),
                       max(n['bounds'][2] for n in row), max(n['bounds'][3] for n in row)] if row else None,
        'spec': spec,
        'quantity': qty,
        'selected': selected if row else None,
        'selected_count': count,
        'cart_total_minor': total,
        'target_total_minor': total if selected and count == 1 and qty == quantity else None,
        'threshold': threshold,
        'expected_quantity': quantity,
        'matching_rows': len(rows),
    }
    if selected_spec:
        facts['expected_spec'] = selected_spec
    bind_selected_price(facts)
    return facts


def cart_selection_action(observation, facts):
    """Select only the uniquely identified SKU row; never touch checkout or all-select."""
    if (not facts.get('title') or facts.get('matching_rows') != 1 or facts.get('spec_conflict')
            or facts.get('selection_review_required') and not facts.get('selection_image_supported')
            or facts.get('quantity') != facts.get('expected_quantity')):
        return None
    box = facts.get('row_bounds')
    if not box:
        return None
    controls = [n for n in observation.get('targets', []) if n.get('clickable') and type(n.get('checked')) is bool
                and box[0] <= n['center'][0] <= box[2] and box[1] <= n['center'][1] <= box[3]
                and not re.search(r'全选|店铺|结算', label(n))]
    if len(controls) == 1 and controls[0]['checked'] is False:
        return tap(controls[0], 'SELECT_CART_ROW', '勾选本次所选商品')
    return None


def cart_rows(observation):
    """Identify individual native item scopes; shop/all-select controls never qualify."""
    nodes=observation.get('targets',[]);by_id={n['id']:n for n in nodes};found={}
    def path(n):
        seen=[]
        while n and n['id'] not in seen and len(seen)<40:
            seen.append(n['id']);n=by_id.get(n.get('parent_id'))
        return seen
    paths={n['id']:path(n) for n in nodes}
    quantity=re.compile(r'商品数量\s*(\d+)件|^数量[:： ]*(\d+)$|^[×xX]\s*(\d+)$')
    for q in nodes:
        m=quantity.search(label(q))
        if not m:continue
        for parent in paths[q['id']][1:]:
            group=[n for n in nodes if parent in paths[n['id']]]
            if any(re.search(r'全选|结算',label(n)) for n in group):break
            if sum(bool(quantity.search(label(n))) for n in group)!=1:break
            checks=[n for n in group if n.get('clickable') and type(n.get('checked')) is bool
                    and not re.search(r'全选|店铺|结算',label(n))]
            if len(checks)!=1:continue
            titles=[n for n in group if label(n) and not quantity.search(label(n)) and n not in checks
                    and not SPEC.match(label(n)) and not re.match(r'^[¥￥]|^(?:合计|优惠|满\d|还差)',label(n))]
            if not titles:continue
            title=label(next((n for n in titles if n['id']==parent),titles[0]))
            spec=next((label(n) for n in group if SPEC.match(label(n)) or str(n.get('resource_id') or '').endswith(('/j_','/sku','/sku_info'))),None)
            found[parent]={'title':title,'spec':spec,'quantity':int(next(v for v in m.groups() if v)),
                'selected':checks[0]['checked'],'checkbox_target':checks[0],
                'row_bounds':[min(n['bounds'][0] for n in group),min(n['bounds'][1] for n in group),
                              max(n['bounds'][2] for n in group),max(n['bounds'][3] for n in group)]}
            break
    return list(found.values())


def checkout_side_totals(records):
    """The unlabeled amount printed directly left of the checkout button.

    JD's 2026-12 cart footer shows "¥406.09 [领券结算(1)]" with no "合计"
    label (0.6.0 run: the quote then waited 21.7 s for a model read). Only the
    nearest record on the button's own row counts, and only a bare currency
    amount with explicit two-digit decimals; "共减¥82.91 明细" and counts never
    qualify. An integer such as OCR "¥2139900" may have lost its decimal point
    (21399.00), so it still needs the model plus pixel decimal proof.
    """
    found = []
    for control in records:
        if not cart_footer.checkout_control(control['text']):
            continue
        box = control['bounds']
        left = [r for r in records if r is not control and r['bounds'][2] <= box[0] + 4
                and min(r['bounds'][3], box[3]) > max(r['bounds'][1], box[1])]
        if not left:
            continue
        nearest = max(left, key=lambda r: r['bounds'][2])
        height = max(nearest['bounds'][3] - nearest['bounds'][1], box[3] - box[1])
        if (box[0] - nearest['bounds'][2] <= height * 3
                and re.fullmatch(r'[¥￥]\s*[0-9]+\.[0-9]{2}', nearest['text'].strip())):
            found.append({**nearest, 'text': re.sub(r'\s', '', nearest['text'])})
    return found


def read_cart_total(facts, words, height, quantity):
    words = cart_footer_records(words, height)
    footer = [r.get('text', '').strip() for r in words if len(r.get('bounds', [])) == 4 and r['bounds'][1] >= height*.65]
    from guided_offer_regions import valid_records
    records=[r for r in valid_records(words) if r['bounds'][1]>=height*.65]
    # OCR may split the footer label, currency and number. Join adjacent pieces
    # on that same row, never numbers from product rows or unrelated labels.
    for first in records:
        if not (re.fullmatch(r'(?:合计|总计)[:：]?',first['text'].strip()) or
                cart_footer.checkout_control(first['text'])): continue
        box=first['bounds']; candidates=sorted([r for r in records if r['bounds'][0]>=box[2]
            and min(r['bounds'][3],box[3])>max(r['bounds'][1],box[1])],key=lambda r:r['bounds'][0])
        text=first['text']; previous=box
        for row in candidates[:3]:
            if row['bounds'][0]-previous[2]>max(previous[3]-previous[1],row['bounds'][3]-row['bounds'][1])*3: break
            text+=row['text']; footer.append(text); previous=row['bounds']
    beside = checkout_side_totals(records)
    footer += ['合计' + row['text'] for row in beside]
    totals = {_amount(m[1]) for line in footer if (m := re.fullmatch(r'(?:合计|总计)[:：\s]*[¥￥]?\s*' + MONEY + r'元?', line))}
    if len(totals)>1:
        facts['cart_total_minor']=None
        if 'cart_total_minor' not in facts.setdefault('footer_conflicts',[]):
            facts['footer_conflicts'].append('cart_total_minor')
    if len(totals) == 1 and facts['cart_total_minor'] is None:
        facts['cart_total_minor'] = totals.pop()
        facts['total_evidence'] = [{'text':r['text'],'original_text':r.get('original_text',r['text']),
            'bounds':r['bounds']} for r in records if re.match(r'^(?:合计|总计)',r['text'])] + [
            {'text':r['text'],'original_text':r.get('original_text',r['text']),'bounds':r['bounds'],
             'basis':'amount_beside_checkout'} for r in beside]
    counts={count for line in footer if (count:=footer_selection([line])) is not None}
    if len(counts)>1:
        facts['selected_count']=None
        if 'selected_count' not in facts.setdefault('footer_conflicts',[]):
            facts['footer_conflicts'].append('selected_count')
    elif facts['selected_count'] is None:
        facts['selected_count'] = footer_selection(footer)
    if facts['selected'] and facts['selected_count'] == 1 and facts['quantity'] == quantity:
        facts['target_total_minor'] = facts['cart_total_minor']
    bind_selected_price(facts)


def missing_cart(facts):
    if facts.get('quote_scope') == 'user_selected_cart':
        from guided_user_cart import gaps
        return gaps(facts)
    missing = [name for key, name in [('title', '目标商品行'), ('quantity', '数量'),
               ('selected_count', '勾选件数'), ('cart_total_minor', '合计')] if facts.get(key) is None]
    if facts.get('selected') is not True:
        missing.append('目标商品的勾选')
    if facts.get('isolation_required') and facts.get('selected_count') != 1:
        missing.append('仅勾选本轮商品')
    if facts.get('matching_rows', 0) > 1:
        missing[0:1] = ['多个名称相符的商品行，请让本次商品单独可见']
    if facts.get('selection_review_required') and not facts.get('selection_image_supported'):
        missing.append('与规格截图一致的商品和数量')
    if facts.get('spec_conflict'):
        missing.append('与所选规格「%s」一致的商品行' % facts['expected_spec'])
    if facts.get('expected_quantity') and facts.get('quantity') and facts['quantity'] != facts['expected_quantity']:
        missing.append('所选数量 %s' % facts['expected_quantity'])
    return missing


def cart_gaps(facts, ref):
    return [{'field':label,'reason':(facts.get('image_diagnostic') or {}).get('reason','not_observed'),
             'evidence_ref':ref,'scope':'current_cart','suggested_action':'reread_current_cart',
             'blocks_cart_quote':True} for label in missing_cart(facts)]


def supplement_cart(facts, model, words, title, quantity):
    """Only complete facts for a unique, already located row. Never borrow a sibling SKU."""
    if not facts.get('title') or not model.get('target_found') or not cart_name_matches(title, model.get('product_title')):
        return
    rect = facts.get('row_bounds')
    if not rect:
        return
    lines = [_key(r.get('text')) for r in words if len(r.get('bounds', [])) == 4 and
             rect[0] <= r['bounds'][0] < r['bounds'][2] <= rect[2] and rect[1] <= r['bounds'][1] < r['bounds'][3] <= rect[3]]
    if not facts.get('spec') and model.get('quantity') == facts.get('quantity') and facts.get('selected_count') == 1:
        values = [str(v['value']) for v in model.get('configuration', []) if v.get('value')]
        if values and all(any(_key(value) == line for line in lines) for value in values):
            facts['spec'] = '、'.join(values)
    if (facts.get('cart_total_minor') is not None and facts.get('selected') is True
            and facts.get('selected_count') == 1 and facts.get('quantity') == quantity):
        facts['target_total_minor'] = facts['cart_total_minor']
    bind_selected_price(facts)


def cart_note(facts):
    if facts.get('quote_scope') == 'user_selected_cart':
        count, total = facts.get('selected_count'), facts.get('basket_total_minor')
        return ('你选择的待结算商品：%s，购物车合计 %s。' % (
            ('已选 %s 件' % count) if count is not None else '件数待核',
            (yuan(total) + ' 元') if total is not None else '待核')) + threshold_note(facts)
    parts = [
        facts.get('title') or '目标商品行待核',
        ('加购前所选：' + facts['expected_spec']) if facts.get('expected_spec') else facts.get('spec'),
        '数量 %s' % facts['quantity'] if facts.get('quantity') else '数量待核',
    ]
    total = facts.get('cart_total_minor')
    if facts.get('target_total_minor') is not None:
        parts.append('仅选目标商品，购物车合计 %s 元' % yuan(total))
    elif total is not None:
        parts.append('当前勾选范围合计 %s 元，不能作为目标单品价' % yuan(total))
    else:
        parts.append('当前未读到购物车合计')
    threshold = facts.get('threshold')
    if threshold:
        net = threshold['gap_minor'] - threshold['saving_minor']
        parts.append(
            '本组%s。按差额补足、其他优惠不变，%s。'
            % (threshold['text'], '仍多花 %s 元，没有需要的商品可以不凑' % yuan(net) if net > 0 else '是否值得凑取决于实际加购金额')
        )
    else:
        parts.append('当前页面未见可核实的目标凑单机会')
    return '；'.join(p for p in parts if p)


def threshold_note(facts):
    """Describe recorded 满减 rows; the basket total above already reflects the platform's math."""
    found = facts.get('threshold_promotions') or {}
    status = {'applied': '已满足', 'gap': '未满足', 'listed': '页面可见'}
    rows, seen = [], set()
    for row in found.get('promotions', []):
        # Every cart line repeats its tag ("可享满500减50 >7天价保"); list each rule once.
        rule = re.search(r'满\s*(\d+(?:\.\d+)?)\s*元?\s*[减減]\s*(\d+(?:\.\d+)?)', row['text'])
        key = (rule.groups() if rule else row['text'], row['status'])
        if key in seen:
            continue
        seen.add(key)
        rows.append('%s（%s）' % (re.sub(r'^[%\s]+', '', row['text']), status.get(row['status'], '待核')))
    total = found.get('discount_total_minor')
    if total is not None:
        rows.append('底部显示共优惠 %s 元' % yuan(total))
    return ('满减：' + '；'.join(rows) + '。') if rows else ''


def cart_headline(facts):
    if facts.get('quote_scope') == 'user_selected_cart':
        return cart_note({**facts, 'threshold_promotions': None})
    identity = re.sub(r'^(?:已选|规格|型号)[:：]\s*', '', facts.get('expected_spec') or facts.get('spec') or facts['title']) if facts.get('title') else '目标商品待核'
    quantity = '×%s' % facts['quantity'] if facts.get('quantity') else ' · 数量待核'
    count, total = facts.get('selected_count'), facts.get('cart_total_minor')
    scope = '仅本件' if facts.get('target_total_minor') is not None else '已选%s件合计' % count if count is not None else '勾选范围待核'
    return '%s%s · %s%s' % (identity, quantity, scope, ' ¥' + yuan(total) if total is not None else ' · 合计待核')


SHOP_NAME = re.compile(r'^[\u4e00-\u9fffA-Za-z0-9（）()·&\- ]{1,24}(?:官方旗舰店|旗舰店|专卖店|专营店|官方店|自营店)$|^京东自营$')


def detail_shop(observation):
    """The shop name shown as its own node on a product page, if exactly one."""
    names = {label(n).strip() for n in observation.get('targets', []) if SHOP_NAME.match(label(n).strip())}
    return next(iter(names)) if len(names) == 1 else None


def standalone_subsidies(observation):
    """Subsidy rows shown on the product page itself, outside any offer drawer.

    A claim button stays a reading; nothing here taps it.
    """
    rows = [o for o in offers(observation) if subsidy_claim(o['text'])]
    lines = {o['text'] for o in rows}
    nodes = observation.get('targets', [])
    groups = {}
    for node in nodes:
        if node.get('parent_id') and label(node):
            groups.setdefault(node['parent_id'], []).append(label(node))
    for node in nodes:
        name = label(node)
        if not SUBSIDY.search(name) or any(name in line for line in lines):
            continue
        # A bare "国家补贴" caption joins its own row's amount and claim button.
        siblings = [s for s in groups.get(node.get('parent_id'), []) if s != name][:5]
        text = '，'.join([name, *[s for s in siblings if TERM.search(s) or CLAIM.search(s)]])
        if subsidy_claim(text) and text not in lines:
            lines.add(text)
            rows.append({'text': text[:200], 'state': '可领取' if CLAIM.search(text) else '是否已使用未知'})
    return rows[:6]
