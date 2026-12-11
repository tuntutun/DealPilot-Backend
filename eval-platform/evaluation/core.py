"""Independent, deterministic evaluation of saved evidence and output JSON.

This module does not call a model, execute the app, or infer a reference answer.
`done` means the declared checks passed, never that a release is approved. Text
checks are literal constraints, not proofs of semantic entailment. Fixture-only
checks are deferred to the semantic judge for recorded or live candidates.
"""
import math
import re

STAGES = ('reading', 'raw_output', 'delivered_output')
_MISSING = object()


def _error(errors, path, code, message):
    errors.append({'path': path, 'code': code, 'message': message})


def _token(value):
    return str(value).replace('~', '~0').replace('/', '~1')


def _json(value, path, errors, ancestors=None):
    """Reject Python-only values, nonfinite numbers and cyclic containers."""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            _error(errors, path, 'invalid_json', 'JSON numbers must be finite')
        return
    if type(value) not in (list, dict):
        _error(errors, path, 'invalid_json', 'Value must be JSON data')
        return
    ancestors = set() if ancestors is None else ancestors
    if id(value) in ancestors:
        _error(errors, path, 'invalid_json', 'Cyclic JSON value')
        return
    ancestors = ancestors | {id(value)}
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                _error(errors, path, 'invalid_json', 'Object keys must be strings')
            else:
                _json(item, path + '/' + _token(key), errors, ancestors)
    else:
        for index, item in enumerate(value):
            _json(item, path + '/' + str(index), errors, ancestors)


def _object(value, path, errors):
    if type(value) is not dict:
        _error(errors, path, 'type', 'Expected an object')
        return {}
    return value


def _field(obj, name, kind, path, errors, choices=None, nonempty=False):
    value = obj.get(name, _MISSING)
    location = path + '/' + name
    if value is _MISSING:
        _error(errors, location, 'required', 'Required field is missing')
    elif type(value) is not kind:
        _error(errors, location, 'type', 'Expected ' + kind.__name__)
    elif nonempty and not value.strip():
        _error(errors, location, 'empty', 'Expected nonempty text')
    elif choices is not None and value not in choices:
        _error(errors, location, 'enum', 'Unsupported value')
    return value


def _rows(obj, name, path, errors):
    values = _field(obj, name, list, path, errors)
    if type(values) is not list:
        return []
    rows, seen = [], set()
    for index, value in enumerate(values):
        location = path + '/' + name + '/' + str(index)
        row = _object(value, location, errors)
        identity = _field(row, 'id', str, location, errors, nonempty=True)
        if type(identity) is str:
            if identity in seen:
                _error(errors, location + '/id', 'duplicate_id', 'IDs must be unique within this list')
            seen.add(identity)
        rows.append((row, location))
    return rows


def _pointer_tokens(pointer):
    if type(pointer) is not str or (pointer and not pointer.startswith('/')):
        raise ValueError('Path must be an RFC 6901 JSON pointer; empty path means the root')
    if re.search(r'~(?![01])', pointer):
        raise ValueError('JSON pointer contains an invalid escape')
    return [] if pointer == '' else [part.replace('~1', '/').replace('~0', '~')
                                    for part in pointer[1:].split('/')]


def validate_case(case):
    """Return {valid, errors}; never treat metadata as proof of human review."""
    errors = []
    _json(case, '', errors)
    case = _object(case, '', errors)
    version = _field(case, 'schema_version', int, '', errors)
    if type(version) is int and version != 1:
        _error(errors, '/schema_version', 'version', 'Only schema version 1 is supported')
    for name in ('id', 'group_id', 'platform'):
        _field(case, name, str, '', errors, nonempty=True)
    _field(case, 'split', str, '', errors, choices=('development', 'holdout'))
    provenance = _object(case.get('provenance'), '/provenance', errors)
    _field(provenance, 'kind', str, '/provenance', errors,
           choices=('historical', 'synthetic', 'fresh_capture'))
    _field(provenance, 'used_for_development', bool, '/provenance', errors)
    review = _object(case.get('review'), '/review', errors)
    _field(review, 'status', str, '/review', errors, choices=('candidate', 'approved'))
    for name in ('author', 'reviewer'):
        _field(review, name, str, '/review', errors)
    _field(review, 'reviewer_kind', str, '/review', errors, choices=('human', 'agent'))
    if review.get('status') == 'approved':
        for name in ('author', 'reviewer'):
            if type(review.get(name)) is str and not review[name].strip():
                _error(errors, '/review/' + name, 'empty', 'Approved cases require named reviewers')
    inputs = _object(case.get('input'), '/input', errors)
    _field(inputs, 'user_request', str, '/input', errors, nonempty=True)
    evidence = _rows(inputs, 'evidence', '/input', errors)
    evidence_ids = {row['id'] for row, _ in evidence if type(row.get('id')) is str}
    for row, path in evidence:
        # Text may be empty for an image-only case; its image is reviewed separately.
        _field(row, 'text', str, path, errors)
        if 'image' in row:
            image_path = path + '/image'
            image = _object(row['image'], image_path, errors)
            filename = _field(image, 'path', str, image_path, errors, nonempty=True)
            if type(filename) is str and (filename.startswith(('/', '~')) or chr(92) in filename
                    or ':' in filename or any(ord(c) < 32 for c in filename)
                    or any(part in ('', '.', '..') for part in filename.split('/'))):
                _error(errors, image_path + '/path', 'unsafe_path', 'Image paths must be relative without traversal')
            digest = _field(image, 'sha256', str, image_path, errors)
            if type(digest) is str and not re.fullmatch('[a-fA-F0-9]{64}', digest):
                _error(errors, image_path + '/sha256', 'digest', 'Expected a SHA-256 hexadecimal digest')
    reference = _object(case.get('reference'), '/reference', errors)
    for name in ('facts', 'requirements'):
        if type(reference.get(name)) is list and not reference[name]:
            _error(errors, '/reference/' + name, 'empty', 'Semantic evaluation requires nonempty ' + name)
    for row, path in _rows(reference, 'facts', '/reference', errors):
        _field(row, 'text', str, path, errors, nonempty=True)
        _field(row, 'critical', bool, path, errors)
        refs = _field(row, 'evidence_ids', list, path, errors)
        if type(refs) is list:
            if not refs:
                _error(errors, path + '/evidence_ids', 'empty', 'Facts require evidence references')
            seen = set()
            for index, ref in enumerate(refs):
                location = path + '/evidence_ids/' + str(index)
                if type(ref) is not str or ref not in evidence_ids:
                    _error(errors, location, 'unknown_evidence', 'Reference must name supplied evidence')
                elif ref in seen:
                    _error(errors, location, 'duplicate_id', 'Evidence references must be unique')
                else:
                    seen.add(ref)
    for row, path in _rows(reference, 'requirements', '/reference', errors):
        _field(row, 'text', str, path, errors, nonempty=True)
        _field(row, 'dimension', str, path, errors, choices=('reading', 'conclusion', 'structure'))
        _field(row, 'critical', bool, path, errors)
    for row, path in _rows(reference, 'checks', '/reference', errors):
        _field(row, 'stage', str, path, errors, choices=STAGES)
        pointer = _field(row, 'path', str, path, errors)
        if type(pointer) is str:
            try:
                _pointer_tokens(pointer)
            except ValueError as error:
                _error(errors, path + '/path', 'invalid_pointer', str(error))
        op = _field(row, 'op', str, path, errors, choices=('equals', 'contains', 'not_contains', 'unique'))
        _field(row, 'critical', bool, path, errors)
        if 'fixture_only' in row:
            _field(row, 'fixture_only', bool, path, errors)
        if 'expected' not in row:
            _error(errors, path + '/expected', 'required', 'Expected value is required, including null')
        elif op == 'unique' and type(row['expected']) is not bool:
            _error(errors, path + '/expected', 'type', 'unique expects a boolean')
        if type(pointer) is str and row.get('expected') is not None:
            try:
                field = (_pointer_tokens(pointer) or [''])[-1]
            except ValueError:
                field = ''
            if field.endswith('_minor') and type(row.get('expected')) is not int:
                _error(errors, path + '/expected', 'integer_minor', 'Minor-unit references must be integers or null')
    return {'valid': not errors, 'errors': errors}


def validate_candidate(case, candidate):
    """Missing stages are allowed and scored not_evaluated; JSON null is present."""
    errors = []
    _json(candidate, '', errors)
    candidate = _object(candidate, '', errors)
    case_id = _field(candidate, 'case_id', str, '', errors, nonempty=True)
    if type(case) is not dict or case_id != case.get('id'):
        _error(errors, '/case_id', 'case_mismatch', 'Candidate must name the evaluated case')
    run = _object(candidate.get('run'), '/run', errors)
    _field(run, 'mode', str, '/run', errors, choices=('recorded', 'live', 'fixture'))
    _field(run, 'model', str, '/run', errors, nonempty=True)
    digest = _field(run, 'prompt_sha256', str, '/run', errors)
    if type(digest) is str and not re.fullmatch('[a-fA-F0-9]{64}', digest):
        _error(errors, '/run/prompt_sha256', 'digest', 'Expected a SHA-256 hexadecimal digest')
    return {'valid': not errors, 'errors': errors}


def release_eligible(case):
    """Metadata gate only; the runner must separately verify the frozen manifest."""
    if not validate_case(case)['valid']:
        return False
    provenance, review = case['provenance'], case['review']
    return bool(case['split'] == 'holdout' and provenance['kind'] == 'fresh_capture'
                and provenance['used_for_development'] is False
                and review['status'] == 'approved' and review['reviewer_kind'] == 'human'
                and review['author'].strip() and review['reviewer'].strip()
                and review['author'].strip().casefold() != review['reviewer'].strip().casefold())


def _equal(left, right):
    # bool, int and float must not compare interchangeably (including nested data).
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    if type(left) is list:
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right))
    return left == right


def _resolve(document, pointer):
    current = document
    for token in _pointer_tokens(pointer):
        if type(current) is dict and token in current:
            current = current[token]
        elif type(current) is list and re.fullmatch(r'0|[1-9][0-9]*', token) and int(token) < len(current):
            current = current[int(token)]
        else:
            raise KeyError(pointer)
    return current


def _contains(actual, expected):
    if type(actual) is str and type(expected) is str:
        return expected in actual
    if type(actual) is list:
        return any(_equal(item, expected) for item in actual)
    if type(actual) is dict and type(expected) is dict:
        return all(key in actual and _equal(actual[key], value) for key, value in expected.items())
    raise TypeError('contains requires string/string, array/item, or object/subset-object')


def _check_fields(check):
    return {key: check[key] for key in ('id', 'path', 'op', 'critical', 'expected', 'fixture_only')
            if key in check}


def _score_check(check, document):
    result = _check_fields(check)
    try:
        actual = _resolve(document, check['path'])
    except KeyError:
        return {**result, 'status': 'fail', 'error': {'code': 'missing_path', 'message': 'JSON pointer did not resolve'}}
    result['actual'] = actual
    try:
        op, expected = check['op'], check['expected']
        if op == 'equals':
            matches = _equal(actual, expected)
        elif op in ('contains', 'not_contains'):
            matches = _contains(actual, expected)
            if op == 'not_contains':
                matches = not matches
        else:
            if type(actual) is not list:
                raise TypeError('unique requires an array')
            unique = not any(_equal(value, previous) for index, value in enumerate(actual) for previous in actual[:index])
            matches = unique is expected
    except TypeError as error:
        return {**result, 'status': 'fail', 'error': {'code': 'comparison_type', 'message': str(error)}}
    if not matches:
        return {**result, 'status': 'fail', 'error': {'code': 'mismatch', 'message': 'Reference assertion was not satisfied'}}
    return {**result, 'status': 'done'}


def deterministic_score(case, candidate):
    """Evaluate all declared stage checks without production validation or repair.

    contains: literal substring; a deeply equal array item; or exact key/value
    subset of an object. unique: deep, type-strict array uniqueness equals the
    declared expected boolean. No semantic equivalence or numeric tolerance.
    fixture_only checks are deferred for recorded/live candidates; stage done
    then means all applicable hard checks passed, not that semantics passed.
    """
    validations = {'case': validate_case(case), 'candidate': validate_candidate(case, candidate)}
    errors = [{**error, 'source': source} for source, validation in validations.items() for error in validation['errors']]
    result = {'case_id': case.get('id') if type(case) is dict and type(case.get('id')) is str else None,
              'status': 'not_evaluated', 'release_eligible': release_eligible(case),
              'errors': errors, 'stages': {}, 'critical_failures': []}
    for stage in STAGES:
        section = {'status': 'not_evaluated', 'checks': []}
        result['stages'][stage] = section
        if errors:
            section['reason'] = 'invalid_input'
            continue
        checks = [check for check in case['reference']['checks'] if check['stage'] == stage]
        if stage not in candidate:
            section['reason'] = 'missing_stage'
            section['checks'] = [{**_check_fields(check), 'status': 'not_evaluated',
                                  'reason': 'missing_stage'} for check in checks]
        elif not checks:
            section['reason'] = 'no_checks'
        else:
            for check in checks:
                if check.get('fixture_only', False) and candidate['run']['mode'] != 'fixture':
                    section['checks'].append({**_check_fields(check), 'status': 'not_evaluated',
                                              'reason': 'fixture_only'})
                else:
                    section['checks'].append(_score_check(check, candidate[stage]))
            section['status'] = 'fail' if any(row['status'] == 'fail' for row in section['checks']) else 'done'
            if section['status'] == 'done' and any(row.get('reason') == 'fixture_only' for row in section['checks']):
                section['reason'] = 'semantic_checks_deferred'
            result['critical_failures'].extend({'stage': stage, 'id': row['id']}
                for row in section['checks'] if row['status'] == 'fail' and row['critical'])
    states = [section['status'] for section in result['stages'].values()]
    result['status'] = 'fail' if errors or 'fail' in states else 'done' if all(state == 'done' for state in states) else 'not_evaluated'
    return result
