"""Recover a JD footer's decimal separator from its own saved pixels, not a model price."""
import re

from PIL import Image


def decimal_evidence(frame, row, footer_bounds):
    """An OCR digit string + five-or-other large digits, a real dot, and two small digits.

    Only this mixed-size price typography is supported. A plain integer, comma,
    uniform font, missing point, or ambiguous component layout stays unverified.
    No expected/model amount is accepted by this function.
    """
    ref = frame.get('observation_id')
    text = str(row.get('text') or '').strip()
    match = re.fullmatch(r'[¥￥]?\s*(\d{3,10})', text)
    bounds = row.get('bounds') or []
    if (frame.get('package') != 'com.jingdong.app.mall' or not ref or not match
            or row.get('source_frame_ref', ref) != ref or len(bounds) != 4):
        return None
    w, h = frame['width'], frame['height']
    l, t, r, b = bounds
    fl, ft, fr, fb = footer_bounds
    if not (fl <= l < r <= fr and ft <= t < b <= fb and t >= h*.85
            and r-l <= w*.5 and b-t <= h*.045):
        return None
    crop = [max(fl, l-6), max(ft, t-6), min(fr, r+6), min(fb, b+6)]
    try:
        with Image.open(frame['screenshot_path']) as source:
            if source.size != (w, h):
                return None
            image = source.convert('RGB').crop(crop)
    except (OSError, KeyError):
        return None
    pixels = image.load()
    points = {(x, y) for y in range(image.height) for x in range(image.width)
              if (lambda c: c[0] >= 170 and c[1] < c[0]*.67 and c[2] < c[0]*.67)(pixels[x, y])}
    components = []
    while points:
        seed = points.pop(); pending = [seed]; group = [seed]
        while pending:
            x, y = pending.pop()
            for point in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                if point in points:
                    points.remove(point); pending.append(point); group.append(point)
        if len(group) < 4:
            continue
        xs, ys = zip(*group)
        box = [min(xs)+crop[0], min(ys)+crop[1], max(xs)+crop[0]+1, max(ys)+crop[1]+1]
        if box[0] == crop[0] or box[1] == crop[1] or box[2] == crop[2] or box[3] == crop[3]:
            return None
        components.append({'bounds': box, 'pixels': len(group)})
    if not 5 <= len(components) <= 12:
        return None
    components.sort(key=lambda c: c['bounds'][0])
    height = max(c['bounds'][3]-c['bounds'][1] for c in components)
    if height < 18:
        return None
    large = [c for c in components if c['bounds'][3]-c['bounds'][1] >= height*.75]
    if not 2 <= len(large) <= 8:
        return None
    baseline = max(c['bounds'][3] for c in large)
    if any(abs(c['bounds'][3]-baseline) > height*.1 for c in large):
        return None
    dots = [c for c in components if 2 <= c['bounds'][2]-c['bounds'][0] <= height*.18
            and 2 <= c['bounds'][3]-c['bounds'][1] <= height*.18
            and c['bounds'][1] >= baseline-height*.2
            and abs(c['bounds'][3]-baseline) <= height*.1
            and c['pixels'] >= (c['bounds'][2]-c['bounds'][0])*(c['bounds'][3]-c['bounds'][1])*.55]
    if len(dots) != 1:
        return None
    dot = dots[0]; db = dot['bounds']
    left = [c for c in components if c['bounds'][2] <= db[0]]
    right = [c for c in components if c['bounds'][0] >= db[2]]
    if len(left)+len(right)+1 != len(components) or len(right) != 2:
        return None
    if any(c not in left for c in large) or any(
            not (height*.35 <= c['bounds'][3]-c['bounds'][1] <= height*.70
                 and c['bounds'][2]-c['bounds'][0] <= height*.65
                 and abs(c['bounds'][3]-baseline) <= height*.1) for c in right):
        return None
    prefix = [c for c in left if c not in large]
    if len(prefix) > 1 or (prefix and not (
            prefix[0]['bounds'][2] < large[0]['bounds'][0]
            and height*.3 <= prefix[0]['bounds'][3]-prefix[0]['bounds'][1] <= height*.7)):
        return None
    sequence = large + [dot] + right
    if any(not (0 < after['bounds'][0]-before['bounds'][2] <= height*.4)
           for before, after in zip(sequence, sequence[1:])):
        return None
    digits = match[1]
    if len(digits) != len(large)+2:
        return None
    normalized = digits[:-2]+'.'+digits[-2:]
    return {'text': text, 'normalized_text': normalized, 'amount_minor': int(digits),
            'bounds': bounds, 'source_frame_ref': ref, 'crop_ref': row.get('crop_ref'),
            'source': 'checkout_ocr_and_decimal_pixels', 'pixel_proof': {
                'frame_ref': ref, 'crop_bounds': crop, 'decimal_bounds': db,
                'integer_digit_bounds': [c['bounds'] for c in large],
                'fraction_digit_bounds': [c['bounds'] for c in right]}}
