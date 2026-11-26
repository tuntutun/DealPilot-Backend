"""Remember what the user actually chose, after the quote and off the main chain.

The user's own cart selection is the final choice: they pick the spec, add it
and tick the items before asking for the quote. Recording it needs no extra
screenshot, model call or agent step, so it never delays a task. Earlier
purchases are offered to the next demand step as reference data only.
"""
import json
import os
import threading
from datetime import datetime, timezone

FILE = 'preferences.json'
KEEP = 50
_lock = threading.Lock()


def build(task, context, report):
    """One record per task from the user's selected cart and the product page."""
    cart = report.get('cart') or {}
    items = [{key: item.get(key) for key in ('title', 'spec', 'quantity', 'shop')}
             for item in cart.get('selected_items') or [] if item.get('title')]
    if not items and cart.get('title'):
        items = [{key: cart.get(key) for key in ('title', 'spec', 'quantity', 'shop')}]
    if not items:
        return None
    detail = report.get('detail_facts') or {}
    demand = context.get('demand') or {}
    verified = (report.get('purchase') or {}).get('baseline', {}).get('status') == 'verified'
    subsidies = [o.get('text') for o in report.get('offers') or []
                 if o.get('kind') == 'SUBSIDY' and o.get('verification') == 'image_verified']
    return {
        'task_id': task['id'],
        'recorded_at': datetime.now(timezone.utc).isoformat(),
        'platform': report.get('platform'),
        'need': (task.get('input') or {}).get('text'),
        'product_goal': demand.get('product_goal'),
        'requirements': demand.get('requirements') or [],
        'search_query': context.get('source_search_query'),
        'items': items,
        'product_page': {'title': detail.get('title'), 'shop': detail.get('shop'),
                         'attributes': [a.get('value') for a in detail.get('visible_attributes') or [] if a.get('value')]},
        'basket_total_minor': cart.get('basket_total_minor') if verified else None,
        'selected_count': cart.get('selected_count'),
        'subsidies_seen': subsidies,
        'source': 'user_selected_cart',
    }


def save(data_dir, record):
    """Replace this task's record and keep the most recent ones; atomic on disk."""
    path = data_dir / FILE
    with _lock:
        rows = load(data_dir)
        rows = [r for r in rows if r.get('task_id') != record['task_id']] + [record]
        rows = rows[-KEEP:]
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(rows, ensure_ascii=False))
        os.replace(temporary, path)
    return record


def load(data_dir):
    try:
        rows = json.loads((data_dir / FILE).read_text())
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def forget(data_dir, task_id):
    """Remove the task-derived preference together with permanent task deletion."""
    path = data_dir / FILE
    with _lock:
        if not path.exists():
            return
        rows = [row for row in load(data_dir) if row.get('task_id') != task_id]
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(rows, ensure_ascii=False))
        os.replace(temporary, path)


def recent(data_dir, limit=5):
    """Compact history for a prompt: what was bought, never prices as targets."""
    history = []
    for row in reversed(load(data_dir)[-limit:]):
        history.append({'when': (row.get('recorded_at') or '')[:10], 'platform': row.get('platform'),
                        'need': row.get('need'),
                        'chosen': ['；'.join(filter(None, [i.get('title'), i.get('spec'),
                                                          ('×%s' % i['quantity']) if i.get('quantity') else None]))
                                   for i in row.get('items') or []][:3]})
    return history


def record_later(store, task_id, side):
    """Start the background recorder; any failure is an event, never a task error."""
    def run():
        try:
            # Share the store lock with deletion so a delayed recorder cannot
            # recreate a preference after its source task has been removed.
            with store._lock:
                task = store.get_task(task_id)
                if task is None:
                    return
                context = task.get('context') or {}
                report = (context.get('platform_reports') or {}).get(side.lower()) or {}
                row = build(task, context, report)
                if row is None:
                    store.event(task_id, 'PREFERENCE_SKIPPED', message='购物车未读到勾选商品，本次不记录偏好')
                    return
                save(store.data_dir, row)
                store.event(task_id, 'PREFERENCE_RECORDED', message='已在后台记录本次选择',
                            data={'items': row['items'], 'platform': row['platform']})
        except Exception as error:  # A preference never fails the shopping task.
            try:
                store.event(task_id, 'PREFERENCE_SKIPPED', message='偏好记录未完成',
                            data={'reason': type(error).__name__, 'detail': str(error)[:160]})
            except Exception:
                pass
    thread = threading.Thread(target=run, name='preference-' + task_id[:8], daemon=True)
    thread.start()
    return thread
