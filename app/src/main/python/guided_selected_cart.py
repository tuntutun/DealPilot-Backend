"""Closed transition rules for a user-authorized selection handoff."""
import json
from pathlib import Path

POLICY = json.loads(Path(__file__).with_name('selected_cart_policy.json').read_text())


def can_continue(previous, operation):
    return (previous.get('dispatch') == 'sent'
            and operation in POLICY['transitions'].get(previous.get('operation'), []))


def removed_own_overlay(receipt):
    if receipt.get('sent') is not False or receipt.get('error') != 'capture_window_obscured':
        return False
    detail = receipt.get('detail') or {}
    own = detail.get('progressOverlay') or {}
    removed = own.get('removedWindowId')
    if type(removed) is not int or own.get('attached') is not False or own.get('suppressed') is not True:
        return False
    windows = detail.get('windows') or []
    base = next((w for w in windows if w.get('id') == detail.get('window')), {})
    above = [w for w in windows if w.get('layer', -1) > base.get('layer', 1000) and w.get('type') != 3]
    return bool(above) and all(w.get('id') == removed and w.get('type') == 4 for w in above)
