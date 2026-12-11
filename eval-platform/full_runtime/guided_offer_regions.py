"""Spatial OCR evidence, adapted from PriceLens's sibling-fragment grouping idea.

No upstream code is copied. Numbers and eligibility words are never fuzzy-matched.
"""
import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path


# ML Kit's Chinese model often returns traditional glyphs for simplified screen text
# (2026-11-27 Taobao cart: "黑銀色" for 黑银色 dropped the user's selected row).
TRADITIONAL = str.maketrans('銀換補紅價貨優減滿選擇號規顏藍綠機寶運費種類單雙現預計積贈禮間時當後張條長電視腦筆記線頭隻幣領劵購買車','银换补红价货优减满选择号规颜蓝绿机宝运费种类单双现预计积赠礼间时当后张条长电视脑笔记线头只币领券购买车')


def canonical(text):
    return re.sub(r'[^\w%¥]+', '', unicodedata.normalize('NFKC', str(text or '')).casefold().replace('￥', '¥')
                  .replace('満', '满').replace('貼', '贴').replace('亨赠', '享赠').replace('亨国家', '享国家')
                  .replace('教码消费券', '数码消费券').translate(TRADITIONAL))


def valid_records(records):
    result=[]
    for row in records:
        bounds=row.get('bounds')
        if isinstance(bounds,dict): bounds=[bounds.get(k) for k in ('left','top','right','bottom')]
        if (isinstance(bounds,list) and len(bounds)==4 and all(type(v) is int for v in bounds)
                and bounds[0]<bounds[2] and bounds[1]<bounds[3] and row.get('text')):
            result.append({**row,'bounds':bounds})
    return result


def local_records(bounds, records):
    if not isinstance(bounds, list) or len(bounds) != 4 or not all(type(v) is int for v in bounds):
        return []
    l,t,r,b = bounds
    if l < 0 or t < 0 or r <= l or b <= t:
        return []
    return [v for v in valid_records(records) if l-4 <= v['bounds'][0] and t-4 <= v['bounds'][1]
            and v['bounds'][2] <= r+4 and v['bounds'][3] <= b+4]


def regions(records):
    rows = valid_records(records)
    labels = [r for r in rows if re.search(r'优惠.?券|立减\d+(?:\.\d+)?元',r['text'])
              and len(r['text']) < 55]
    result = []
    for label in labels:
        l,t,r,b = label['bounds']; line = b-t
        group = [v for v in rows if t-line*3 <= v['bounds'][1] and v['bounds'][3] <= b+line*3]
        # Two card labels in one band cannot safely share monetary fragments.
        if sum(v in labels for v in group) != 1 or not any(re.fullmatch(r'[¥￥]\s*\d+(?:\.\d{1,2})?', v['text']) for v in group):
            continue
        bounds = [min(v['bounds'][0] for v in group), min(v['bounds'][1] for v in group),
                  max(v['bounds'][2] for v in group), max(v['bounds'][3] for v in group)]
        result.append({'id': 'offer_region_%d' % len(result), 'bounds': bounds,
                       'records': sorted(group,key=lambda v:(v['bounds'][1],v['bounds'][0]))})
    # A direct reduction can put its amount and name in one OCR line. Keep the
    # adjacent qualification/status in that card, excluding the previous coupon.
    for label in rows:
        if not re.fullmatch(r'[¥￥]?\s*\d+(?:\.\d{1,2})?\s*立减优惠',label['text'].strip()):continue
        l,t,r,b=label['bounds'];line=b-t
        group=[v for v in rows if t-line<=v['bounds'][1] and v['bounds'][3]<=b+line]
        if sum(bool(re.search(r'优惠.?券|立减优惠',v['text'])) for v in group)!=1:continue
        bounds=[min(v['bounds'][0] for v in group),min(v['bounds'][1] for v in group),
                max(v['bounds'][2] for v in group),max(v['bounds'][3] for v in group)]
        result.append({'id':'offer_region_%d'%len(result),'bounds':bounds,'records':group})
    return result


# Glyph-confusable characters for OCR comparison (2026-12-09). "observed" pairs come
# from DealPilot's own ML Kit logs (坏/环, 枳/积, 朴/补, 亨/享 ...); "glyph" pairs are
# characters whose rendered shapes are nearly identical. Only one-for-one swaps of
# these pairs are tolerated, and never on a critical character below.
_CONFUSABLE_DATA = json.loads(Path(__file__).with_name('ocr_confusables.json').read_text())
CONFUSABLE = {}
for _pair in _CONFUSABLE_DATA['observed'] + _CONFUSABLE_DATA['glyph']:
    CONFUSABLE.setdefault(_pair[0], set()).add(_pair[1])
    CONFUSABLE.setdefault(_pair[1], set()).add(_pair[0])
# Characters that tell variants or eligibility apart: digits/letters (checked by
# isascii), colours, sizes, quantities and negation. These must match exactly.
CRITICAL = set('不未已可无非有黑白红橙黄绿青蓝紫灰银金粉棕褐大中小单双男女长短左右上下新旧正反'
               '一二三四五六七八九十百千万亿')


def _confusable(x, y):
    return (x not in CRITICAL and y not in CRITICAL and not x.isascii() and not y.isascii()
            and y in CONFUSABLE.get(x, ()))


def confusable_find(a, b):
    """Position of canonical text a inside b with only glyph-confusable swaps, else None.

    At most one swap per six characters; insertions, deletions and any other
    difference fail. An exact occurrence is not reported here (callers test it first).
    """
    n = len(a)
    if n < 2:
        return None
    limit = max(1, n // 6)
    for start in range(len(b) - n + 1):
        swaps = 0
        for x, y in zip(a, b[start:start + n]):
            if x == y:
                continue
            if not _confusable(x, y):
                break
            swaps += 1
            if swaps > limit:
                break
        else:
            if swaps and not (start and b[start - 1] in '不未'):
                return start
    return None


def texts_match(fragment, text):
    # Known ML Kit glyph errors in non-cash reward text only. Every number and
    # qualification marker still has to agree; no general fuzzy money matching.
    if '积分' in str(fragment) and ('积分' in str(text) or '枳分' in str(text)):
        text=str(text).replace('預计','预计').replace('枳分','积分')
    if '距到期仅剩' in str(fragment) and '距到期仅利' in str(text):
        text=str(text).replace('距到期仅利','距到期仅剩')
    def glyphs(value):
        return (str(value).replace('超級级立减', '超级立减').replace('超級立减', '超级立减')
                .replace('新品札金', '新品礼金').replace('店鋪优惠', '店铺优惠')
                .replace('已亨优惠', '已享优惠').replace('立滅优惠', '立减优惠')
                .replace('无便用门槛', '无使用门槛'))
    fragment, text = glyphs(fragment), glyphs(text)
    a,b = canonical(fragment), canonical(text)
    numbers = re.findall(r'\d+(?:\.\d+)?', str(fragment))
    observed = re.findall(r'\d+(?:\.\d+)?', str(text))
    if any(n not in observed for n in numbers) or any(prefix+a in b for prefix in ('不','未')):
        return False
    if a and a in b:
        return True
    if a and confusable_find(a, b) is not None:
        return True
    # OCR spelling tolerance is restricted to coupon names. Preserve every digit
    # and condition marker; "不可用" must never agree with "可用".
    if '优惠' not in a or '券' not in a or '优惠' not in b or '券' not in b:
        return False
    if numbers != observed:
        return False
    if any((word in a) != (word in b) for word in ('不','未','已','可','会员','入会','满','减','无门槛')):
        return False
    return SequenceMatcher(None,a,b).ratio() >= .92


def fragment_matches(fragment, records):
    if not isinstance(fragment,str) or not canonical(fragment):
        return False
    if any(texts_match(fragment,r['text']) for r in records):
        return True
    # A missing currency glyph is recoverable only for a standalone amount in
    # one coupon card. The caller still checks the card label and exact value.
    if re.fullmatch(r'[¥￥]\s*\d+(?:\.\d{1,2})?', fragment):
        number = re.sub(r'[¥￥\s]', '', fragment)
        if any(re.fullmatch(r'\d+(?:\.\d{1,2})?', r['text'].strip()) and r['text'].strip() == number for r in records):
            return True
    parts = fragment.split()
    if len(parts)>1 and all(any(texts_match(p,r['text']) for r in records) for p in parts):
        return True
    # Join only adjacent pieces on one visual row, never OCR's arbitrary order.
    ordered = sorted(records,key=lambda v:(v['bounds'][1],v['bounds'][0]))
    for first in ordered:
        a=first['bounds']; row=[v for v in ordered if min(a[3],v['bounds'][3])>max(a[1],v['bounds'][1])]
        row.sort(key=lambda v:v['bounds'][0])
        for i in range(len(row)):
            text=row[i]['text']
            for j in range(i+1,min(i+4,len(row))):
                before,after=row[j-1]['bounds'],row[j]['bounds']
                if after[0]-before[2]>max(before[3]-before[1],after[3]-after[1]): break
                text+=row[j]['text']
                if texts_match(fragment,text): return True
    # ML Kit splits wrapped paragraphs and vertical two-line CTA labels. Join
    # contiguous lines in the SAME column only, bounded to six lines; never
    # concatenate unrelated OCR order or bridge the gap between coupon cards.
    for first in ordered:
        current=first; text=first['text']
        for _ in range(5):
            a=current['bounds']; following=[]
            for row in ordered:
                b=row['bounds']; height=max(a[3]-a[1],b[3]-b[1])
                overlap=min(a[2],b[2])-max(a[0],b[0])
                if 0 <= b[1]-a[3] <= height and overlap >= min(a[2]-a[0],b[2]-b[0])*.65:
                    following.append(row)
            if not following: break
            nearest=min(r['bounds'][1] for r in following)
            following=[r for r in following if r['bounds'][1] == nearest]
            if len(following)!=1: break
            current=following[0]; text+=current['text']
            if texts_match(fragment,text): return True
    return False


def resolve(row, records):
    records=[r for r in records if r.get('source_frame_ref',row.get('evidence_ref'))==row.get('evidence_ref')]
    fragments=row.get('source_fragments')
    if not isinstance(fragments,list) or not 1<=len(fragments)<=20:
        return None
    # Chevron decorations carry no offer meaning. Ignoring only punctuation
    # cannot excuse a missing number, condition, status, or CTA word.
    fragments=[s for s in fragments if isinstance(s,str) and canonical(s)]
    if not fragments: return None
    local=local_records(row.get('evidence_bounds'),records)
    if local and all(fragment_matches(s,local) for s in fragments):
        return {'bounds':row['evidence_bounds'],'records':local,'binding':'model_region'}
    edge = clipped_card_region(row, records)
    if edge and all(fragment_matches(s,edge['records']) for s in fragments):
        return edge
    matches=[]
    candidates=regions(records)
    # A complete reward line can be rebound without a guessed coordinate scale.
    # Do not join separate rows/cards to manufacture one reward.
    candidates += [{'bounds':r['bounds'],'records':[r]} for r in valid_records(records)
                   if re.search(r'积分|枳分|赠品',r['text'])]
    for region in candidates:
        if all(fragment_matches(s,region['records']) for s in fragments):
            matches.append(region)
    matches=list({tuple(r['bounds']):r for r in matches}.values())
    if len(matches)!=1:
        return None
    # Coordinates are recovered from independent OCR geometry, not guessed from
    # an apparent 0..1000 model coordinate convention.
    return {**matches[0],'binding':'ocr_region_rebound'}


def clipped_card_region(row, records):
    """Complete an intersecting OCR line clipped by a model card's rounded edge.

    No outside line is pulled in. A card already needs its own unique offer
    label and monetary anchor; the extension is at most one quarter of a glyph.
    """
    if row.get('kind') not in {'SHOP_COUPON','PLATFORM_COUPON','DIRECT_DISCOUNT'}:
        return None
    bounds=row.get('evidence_bounds'); local=local_records(bounds,records)
    labels=[r for r in local if re.search(r'优惠.?券|立减优惠',r['text'])]
    amounts=[r for r in local if re.fullmatch(r'[¥￥]?\s*\d+(?:\.\d{1,2})?',r['text'].strip())]
    if len(labels)!=1 or len(amounts)!=1:return None
    l,t,r,b=bounds; group=list(local)
    for record in valid_records(records):
        if record in group:continue
        x,y,z,v=record['bounds']; height=v-y; tolerance=min(16,height*.25)
        if (l-tolerance<=x and y>=t-tolerance and z<=r+tolerance and v<=b+tolerance
                and min(z,r)-max(x,l)>=(z-x)*.75 and min(v,b)-max(y,t)>=height*.75):
            group.append(record)
    if len(group)==len(local) or sum(bool(re.search(r'优惠.?券|立减优惠',v['text'])) for v in group)!=1:
        return None
    return {'bounds':[min(l,*(v['bounds'][0] for v in group)),min(t,*(v['bounds'][1] for v in group)),
                      max(r,*(v['bounds'][2] for v in group)),max(b,*(v['bounds'][3] for v in group))],
            'records':group,'binding':'model_region_complete_ocr_edge'}


def price_region(row, records):
    label=row.get('label')
    if not label or not re.search(r'优惠后|券后|到手价|预估价',label): return None
    labels=[r for r in valid_records(records) if canonical(r['text']) in canonical(label)
            and re.search(r'优惠后|券后|到手价|预估价',r['text'])]
    matches=[]
    for title in labels:
        l,t,r,b=title['bounds']
        for number in valid_records(records):
            box=number['bounds']
            if (re.fullmatch(r'[¥￥]?\s*\d+(?:,\d{3})*(?:\.\d{1,2})?',number['text'])
                    and 0<=t-box[3]<=max(b-t,box[3]-box[1])*3
                    and box[0] <= (l+r)/2 <= box[2]):
                matches.append({'bounds':[min(l,box[0]),box[1],max(r,box[2]),b],
                                'source_fragments':[number['text'],title['text']]})
    return matches[0] if len(matches)==1 else None
