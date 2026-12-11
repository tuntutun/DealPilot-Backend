"""Shared recovery limit and read-only interpretation of user supplements."""
import re
from urllib.parse import urlsplit
MAX_RETRIES = 2
MAX_ATTEMPTS = 1 + MAX_RETRIES


def submitted_product_link(task_input):
    text = task_input.get('url') or task_input.get('text') or ''
    for match in re.finditer(r'https?://[^\s<>]+', text):
        url = match.group(0).rstrip('。；，)）]】')
        parsed = urlsplit(url)
        host = (parsed.hostname or '').lower()
        if parsed.username or parsed.password:
            continue
        if any(host == domain or host.endswith('.' + domain) for domain in ('tb.cn', 'taobao.com', 'tmall.com')):
            platform = 'TAOBAO_FAMILY'
        elif any(host == domain or host.endswith('.' + domain) for domain in ('jd.com', '3.cn')):
            platform = 'JD'
        else:
            continue
        if parsed.path.strip('/') or parsed.query:
            return url, platform
    return None


def route_supplement(original_stage, interpretation, page, platform):
    """Route only to existing verified stages; an uploaded image is not a live frame."""
    if interpretation.get('decision') == 'WAIT_USER':
        return None
    if interpretation.get('decision') == 'REINTERPRET_DEMAND':
        return 'demand' if original_stage == 'demand' else None
    business_panel = original_stage == 'detail_offer' and page.get('page_type') == 'OFFER_PANEL'
    if page.get('platform') != platform or not page.get('page_loaded') or any(
            item.get('blocking') and not (business_panel and item.get('type') in
                {'PANEL', 'OFFER_PANEL', 'DISCOUNT_PANEL', 'PROMOTION_PANEL'}) for item in page.get('overlays', [])):
        return None
    if page.get('page_type') in {'LOGIN', 'VERIFICATION'}:
        return None
    if original_stage == 'open_candidate' and page.get('page_type') == 'PRODUCT_DETAIL':
        return 'detail_offer' if interpretation.get('selected_product_supported') is True else None
    if original_stage == 'cart':
        return 'cart' if page.get('page_type') in {'CART', 'PRODUCT_DETAIL'} else None
    if original_stage in {'side_start', 'collect_candidates', 'open_candidate', 'detail_offer'}:
        return original_stage
    return None
