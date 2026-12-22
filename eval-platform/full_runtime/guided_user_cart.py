"""Read the user's selected basket without changing any cart selections."""
import json
import hashlib
import re
from decimal import Decimal
from pathlib import Path

import guided_pages as pages
import guided_cart_promotions as promotions
import guided_cart_footer as footer
from guided_cart_isolation import visible_image_rows

POLICY = json.loads(Path(__file__).with_name('cart_user_selection_policy.json').read_text())


def capture_binding(frame):
    return {**{key: frame['native_state'].get(key) for key in POLICY['capture_binding']},
            'frame_ref': frame['observation_id']}


def same_capture(binding, state):
    return bool(binding and state and binding.get('frame_ref') and
                all(binding.get(key) is not None and binding.get(key) == state.get(key)
                    for key in POLICY['capture_binding']))


def native_capture_receipt(task_id, platform, expected, frame_ref):
    """Bind a successful guided_picture response to its entire expected snapshot."""
    return {'source': 'native_guided_picture', 'task_id': str(task_id), 'platform': platform,
            'frame_ref': frame_ref,
            'expected_digest': hashlib.sha256(json.dumps(expected, sort_keys=True,
                ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()}


def native_capture_rejection(task_id, guide, before, frame):
    """A read-only user cart exception, never permission for the legacy selection path."""
    cart_handoff = guide.get('user_cart_ack') or (guide.get('command_id') and
        guide.get('step') in {'open_cart', 'read_cart', 'reread_cart', 'refresh', 'picture_cart'})
    if (guide.get('cart_selection_owner') != 'user' or not cart_handoff or guide.get('automatic_cart')):
        return 'user_cart_handoff_required'
    raw = frame.get('native_state') or {}
    expected = before.get('native_state') or {}
    ref = frame.get('observation_id')
    if (not ref or ref == before.get('observation_id') or frame.get('task_id') != str(task_id)
            or frame.get('guided_capture_receipt') != native_capture_receipt(task_id,
                guide.get('platform'), expected, ref)):
        return 'native_capture_receipt_mismatch'
    consistency = frame.get('capture_consistency') or {}
    if (frame.get('ok') is not True or frame.get('input_allowed') is not True
            or raw.get('screenReady') is not True or expected.get('screenReady') is not True
            or consistency.get('status') != 'stable' or consistency.get('layout_stable') is not True):
        return 'native_capture_not_stable'
    if (not all(expected.get(key) is not None and raw.get(key) == expected[key]
                for key in POLICY['capture_binding'])
            or any(o.get('package') != (o.get('native_state') or {}).get('packageName')
                   or any(o.get(k) != (o.get('native_state') or {}).get(k) for k in ('width', 'height'))
                   for o in (before, frame))
            or pages.PACKAGES.get(frame.get('package')) != guide.get('platform')):
        return 'native_capture_surface_changed'
    changes = (frame.get('capture_diagnostics') or {}).get('content_changes') or {}
    # critical_changed is diagnostic: native may normalize a permitted changing
    # caption while its raw critical-text signature differs. Its compatibility
    # verdict, plus independent price/selection guards, is authoritative here.
    if (changes.get('content_compatible') is not True
            or any(changes.get(key) is not False for key in
                   ('selection_changed', 'price_changed'))):
        return 'native_capture_content_changed'
    for current in (before, frame):
        kind = pages.page(current)
        confirmed = same_capture(guide.get('cart_capture_binding'), current.get('native_state'))
        if ((current.get('native_state') or {}).get('protectedShop') or
                kind != 'CART' and not (kind == 'UNKNOWN' and confirmed)):
            return 'native_cart_surface_unconfirmed'
    return None


def reading_fingerprint(frame, words):
    from PIL import Image
    with Image.open(frame['screenshot_path']) as picture:
        if picture.size != (frame['width'], frame['height']):
            return None
        # Checkbox pixels plus the OCR layout identify unchanged evidence. A
        # ticking countdown alone must not repeatedly invoke a vision model.
        gutter=picture.convert('RGB').crop((0,int(picture.height*.15),int(picture.width*.15),int(picture.height*.87)))
        digest=hashlib.sha256(gutter.tobytes())
    rows=[(re.sub(r'\d{1,2}\s*[:：]\s*\d{2}\s*[:：]\s*\d{2}','<timer>',r['text']),r['bounds'])
          for r in words if r['bounds'][1]>=frame['height']*.15]
    digest.update(json.dumps(rows,ensure_ascii=False,sort_keys=True).encode())
    return digest.hexdigest()


def footer_facts(records, height):
    from guided_offer_regions import valid_records
    records=valid_records(records)
    checkout=[r for r in records if r['bounds'][1]>=height*.73 and (
              footer.checkout_control(r['text']) or
              r['text'].strip().startswith('已') and pages.footer_selection([r['text']]) is not None)]
    band=[r for r in records if r['bounds'][1]>=height*.73 and any(
        abs((r['bounds'][1]+r['bounds'][3]-c['bounds'][1]-c['bounds'][3])/2)<=height*POLICY['footer_max_distance_ratio']
        for c in checkout)]
    facts=pages.cart_facts({'targets': [], 'height':height},'',1)
    pages.read_cart_total(facts,band,height,1)
    facts.update(footer.checkout_note(records,height))
    return facts


def calculation_pending(frame, words):
    """Only the current checkout footer can declare that its quote is loading."""
    from guided_offer_regions import valid_records
    records=valid_records(words)
    checkout=footer.checkout_records(records,frame['height'])
    return [{**row,'source_frame_ref':frame['observation_id']} for row in records
            if row.get('source_frame_ref',frame['observation_id'])==frame['observation_id']
            and row['bounds'][1]>=frame['height']*.73
            and re.fullmatch(r'(?:优惠|价格|金额)(?:正在)?计算中[.。…]*',re.sub(r'\s','',row['text']))
            and any(abs((row['bounds'][1]+row['bounds'][3]-c['bounds'][1]-c['bounds'][3])/2)
                    <=frame['height']*POLICY['footer_max_distance_ratio'] for c in checkout)]


def recover_footer_count(facts, words, frame, read_crop):
    """Reread a missing checkout count from this image, never from visible rows.

    A selected item can be outside the viewport. Neither an empty full-select
    checkbox nor a model's count of visible rows describes the whole basket.
    """
    if facts.get('selected_count') is not None or 'selected_count' in facts.get('footer_conflicts',[]):
        return
    from guided_offer_regions import valid_records, local_records
    ref=frame['observation_id'];w,h=frame['width'],frame['height']
    def result(reason, **extra):
        facts['footer_count_diagnostic']={'frame_ref':ref,'reason':reason,**extra}
    checkout=footer.checkout_records(words,h)
    boxes={tuple(row['bounds']) for row in checkout}
    if len(boxes)!=1 or not read_crop:
        return result('checkout_geometry_unconfirmed' if len(boxes)!=1 else 'footer_crop_unavailable')
    box=list(next(iter(boxes)))
    footer_crop=[0,max(int(h*.73),box[1]-int(h*.04)),w,min(h,box[3]+int(h*.025))]
    caption_crop=[max(0,box[0]-int(w*.04)),max(int(h*.73),box[1]-int(h*.015)),
                  min(w,box[2]+int(w*.04)),min(h,box[3]+int(h*.015))]
    def read_region(crop):
        records=local_records(crop,valid_records(read_crop(frame,crop)))
        return [row for row in records if row.get('source_frame_ref')==ref]
    # ML Kit can split the caption and '(1)'. Only join immediately adjacent
    # fragments on the independently located checkout caption's own row.
    def count_evidence(records):
        records=[row for row in records if min(row['bounds'][3],box[3])>max(row['bounds'][1],box[1])
                 and min(row['bounds'][2],box[2])>max(row['bounds'][0],box[0])
                 and box[0]-w*.02 <= (row['bounds'][0]+row['bounds'][2])/2 <= box[2]+w*.02]
        candidates=[]
        for first in records:
            group=[first];text=first['text'];previous=first['bounds']
            candidates.append((text,group.copy()))
            following=sorted([row for row in records if row['bounds'][0]>=previous[2]],key=lambda row:row['bounds'][0])
            for row in following[:4]:
                b=row['bounds']
                if (min(b[3],previous[3])<=max(b[1],previous[1]) or
                        b[0]-previous[2]>max(b[3]-b[1],previous[3]-previous[1])*2):
                    break
                group.append(row);text+=row['text'];previous=b
                candidates.append((text,group.copy()))
        return [(footer.checkout_count(text),rows) for text,rows in candidates if footer.checkout_count(text) is not None]
    try:
        records=read_region(footer_crop)
        facts['footer_ocr_records']=records
        found=count_evidence(records)
        if not found:
            records=read_region(caption_crop)
            facts['footer_ocr_records']+=records
            found=count_evidence(records)
    except Exception as error:
        return result('footer_crop_unavailable',error=type(error).__name__)
    counts={count for count,rows in found}
    if len(counts)!=1:
        if len(counts)>1:
            facts.setdefault('footer_conflicts',[]).append('selected_count')
        return result('footer_count_conflict' if counts else 'footer_count_ocr_unsupported',crop_bounds=footer_crop)
    facts['selected_count']=counts.pop()
    facts['selection_count_evidence']=list({(row['text'],tuple(row['bounds'])):dict(row)
        for count,rows in found for row in rows}.values())
    result('supported',crop_bounds=footer_crop,selected_count=facts['selected_count'])


def recover_footer_total(facts, model, words, frame, read_crop):
    """Bind an unlabeled footer price to checkout and independent image OCR.

    Some carts render only a currency amount beside checkout. A vision answer
    supplies the candidate amount, but cannot repair missing decimal punctuation
    by itself: OCR or independently localized decimal pixels must support it.
    """
    from guided_offer_regions import valid_records, local_records
    from guided_footer_decimal import decimal_evidence
    ref=frame['observation_id']
    attempts=[]
    def result(reason, **extra):
        facts['footer_diagnostic']={'frame_ref':ref,'reason':reason,'attempts':attempts,**extra}
    expected=model.get('total_minor')
    count=facts.get('selected_count')
    if (set(facts.get('footer_conflicts',[])) & {'cart_total_minor','selected_count'} or
            type(expected) is not int or expected<0 or type(count) is not int or count<=0 or
            type(model.get('selected_count')) is not int or model['selected_count']!=count):
        return result('footer_candidate_unconfirmed')
    w,h=frame['width'],frame['height']
    records=valid_records(words)
    checkout=[r for r in footer.checkout_records(records,h)
              if r.get('source_frame_ref',ref)==ref]
    # The current native footer or a local caption crop may already prove the
    # count. OCR "结算()" still locates its button: do not require that same
    # caption to prove the count twice before independently reading the price.
    if any(footer.checkout_count(r['text']) not in {None,count} for r in checkout):
        return result('footer_count_conflict')
    boxes={tuple(r['bounds']) for r in checkout}
    if len(boxes)!=1:
        return result('checkout_geometry_unconfirmed')
    box=list(next(iter(boxes)))
    crop=[int(w*.2),max(int(h*.73),box[1]-int(h*.035)),box[0],min(h,box[3]+int(h*.02))]
    if crop[2]<=crop[0]:
        return result('checkout_geometry_unconfirmed')
    def primary(row):
        return ((row['bounds'][1]+row['bounds'][3])/2 <= (box[1]+box[3])/2+(box[3]-box[1])*.2
                and abs(row['bounds'][3]-box[3])<=h*.035)
    def amounts(rows,stage,bounds):
        found=[]
        local=local_records(bounds,rows)
        proofs=[]
        for row in local:
            if row.get('source_frame_ref',ref)!=ref:
                continue
            # Bare integers such as OCR "1078800" never establish decimal
            # placement. Discount summaries and membership teasers are excluded.
            text=row['text'].strip()
            proof=decimal_evidence(frame,row,crop) if primary(row) else None
            if proof:
                proofs.append(proof)
                found.append((proof['amount_minor'],proof))
                continue
            # ML Kit can read a small yen glyph as y/v/x while preserving the
            # entire decimal amount. Only ignore that single prefix here, in
            # the independently located checkout line. Do not combine a currency
            # alias with digit repair or invent missing decimal punctuation.
            alias=re.fullmatch(r'[yYvVxX]\s*(\d+(?:,\d{3})*\.\d{2})',text)
            numeric=alias[1] if alias else text
            # Small fractional zeros are sometimes read as o/O (e.g. ¥6449.o0).
            # An explicit yen sign, all-numeric integer, explicit point and one
            # numeric fractional digit delimit this single glyph confusion.
            # This stays local to checkout; the independent image-model total
            # must still agree below. Never reinterpret product/discount text.
            fraction=re.fullmatch(r'[¥￥]\s*(\d+(?:,\d{3})*)\.([0-9][oO]|[oO][0-9])',text)
            repaired=bool(fraction and primary(row))
            if repaired:
                numeric=fraction[1]+'.'+re.sub('[oO]','0',fraction[2])
            match=re.fullmatch(r'(?:[¥￥]\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)|(\d+(?:,\d{3})*\.\d{1,2}))',numeric)
            # Discount-detail amounts may be split from "共减" by OCR. They
            # sit below the primary checkout line and cannot become its total.
            if match and primary(row):
                evidence={**row,'normalized_text':numeric,'source':'checkout_ocr_currency_prefix'} if alias else row
                if repaired:
                    evidence={**row,'normalized_text':numeric,'source':'checkout_ocr_fraction_zero',
                              'normalization':'fractional_o_to_zero'}
                found.append((int(Decimal((match[1] or match[2]).replace(',',''))*100),evidence))
        attempts.append({'kind':stage,'bounds':bounds,'records':[
            {key:row[key] for key in ('text','bounds','source_frame_ref','crop_ref') if key in row}
            for row in local[:20]],'amounts_minor':sorted({v for v,row in found}),
            'decimal_evidence':proofs})
        return found
    found=amounts(records,'full_frame_ocr',crop)
    crop_used=False
    if {value for value,row in found}!={expected} and read_crop:
        # A recognized but conflicting integer can be a lost decimal too.
        # Re-read the primary amount alone, not the same already-failed footer strip.
        candidates=[row for row in local_records(crop,records) if primary(row)
            and re.fullmatch(r'[¥￥]?\s*\d+(?:[.,]\d+)*',row['text'].strip())]
        tight=crop
        if len(candidates)==1:
            l,t,r,b=candidates[0]['bounds']
            tight=[max(crop[0],l-8),max(crop[1],t-8),min(crop[2],r+8),min(crop[3],b+8)]
        try:
            reread=amounts(valid_records(read_crop(frame,tight)),'tight_amount_ocr' if tight!=crop else 'footer_crop_ocr',tight)
            crop_used=True
        except Exception as error:
            attempts.append({'kind':'crop_ocr','bounds':tight,'error':type(error).__name__})
            return result('footer_crop_unavailable',error=type(error).__name__)
        # Only an explicit decimal on the identical digit string may resolve a
        # previous integer parse. Different numbers or explicit decimal conflicts
        # remain conflicts even if a model agrees with the latest read.
        def digits(text):return re.sub(r'[^0-9]','',str(text))
        recovered={value for value,row in reread}=={expected}
        same_digits=all(not row.get('pixel_proof') and '.' not in row['text'] and ',' not in row['text'] and
            any(digits(row['text'])==digits(new.get('normalized_text') or new['text'])
                and ('.' in new['text'] or new.get('pixel_proof')) for _,new in reread)
            for _,row in found)
        found=reread if recovered and (not found or same_digits) else found+reread
    values={value for value,row in found}
    if values!={expected}:
        return result('footer_amount_conflict' if values else 'footer_amount_ocr_unsupported',crop_used=crop_used)
    facts['cart_total_minor']=expected
    facts['total_evidence']=[{'text':row['text'],'bounds':row['bounds'],'source_frame_ref':ref,
        'crop_ref':row.get('crop_ref'),'source':row.get('source','checkout_image_ocr'),
        **{key:row[key] for key in ('normalized_text','normalization','pixel_proof') if key in row}}
        for value,row in found]
    result('supported',crop_used=crop_used,checkout_bounds=box)


def read(runtime, task_id, guide, frame, current, model=True):
    """Footer, count and rows from OCR and the native tree; the model only for item rows.

    With model=False the item-row model read is left for the background (the
    reading marks ``item_details_pending``) unless the footer total itself is
    missing, which still needs it before a quote can be shown. In the 0.5.71 run
    this read held the phone on the cart for 10-12 s per attempt.
    """
    from guided_offer_regions import valid_records
    words = footer.split_amount_caption(valid_records(runtime._frame_words(frame)), frame['height'])
    pending = calculation_pending(frame,words)
    facts=footer_facts(frame.get('targets',[]),frame['height'])
    independent=footer_facts(words,frame['height'])
    conflicts=set(facts.get('footer_conflicts',[])) | set(independent.get('footer_conflicts',[]))
    for key in ('selected_count', 'cart_total_minor'):
        if key in conflicts:
            facts[key]=None
        elif independent.get(key) is not None and facts.get(key) is not None and independent[key] != facts[key]:
            facts[key] = None
            conflicts.add(key)
        elif facts.get(key) is None:
            facts[key]=independent.get(key)
    if conflicts:
        facts['footer_conflicts']=sorted(conflicts)
    # Preserve the actual checkout condition without treating it as a receipt.
    facts.update({key:independent[key] for key in ('checkout_label','checkout_condition') if key in independent})
    if independent.get('total_evidence') and facts.get('cart_total_minor')==independent.get('cart_total_minor'):
        facts['total_evidence']=[{**row,'source_frame_ref':frame['observation_id']} for row in independent['total_evidence']]
    recover_footer_count(facts,words,frame,runtime.text_reader.read_crop)
    if pending:
        # Even a stale native total cannot override the saved image's explicit
        # loading state. Pre-discount and membership prices are not quotes.
        facts.update(cart_total_minor=None,target_total_minor=None,
                     calculation_pending=True,calculation_evidence=pending)
        facts.pop('total_evidence',None)
    rows = pages.cart_rows(frame)
    fingerprint=reading_fingerprint(frame,words)
    previous=guide.get('cart') or {}
    unchanged=bool(guide.get('cart_observation_requested') and fingerprint and
                   fingerprint==previous.get('reading_fingerprint') and
                   all(facts.get(key)==previous.get(key) for key in ('selected_count','cart_total_minor')))
    # Native rows and pixel-bound image rows are two sources, never two items.
    needs_rows = (not pending and (not rows and not unchanged or facts.get('cart_total_minor') is None)
                  and facts.get('selected_count') != 0)
    later = needs_rows and not model and facts.get('cart_total_minor') is not None
    if needs_rows and not later:
        rows = _model_rows(runtime, task_id, guide['platform'], frame, words, facts, rows, current)
        if rows is None:
            return None
    if not current():
        return None
    _complete(facts, rows, words, frame, unchanged, previous, guide.get('user_cart_ack'), fingerprint)
    if later:
        facts['item_details_pending'] = True
    return facts


def footer_price_selection(rows, words, facts):
    """Bind the one ticked row by price: the footer says "结算(1)" and one row shows that total.

    Colour-free evidence beside the checkbox pixels. It may settle an unproved
    tick (state None) or corroborate a proved one; it never overrides a pixel
    "unticked" and is skipped when prices repeat or more than one row is ticked.
    Taobao rows often show the pre-discount price, so no match is not evidence.
    """
    from guided_offer_regions import local_records
    total, count = facts.get('cart_total_minor'), facts.get('selected_count')
    if type(total) is not int or count != 1:
        rows[:] = [r for r in rows if r.get('selected') is not None]
        return
    def prices(row):
        found = set()
        for record in local_records(row.get('row_bounds') or [0, 0, 0, 0], words):
            for value in re.findall(r'[¥￥]\s*([0-9]+\.[0-9]{2})', record['text']):
                found.add(int(round(float(value) * 100)))
        return found
    matching = [row for row in rows if total in prices(row)]
    if len(matching) == 1:
        row = matching[0]
        if row.get('selected') is None:
            row.update(selected=True, selection_basis='footer_total_match')
        elif row.get('selected') is True:
            row['selection_basis'] = 'checkbox_and_footer_total'
    rows[:] = [r for r in rows if r.get('selected') is not None]


def _model_rows(runtime, task_id, platform, frame, words, facts, rows, current):
    """One strict image read of the cart rows; the footer total only from its own evidence."""
    try:
        answer = runtime.engine.call('page_info', task_id, {
            'subtask': 'CART_FACTS', 'platform': platform,
            'input_refs': [frame['observation_id']], 'cart_selection': POLICY,
            'expected_product': {}, 'selected_configuration': None, 'selected_quantity': None,
            'image_dimensions': {'width': frame['width'], 'height': frame['height']},
            'image_roles': [{'ref': frame['observation_id'], 'role': 'current_cart', 'coordinates_apply': True}]},
            images=[frame['screenshot_path']], cancelled=lambda: not current())
    except Exception as error:
        answer = {}
        facts['item_detail_error'] = type(error).__name__
    if not current():
        return None
    data = answer.get('data') or {}
    page = data.get('page') or {}
    if (page.get('page_type') == 'CART' and page.get('platform') == platform and
            ('evidence_refs' not in answer or frame['observation_id'] in answer['evidence_refs'])):
        model = data.get('cart') or {}
        if not model.get('visible_items') and model.get('product_title'):
            model['visible_items'] = [model.copy()]
        if not rows:
            rows = visible_image_rows(model, words, frame, runtime.text_reader.read_crop, partial_details=True,
                                      allow_unknown=True)
            footer_price_selection(rows, words, facts)
        selected=[row for row in rows if row.get('selected') is True]
        # A pixel candidate must not silently replace the model's independently
        # read selected item. Keep the separately verified basket amount, but
        # withhold item attribution when the two observations disagree.
        conflict=(type(facts.get('selected_count')) is int and len(selected)>facts['selected_count'])
        if (model.get('selected_target_only') is True and model.get('selected_count')==1
                and facts.get('selected_count')==1 and model.get('product_title') and selected):
            conflict=conflict or any(not pages.cart_name_matches(model['product_title'],row.get('title'))
                                     for row in selected)
            def spec_key(value):
                value=re.sub(r'(?<=\d)\s*g(?:b)?\b','',str(value or '').casefold())
                return re.sub(r'[\W_]+','',value)
            expected_specs=[spec_key(item.get('value')) for item in model.get('configuration',[])
                            if item.get('value')]
            conflict=conflict or any(row.get('spec') and expected_specs and
                not all(value in spec_key(row['spec']) for value in expected_specs) for row in selected)
        if conflict:
            facts['item_selection_conflict']={'reason':'model_and_local_selection_disagree',
                'frame_ref':frame['observation_id']}
            facts.update(title=None,spec=None,quantity=None,shop=None)
            rows=[{**row,'selected':None} if row.get('selected') is True else row for row in rows]
        if facts.get('cart_total_minor') is None and frame['observation_id'] in answer.get('evidence_refs',[]):
            recover_footer_total(facts,model,words,frame,runtime.text_reader.read_crop)
    return rows


def _complete(facts, rows, words, frame, unchanged, previous, user_handoff, fingerprint):
    items = [{k: row.get(k) for k in ('title', 'shop', 'spec', 'quantity', 'row_bounds', 'details_missing', 'row_evidence')}
             for row in rows if row.get('selected') is True]
    if unchanged and not rows:
        items=previous.get('selected_items',[])
    count = facts.get('selected_count')
    # The platform's checkout count may count units or rows. Only claim complete
    # item detail when both interpretations agree; the observed basket amount is
    # independently grounded in the footer, not in a sum of item list prices.
    complete = bool(type(count) is int and count > 0 and len(items) == count
                    and all(item.get('quantity') == 1 and not item.get('details_missing') for item in items))
    facts.update(quote_scope=POLICY['quote_scope'], user_handoff=user_handoff,
                 basket_total_minor=facts.get('cart_total_minor'), target_total_minor=None,
                 selected_items=items, item_details_complete=complete, isolation_required=False,
                 selection_review_required=bool(facts.get('item_selection_conflict')),
                 image_row_ref=frame['observation_id'], reading_fingerprint=fingerprint)
    if len(items) == 1 and count == 1:
        facts.update({key: items[0].get(key) for key in ('title','spec','quantity','shop')})
    # Threshold reductions are recorded beside the footer total, never subtracted from it.
    found = promotions.read(frame, words, frame['observation_id'],facts.get('footer_ocr_records',[]))
    facts['threshold_promotions'] = promotions.attribute(found, [item.get('row_bounds') for item in items])


def read_items_later(runtime, task_id, platform, frame, facts, current):
    """Background item rows for a quote already shown from the footer (no phone needed)."""
    from guided_offer_regions import valid_records
    words = valid_records(runtime._frame_words(frame))
    facts = dict(facts)
    rows = _model_rows(runtime, task_id, platform, frame, words, facts, [], current)
    if rows is None:
        return None
    facts.pop('item_details_pending', None)
    _complete(facts, rows, words, frame, False, {}, facts.get('user_handoff'), facts.get('reading_fingerprint'))
    return facts


def gaps(facts):
    missing = []
    if not facts.get('user_handoff'):
        missing.append('用户确认待结算范围')
    if not facts.get('image_row_ref'):
        missing.append('本次购物车画面')
    count = facts.get('selected_count')
    if type(count) is not int or count <= 0:
        missing.append('已勾选商品的件数')
    if type(facts.get('basket_total_minor')) is not int or facts['basket_total_minor'] < 0:
        missing.append('待结算合计')
    return missing
