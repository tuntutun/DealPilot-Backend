"""PC cart checkbox evidence. A product-card point is never a checkbox."""
import copy
import json
import re

from PIL import Image, ImageStat

from target_regions import same_surface


def _pixels(image):
    """Pixel tuples without Image.getdata, which Pillow 14 removes."""
    bands, raw = len(image.getbands()), image.tobytes()
    return [tuple(raw[i:i + bands]) for i in range(0, len(raw), bands)]


def _shade_unchanged(old, current):
    """Allow a mild neutral fade; retain pixel geometry, color and glyph checks.

    A separate affine fit per small tile follows gradual overlay shading.
    The maximum residual still rejects changed characters and checkbox fills.
    """
    if old.tobytes() == current.tobytes():
        return True
    for top in range(0, old.height, 32):
        for left in range(0, old.width, 32):
            box = (left, top, min(left + 32, old.width), min(top + 32, old.height))
            a, b = _pixels(old.crop(box)), _pixels(current.crop(box))
            if len(a) < 4:
                if a != b:
                    return False
                continue
            x = [channel for pixel in a for channel in pixel]
            y = [channel for pixel in b for channel in pixel]
            mx, my = sum(x) / len(x), sum(y) / len(y)
            variance = sum((v - mx) ** 2 for v in x)
            scale = sum((v - mx) * (z - my) for v, z in zip(x, y)) / variance if variance > len(x) * 64 else 1.0
            offset = my - scale * mx
            if not .70 <= scale <= 1.43 or abs(offset) > 45:
                return False
            errors = [max(abs(scale * p[channel] + offset - q[channel]) for channel in range(3))
                      for p, q in zip(a, b)]
            if max(errors) > 18 or sum(error > 5 for error in errors) > max(1, len(errors) // 100):
                return False
    return True


def cart_identity(cart):
    attributes = cart.get('configuration') or {}
    if isinstance(attributes, list):
        attributes = {item.get('key'): item.get('value') for item in attributes if isinstance(item, dict)}
    return json.dumps([cart.get('product_title'), cart.get('shop'), attributes], sort_keys=True, ensure_ascii=False)


def remember_checkbox(observation, page, cart, platform):
    if (not observation or not observation.get('screenshot_path')
            or page.get('page_type') != 'CART' or page.get('platform') != platform or not page.get('page_loaded')
            or any(item.get('blocking') for item in page.get('overlays', []))
            or not cart.get('target_found') or type(cart.get('selected_count')) is not int
            or cart['selected_count'] != 0 or type(cart.get('total_minor')) is not int or cart['total_minor'] != 0):
        return None
    width, height = observation['width'], observation['height']
    controls, titles, totals = [], [], []
    for node in page.get('landmarks', []):
        text = str(node.get('label') or '')
        x, y = node.get('x'), node.get('y')
        if type(x) is not int or type(y) is not int or not (0 <= x < width and 0 <= y < height):
            continue
        if (re.search(r'目标.*(?:勾选框|复选框)', text) and not re.search(r'店铺|商店|全选|已勾选|已选中', text)
                and 0 <= x < width * .20 and height * .10 < y < height * .86):
            controls.append(node)
        if re.search(r'目标.*(?:标题|名称|商品名)', text):
            titles.append(node)
        if re.search(r'底部合计|购物车合计|合计金额|^合计', text) and y > height * .80:
            totals.append(node)
    if len(controls) != 1 or len(titles) != 1 or len(totals) != 1:
        return None
    point, title = controls[0], titles[0]
    x, y = point['x'], point['y']
    if title['x'] <= x + width * .10 or not y - height * .18 < title['y'] < y + height * .04:
        return None
    radius = max(20, min(36, int(width * .025)))
    checkbox = [max(0, x - radius), max(0, y - radius), min(width, x + radius + 1), min(height, y + radius + 1)]
    row = [min(width - 1, x + radius + 1), max(0, title['y'] - max(20, height // 60)),
           width - 8, min(height, max(title['y'], y) + max(80, int(height * .12)))]
    if row[0] >= row[2] or row[1] >= row[3]:
        return None
    footer_y = totals[0]['y']
    footer_radius = max(25, int(height * .025))
    footer = [width // 4, max(0, footer_y - footer_radius), width, min(height, footer_y + footer_radius + 1)]
    try:
        with Image.open(observation['screenshot_path']) as picture:
            if picture.size != (width, height):
                return None
            if any(max(ImageStat.Stat(picture.convert('RGB').crop(box)).stddev) < 3 for box in (checkbox, row, footer)):
                return None
    except (OSError, ValueError):
        return None
    return {'observation': copy.deepcopy(observation), 'x': x, 'y': y, 'regions': [checkbox, row, footer],
            'identity': cart_identity(cart), 'platform': platform}


def matches_checkbox(anchor, observation):
    before = anchor['observation']
    if (before.get('task_id') != observation.get('task_id')
            or before.get('serial') != observation.get('serial') or not same_surface(before, observation)):
        return False
    try:
        with Image.open(before['screenshot_path']) as old, Image.open(observation['screenshot_path']) as fresh:
            if old.size != fresh.size or fresh.size != (observation['width'], observation['height']):
                return False
            old, fresh = old.convert('RGB'), fresh.convert('RGB')
            return all(0 <= box[0] < box[2] <= old.width and 0 <= box[1] < box[3] <= old.height
                       and _shade_unchanged(old.crop(box), fresh.crop(box)) for box in anchor['regions'])
    except (OSError, KeyError, ValueError, TypeError):
        return False
