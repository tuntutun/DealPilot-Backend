"""Migrate saved editorial output locally; upgrading is not a model request."""
import copy
import hashlib
import json
import re

import offer_fingerprint_v1 as legacy
import offer_interpretation as output


def _old_payload_digest(result, template):
    # v1 overwrote only identity and added state/rows after taking its digest.
    # Reconstruct that exact payload to distinguish changed facts from a cache
    # whose format or provenance we cannot establish.
    if any(k not in result for k in template if k != 'rules'):
        return None
    data = {k: copy.deepcopy(result[k]) for k in template if k != 'rules'}
    data['identity'] = copy.deepcopy(template['identity'])
    for source in data['sources']:
        source.pop('rule_reference_value', None)
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _reproject(result, data):
    data = copy.deepcopy(data)
    # Historical explanations retain their original rule snapshot. A rule
    # corpus edit must not change a previously displayed conversion value.
    data['rules'] = copy.deepcopy(result.get('rules') or [])
    old_sources = {s['id']: s for s in result.get('sources', [])}
    identity = copy.deepcopy(result.get('identity') or data['identity'])
    rows = []
    for source in data['sources']:
        possible = [s for s in old_sources.values()
                    if s['id'] == source['id'] or s.get('text') in source.get('originals', [])]
        possible.sort(key=lambda s: (s['id'] != source['id'], s.get('text') != source['text']))
        source.pop('rule_reference_value', None)
        reference = next((s.get('rule_reference_value') for s in possible if s.get('rule_reference_value')), None)
        if reference:
            source['rule_reference_value'] = copy.deepcopy(reference)
        row = None
        if result.get('state') == 'ready':
            for old_source in possible:
                candidate = next((r for r in result.get('rows', [])
                                  if r.get('source_ids') == [old_source['id']]), None)
                if not candidate:
                    continue
                description = str(candidate.get('description') or '').strip()
                if (output.compact(description) == output.compact(old_source.get('text'))
                        or re.fullmatch(r'已(?:读取|观测到)(?:此项|该项)?优惠[，,；;。\s]*(?:适用条件待核实[。]?)?', description)):
                    # Earlier ready results could contain full-source fallback
                    # rows or empty report boilerplate. Rebuild those locally.
                    continue
                candidate = {k: candidate.get(k, '') for k in ('title', 'description', 'condition')}
                candidate['source_ids'] = [source['id']]
                try:
                    checked = output.validate({'identity': identity, 'rows': [candidate]},
                                              {**data, 'sources': [source]})['rows'][0]
                    if checked.get('editorial_status') == 'accepted':
                        row = checked
                        break
                except (ValueError, TypeError, KeyError):
                    continue
        rows.append(row or output.fallback({**data, 'sources': [source]})['rows'][0])
    return {**data, 'identity': identity, 'rows': rows,
            'presentation_version': output.PRESENTATION_VERSION,
            'state': 'ready' if result.get('state') == 'ready' else 'fallback',
            'editorial_status': 'locally_migrated'}


def migrate(saved, report):
    """Return (entry, changed), leaving provably new evidence eligible to run."""
    if not saved:
        return saved, False
    result = saved.get('result') or {}
    if saved.get('evidence_digest'):
        if result.get('presentation_version', 1) >= output.PRESENTATION_VERSION:
            return saved, False
        digest = output.fingerprint(report)
        if saved.get('evidence_digest') != digest or saved.get('fingerprint') != digest:
            # New evidence is handled by the normal scheduler. Presentation
            # migration must never certify an explanation of another capture.
            return saved, False
        return {**saved, 'result': _reproject(result, output.build(report))}, True
    digest = output.fingerprint(report)
    if saved.get('fingerprint') == digest:
        return {**saved, 'evidence_digest': digest,
                'result': _reproject(result, output.build(report))}, True
    template = legacy.build(report)
    old_digest = legacy.fingerprint(report)
    if saved.get('fingerprint') == old_digest:
        return {**saved, 'fingerprint': digest, 'evidence_digest': digest,
                'legacy_fingerprint': old_digest,
                'result': _reproject(result, output.build(report))}, True
    if _old_payload_digest(result, template) == saved.get('fingerprint'):
        # This is a genuine v1 cache and its current evidence differs. The
        # normal per-evidence-version scheduler can explain the new facts.
        return saved, False
    # Unknown old cache: keep its generated text as history, without treating
    # it as proof for the current report or silently launching a new model.
    return {'fingerprint': digest, 'evidence_digest': digest,
            'historical_result': copy.deepcopy(result),
            'historical_fingerprint': saved.get('fingerprint'),
            'result': {**output.fallback(output.build(report), 'fallback'),
                       'editorial_status': 'historical_evidence_unconfirmed'}}, True
