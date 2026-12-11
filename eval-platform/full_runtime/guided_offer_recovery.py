"""Bounded rereading of a saved reward row; no device action or expected-price input."""
import re

from guided_offer_proof import pixel_evidence, read_offers, merge_repair
from guided_offer_regions import local_records, valid_records, resolve


def pending_source_text(issue):
    """Raw rejected OCR remains in issues, not in the user-facing evidence gap."""
    if issue.get('reason')=='amount_explicitly_unconfirmed':return '优惠金额待核'
    text=str(issue.get('text') or '')
    if re.search(r'淘金币|京豆|积分',text) and re.search(r'\d',text):
        unit='淘金币' if '淘金币' in text else '京豆' if '京豆' in text else '积分'
        return unit+('抵扣金额待核' if re.search(r'抵|扣',text) else '奖励数值待核')
    return issue.get('text')


def recover_reward_rows(facts, records, frame, read_crop):
    """Reread only a single anchored reward row from this exact saved image.

    A conflicting explicit decimal is never displaced. A missing decimal may
    be restored only when independently read crop text preserves every digit,
    spells out two fractional digits, and supports every model fragment.
    """
    ref=frame.get('observation_id')
    if not ref or not callable(read_crop):return
    source=[r for r in valid_records(records) if r.get('source_frame_ref',ref)==ref]
    attempted=set()
    for candidate in list(facts.get('candidates',[])):
        row=pixel_evidence(candidate,frame)
        if row.get('evidence_ref')!=ref or row.get('kind')!='COINS':continue
        bounds=row.get('evidence_bounds'); local=local_records(bounds,source)
        anchors=[r for r in local if re.search(r'淘金币|京豆|积分',r['text'])
                 and re.search(r'(?:可抵|抵扣|抵现)\s*\d+(?:\.\d+)?\s*元',r['text'])]
        if len(anchors)!=1:continue
        seed=anchors[0];x,y,z,v=seed['bounds'];line=v-y
        if not bounds or tuple(bounds) in attempted:continue
        l,t,r,b=bounds
        if not (0<=l<=x<z<=r<=frame['width'] and 0<=t<=y<v<=b<=frame['height']
                and x-l<=line and r-z<=line and y-t<=line and b-v<=line):continue
        old_numbers={m for record in local for m in re.findall(r'(\d+(?:\.\d+)?)\s*元',record['text'])}
        if len(old_numbers)!=1:continue
        if len(attempted)>=3:break
        attempted.add(tuple(bounds))
        diagnostic={'frame_ref':ref,'bounds':bounds,'scale':2,'original_records':local,
                    'original_issues':[i for i in facts.get('issues',[]) if i.get('ref')==ref
                                       and (i.get('text') in {r['text'] for r in local}
                                            or i.get('text')==row.get('source_text'))]}
        facts.setdefault('region_rereads',[]).append(diagnostic)
        try:
            response=valid_records(read_crop(frame,bounds))
        except Exception as error:
            diagnostic.update(reason='crop_unavailable',error=type(error).__name__);continue
        # Foreign frames, detached crop records and outside rows are not proof.
        crop=[r for r in response if r.get('source_frame_ref')==ref and r.get('crop_ref')
              and r in local_records(bounds,response)]
        diagnostic['crop_records']=crop
        if not crop or len(crop)!=len(response):
            diagnostic['reason']='crop_provenance_or_bounds_invalid';continue
        new_numbers={m for record in crop for m in re.findall(r'(\d+(?:\.\d+)?)\s*元',record['text'])}
        old=next(iter(old_numbers))
        if len(new_numbers)!=1:
            diagnostic['reason']='crop_amount_ambiguous';continue
        new=next(iter(new_numbers))
        if old==new:
            resolution='same_amount'
        elif '.' not in old and re.fullmatch(r'\d+\.\d{2}',new) and old==new.replace('.',''):
            resolution='integer_ocr_missing_decimal'
        else:
            diagnostic['reason']='explicit_amount_conflict';continue
        if not resolve(row,crop):
            diagnostic['reason']='crop_does_not_support_fragments';continue
        extra,_=read_offers({},crop,[row],ref,frame,allow_observed_rewards=False)
        verified=[o for o in extra['offers'] if not o.get('checks')]
        if len(verified)!=1:
            diagnostic.update(reason='crop_does_not_support_candidate',issues=extra['issues']);continue
        for offer in verified:
            offer.update(evidence_origin='saved_image_crop_ocr',evidence_binding='same_frame_reward_crop',
                         crop_refs=list(dict.fromkeys(r['crop_ref'] for r in crop)),
                         amount_resolution=resolution)
        extra['offers']=verified
        merge_repair(facts,extra)
        # Resolve the old OCR gap only for the exact reread row. Keep its raw
        # contents in region_rereads for audit and leave all other cards alone.
        originals={r['text'] for r in local}
        facts['issues']=[i for i in facts['issues'] if not (
            i.get('source')=='ocr' and i.get('ref')==ref and i.get('text') in originals)]
        diagnostic.update(reason='supported',amount_resolution=resolution)
