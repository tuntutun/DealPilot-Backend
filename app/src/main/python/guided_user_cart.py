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


def recover_footer_total(facts, model, words, frame, read_crop):
    """Bind an unlabeled footer price to checkout and independent image OCR.

    Some carts render only a currency amount beside checkout. A vision answer
    supplies the candidate amount, but cannot repair missing decimal punctuation
    by itself: full-frame or enlarged-crop OCR must read the same amount.
    """
    from guided_offer_regions import valid_records, local_records
    ref=frame['observation_id']
    def result(reason, **extra):
        facts['footer_diagnostic']={'frame_ref':ref,'reason':reason,**extra}
    expected=model.get('total_minor')
    count=facts.get('selected_count')
    if ('cart_total_minor' in facts.get('footer_conflicts',[]) or
            type(expected) is not int or expected<0 or type(count) is not int or count<=0 or
            type(model.get('selected_count')) is not int or model['selected_count']!=count):
        return result('footer_candidate_unconfirmed')
    w,h=frame['width'],frame['height']
    records=valid_records(words)
    checkout=[r for r in footer.checkout_records(records,h) if footer.checkout_count(r['text'])==count]
    boxes={tuple(r['bounds']) for r in checkout}
    if len(boxes)!=1:
        return result('checkout_geometry_unconfirmed')
    box=list(next(iter(boxes)))
    crop=[int(w*.2),max(int(h*.73),box[1]-int(h*.035)),box[0],min(h,box[3]+int(h*.02))]
    if crop[2]<=crop[0]:
        return result('checkout_geometry_unconfirmed')
    def amounts(rows):
        found=[]
        for row in local_records(crop,rows):
            if row.get('source_frame_ref',ref)!=ref:
                continue
            # Bare integers such as OCR "1078800" never establish decimal
            # placement. Discount summaries and membership teasers are excluded.
            text=row['text'].strip()
            match=re.fullmatch(r'(?:[¥￥]\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)|(\d+(?:,\d{3})*\.\d{1,2}))',text)
            # Discount-detail amounts may be split from "共减" by OCR. They
            # sit below the primary checkout line and cannot become its total.
            primary_line=(row['bounds'][1]+row['bounds'][3])/2 <= (box[1]+box[3])/2+(box[3]-box[1])*.2
            if match and primary_line and abs(row['bounds'][3]-box[3])<=h*.035:
                found.append((int(Decimal((match[1] or match[2]).replace(',',''))*100),row))
        return found
    found=amounts(records)
    crop_used=False
    if not found and read_crop:
        try:
            found=amounts(valid_records(read_crop(frame,crop)))
            crop_used=True
        except Exception as error:
            return result('footer_crop_unavailable',error=type(error).__name__)
    values={value for value,row in found}
    if values!={expected}:
        return result('footer_amount_conflict' if values else 'footer_amount_ocr_unsupported',crop_used=crop_used)
    facts['cart_total_minor']=expected
    facts['total_evidence']=[{'text':row['text'],'bounds':row['bounds'],'source_frame_ref':ref,
                              'crop_ref':row.get('crop_ref'),'source':'checkout_image_ocr'} for value,row in found]
    result('supported',crop_used=crop_used,checkout_bounds=box)


def read(runtime, task_id, guide, frame, current):
    from guided_offer_regions import valid_records
    words = valid_records(runtime._frame_words(frame))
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
    rows = pages.cart_rows(frame)
    fingerprint=reading_fingerprint(frame,words)
    previous=guide.get('cart') or {}
    unchanged=bool(guide.get('cart_observation_requested') and fingerprint and
                   fingerprint==previous.get('reading_fingerprint') and
                   all(facts.get(key)==previous.get(key) for key in ('selected_count','cart_total_minor')))
    # Native rows and pixel-bound image rows are two sources, never two items.
    if ((not rows and not unchanged or facts.get('cart_total_minor') is None)
            and facts.get('selected_count') != 0):
        try:
            answer = runtime.engine.call('page_info', task_id, {
                'subtask': 'CART_FACTS', 'platform': guide['platform'],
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
        if (page.get('page_type') == 'CART' and page.get('platform') == guide['platform'] and
                ('evidence_refs' not in answer or frame['observation_id'] in answer['evidence_refs'])):
            model = data.get('cart') or {}
            if not model.get('visible_items') and model.get('product_title'):
                model['visible_items'] = [model.copy()]
            if not rows:
                rows = visible_image_rows(model, words, frame, runtime.text_reader.read_crop)
            if facts.get('cart_total_minor') is None and frame['observation_id'] in answer.get('evidence_refs',[]):
                recover_footer_total(facts,model,words,frame,runtime.text_reader.read_crop)
    if not current():
        return None
    items = [{k: row.get(k) for k in ('title', 'shop', 'spec', 'quantity', 'row_bounds')}
             for row in rows if row.get('selected') is True]
    if unchanged and not rows:
        items=previous.get('selected_items',[])
    count = facts.get('selected_count')
    # The platform's checkout count may count units or rows. Only claim complete
    # item detail when both interpretations agree; the observed basket amount is
    # independently grounded in the footer, not in a sum of item list prices.
    complete = bool(type(count) is int and count > 0 and len(items) == count
                    and all(item.get('quantity') == 1 for item in items))
    facts.update(quote_scope=POLICY['quote_scope'], user_handoff=guide.get('user_cart_ack'),
                 basket_total_minor=facts.get('cart_total_minor'), target_total_minor=None,
                 selected_items=items, item_details_complete=complete, isolation_required=False,
                 selection_review_required=False, image_row_ref=frame['observation_id'], reading_fingerprint=fingerprint)
    if len(items) == 1 and count == 1:
        facts.update({key: items[0].get(key) for key in ('title','spec','quantity','shop')})
    # Threshold reductions are recorded beside the footer total, never subtracted from it.
    facts['threshold_promotions'] = promotions.read(frame, words, frame['observation_id'])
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
