"""Current target evidence; unrelated page content is deliberately excluded."""
import re


def label(value):
    return re.sub(r'\s+', '', str(value or '')).casefold()


_VISUAL_ANCHOR_INTENTS = {'OPEN_HOME', 'OPEN_SEARCH', 'SUBMIT_SEARCH', 'OPEN_DISCOUNT_PANEL'}


def remember_visual_action(context, action, observation):
    """Remember only a verified conventional tap, tied to its local pixels."""
    if (action.get('type') != 'tap' or action.get('native_intent') not in _VISUAL_ANCHOR_INTENTS
            or not observation.get('screenshot_path') or action.get('target_id')):
        return None
    x, y = action.get('x'), action.get('y')
    if type(x) is not int or type(y) is not int:
        return None
    if not (0 <= x < observation['width'] and 0 <= y < observation['height']):
        return None
    anchor = {'intent': action['native_intent'], 'label': label(action.get('target_text')), 'x': x, 'y': y,
              'bounds': [max(0, x - 64), max(0, y - 64), min(observation['width'], x + 65), min(observation['height'], y + 65)],
              'observation': {k: observation[k] for k in ('package', 'width', 'height', 'foreground', 'native_state',
                              'observation_id', 'screenshot_path') if k in observation}}
    anchors = [a for a in context.get('visual_action_anchors', [])
               if (a.get('intent'), a.get('label')) != (anchor['intent'], anchor['label'])]
    context['visual_action_anchors'] = (anchors + [anchor])[-12:]
    return anchor


def visual_action_anchor(observation, action, anchors):
    if action.get('type') != 'tap' or action.get('native_intent') not in _VISUAL_ANCHOR_INTENTS:
        return None
    for anchor in reversed(anchors):
        old = anchor.get('observation') or {}
        if (anchor.get('intent') == action['native_intent'] and anchor.get('label') == label(action.get('target_text'))
                and same_surface(old, observation) and region_unchanged(old, observation, anchor['bounds'])):
            return anchor
    return None


def same_surface(before, after):
    if not after.get('ok', True) or after.get('input_allowed') is False:
        return False
    if any(before.get(k) != after.get(k) for k in ('package', 'width', 'height')):
        return False
    old, new = before.get('native_state') or {}, after.get('native_state') or {}
    if not old:
        old_foreground, new_foreground = before.get('foreground') or {}, after.get('foreground') or {}
        for key in ('window_id', 'window'):
            if old_foreground.get(key) and old_foreground.get(key) != new_foreground.get(key):
                return False
    if old and (not new or any(old.get(k) != new.get(k)
                               for k in ('observerEpoch', 'windowId', 'appVersion'))):
        return False
    return new.get('screenReady', True) and not new.get('nativeTaskOwnsDevice')


def descendant_labels(target, observation):
    """Current text belonging to an otherwise unnamed clickable container."""
    by_id = {t['id']: t for t in observation.get('targets', [])}
    result = set()
    for child in by_id.values():
        current = child
        for _ in range(12):
            if current['id'] == target['id']:
                if label(child.get('text')):
                    result.add(label(child['text']))
                break
            current = by_id.get(current.get('parent_id'))
            if not current:
                break
    return sorted(result)


def resolve_target(expected, observation):
    """Rebind a unique semantic target in its current region, ignoring tree indices."""
    if not expected or not (expected.get('text') or expected.get('resource_id')
                            or expected.get('editable') or expected.get('semantic_label')
                            or expected.get('semantic_children')):
        return None
    box = expected['bounds']
    matches = []
    for target in observation.get('targets', []):
        if not target.get('enabled', True) or label(target.get('text')) != label(expected.get('text')):
            continue
        if expected.get('resource_id') and target.get('resource_id') != expected['resource_id']:
            continue
        if expected.get('semantic_label') and not any(
                child.get('parent_id') == target.get('id') and label(child.get('text')) == label(expected['semantic_label'])
                for child in observation.get('targets', [])):
            continue
        if expected.get('semantic_children') and descendant_labels(target, observation) != expected['semantic_children']:
            continue
        if any(target.get(k) != expected.get(k) for k in ('class', 'editable', 'clickable', 'checked', 'selected', 'value')):
            continue
        if max(abs(a - b) for a, b in zip(box, target['bounds'])) > 12:
            continue
        matches.append(target)
    return matches[0] if len(matches) == 1 else None


def target_obscured(observation, target):
    state = observation.get('native_state') or {}
    windows = state.get('windows') or []
    base = next((w for w in windows if w.get('id') == state.get('windowId')), None)
    if base is None:
        return False  # The Android bridge independently checks window evidence.
    x, y = target['center']
    for window in windows:
        bounds = window.get('bounds') or {}
        if (window.get('id') != base['id'] and window.get('layer', -1) > base.get('layer', -1)
                and bounds.get('left', x + 1) <= x < bounds.get('right', x)
                and bounds.get('top', y + 1) <= y < bounds.get('bottom', y)):
            return True
    return False


def unobscured_point(observation, bounds, preferred=None):
    """Pick a point inside this same verified control, outside higher windows."""
    left, top, right, bottom = bounds
    points = ([preferred] if preferred else []) + [
        (int(left + (right - left) * x), int(top + (bottom - top) * y))
        for x, y in ((.5, .5), (.25, .5), (.75, .5), (.1, .5), (.9, .5), (.5, .25), (.5, .75))]
    for point in points:
        if (point and left <= point[0] < right and top <= point[1] < bottom
                and not target_obscured(observation, {'center': point})):
            return tuple(point)
    return None


def candidate_target(observation, candidate):
    title, shop = label(candidate.get('title')), label(candidate.get('shop'))
    if not title or not shop:
        return None
    targets = observation.get('targets', [])
    by_id = {t['id']: t for t in targets}
    matches = []
    for target in targets:
        box = target['bounds']
        if not target.get('clickable') or box[3] - box[1] > observation['height'] * .6:
            continue
        children = []
        for child in targets:
            current = child
            for _ in range(8):
                if current['id'] == target['id']:
                    children.append(child.get('text', ''))
                    break
                current = by_id.get(current.get('parent_id'))
                if not current:
                    break
        text = label(' '.join(children))
        if title in text and shop in text:
            matches.append(target)
    # Nested clickable containers identify the same card; use the smallest.
    minimal = [t for t in matches if not any(
        n['id'] != t['id'] and t['bounds'][0] <= n['bounds'][0] and t['bounds'][1] <= n['bounds'][1]
        and t['bounds'][2] >= n['bounds'][2] and t['bounds'][3] >= n['bounds'][3]
        and n['bounds'] != t['bounds'] for n in matches)]
    return minimal[0] if len(minimal) == 1 else None


def region_unchanged(before, after, box):
    """Compare only the saved target region, never the rest of the screenshot."""
    from PIL import Image
    try:
        with Image.open(before['screenshot_path']) as old, Image.open(after['screenshot_path']) as new:
            if old.size != new.size or not (0 <= box[0] < box[2] <= old.width and 0 <= box[1] < box[3] <= old.height):
                return False
            return old.convert('RGB').crop(box).tobytes() == new.convert('RGB').crop(box).tobytes()
    except (OSError, KeyError, TypeError):
        return False


def detail_footer_bounds(observation, footer, ocr):
    """Use observed purchase controls, excluding unrelated utility counters.

    This only proves a return to detail; it never authorizes a commerce action.
    Without matching local text, retain the original strict footer comparison.
    """
    if not ocr or ocr.get('observation_id') != observation.get('observation_id'):
        return list(footer)
    controls = []
    for record in ocr.get('records', []):
        if not re.fullmatch(r'加入购物车|加购物车|立即购买|马上购买|立即抢购|马上抢|到货通知|已售罄', label(record.get('text'))):
            continue
        box = record.get('bounds')
        if (isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box)
                and footer[0] <= box[0] < box[2] <= footer[2]
                and footer[1] <= box[1] < box[3] <= footer[3]):
            controls.append(box)
    if not controls:
        return list(footer)
    padding = max(4, max(box[3] - box[1] for box in controls) // 2)
    return [max(footer[0], min(box[0] for box in controls) - padding),
            max(footer[1], min(box[1] for box in controls) - padding),
            min(footer[2], max(box[2] for box in controls) + padding),
            min(footer[3], max(box[3] for box in controls) + padding)]


def region_similar(before, after, box, max_changed_ratio=0.02, channel_tolerance=24):
    """Like ``region_unchanged`` but tolerates a small changing area.

    Detail pages often carry countdowns or blinking badges inside the identity
    area. A changed product (other image/title) differs far more than 2 %.
    """
    from PIL import Image, ImageChops
    try:
        with Image.open(before['screenshot_path']) as old, Image.open(after['screenshot_path']) as new:
            if old.size != new.size or not (0 <= box[0] < box[2] <= old.width and 0 <= box[1] < box[3] <= old.height):
                return False
            a, b = old.convert('RGB').crop(box), new.convert('RGB').crop(box)
            if a.tobytes() == b.tobytes():
                return True
            diff = ImageChops.difference(a, b).convert('L').point(lambda v: 255 if v > channel_tolerance else 0)
            changed = diff.histogram()[255]
            return changed <= max_changed_ratio * a.width * a.height
    except (OSError, KeyError, TypeError):
        return False
