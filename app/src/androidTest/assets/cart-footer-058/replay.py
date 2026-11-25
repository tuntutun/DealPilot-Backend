"""Instrumented OCR results evaluated by the installed production cart parser.

The caller supplies only real NativeBridge.imageText output. Missing caption
records request the next asset read; no OCR text or numeric answer is invented.
"""
import hashlib
import json

from guided_user_cart import footer_facts, recover_footer_count


def evaluate(case_json, actual_json):
    case=json.loads(case_json)
    actual=json.loads(actual_json)
    ref=case['frame_ref']
    requested=[]

    def mapped(kind):
        meta=case['crops'][kind]
        l,t,_,_=meta['bounds']
        crop_ref=hashlib.sha256((ref+':'+str(meta['bounds'])+':2x').encode()).hexdigest()[:32]
        return [{**row,'bounds':[l+round(row['bounds'][0]/2),t+round(row['bounds'][1]/2),
                                l+round(row['bounds'][2]/2),t+round(row['bounds'][3]/2)],
                 'source_frame_ref':ref,'crop_ref':crop_ref} for row in actual[kind]['records']]

    def read_crop(frame,bounds):
        kind=next((name for name,meta in case['crops'].items() if meta['bounds']==bounds),None)
        if kind is None:
            raise ValueError('Production crop geometry no longer matches this real fixture')
        requested.append(kind)
        if kind not in actual:
            raise LookupError('The native caller must read this crop before continuing')
        return mapped(kind)

    frame={'width':case['width'],'height':case['height'],'observation_id':ref}
    facts=footer_facts(case['full_frame_records'],case['height'])
    recover_footer_count(facts,case['full_frame_records'],frame,read_crop)
    # Require actual enlarged OCR to read the amount, in addition to preserving
    # the already-readable amount from the original full-frame records.
    enlarged=footer_facts(mapped('footer'),case['height'])
    return json.dumps({'facts':facts,'enlarged_footer_facts':enlarged,
                       'requested_crops':requested,'needs_caption':'caption' in requested and 'caption' not in actual},
                      ensure_ascii=False)
