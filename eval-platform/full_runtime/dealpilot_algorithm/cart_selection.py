"""Keep listing choice, observed SKU and verified cross-platform baseline distinct."""
import copy


def observed_selection(cart, observation):
    if not cart.get('target_found') or not cart.get('product_title'):
        return None
    return {**{key: copy.deepcopy(cart.get(key)) for key in
               ('product_title', 'shop', 'configuration', 'quantity')},
            'observation_id': observation.get('observation_id'),
            'screenshot_url': observation.get('screenshot_url'),
            'provenance': 'OBSERVED_CART_AFTER_HUMAN_ADD', 'quote_verified': False}


def scope_cart_request(role, request, context):
    """Do not inject a generated listing-choice note as a user's SKU constraint."""
    stage = (context.get('runtime') or {}).get('stage')
    navigation = role in {'navigator', 'page_operator', 'page_recognizer'} and stage == 'cart'
    reading = role in {'page_info', 'product_extractor'} and request.get('subtask') in {'CART_FACTS', 'CART'}
    reviewing = role == 'evidence_reviewer' and request.get('subtask') == 'verify_cart_quote'
    if not (navigation or reading or reviewing):
        return request
    result = copy.deepcopy(request)
    side = str((context.get('runtime') or {}).get('side') or request.get('side') or '').lower()
    candidate = result.pop('selected_candidate', None) or context.get(side + '_selected_candidate') or {}
    result['listing_reference'] = {key: candidate.get(key) for key in ('title', 'shop')}
    result['listing_reference']['scope'] = 'PRODUCT_LINK_ONLY_NOT_SELECTED_SKU'
    result['selection_policy'] = {
        'sku_basis': 'VERIFIED_SOURCE_CART' if side == 'target' else 'ACTUAL_CART_AFTER_HUMAN_ADD',
        'listing_attributes_are_requirements': False,
        'explicit_user_requirements': 'Retain actual user text; never infer SKU requirements from a listing-choice event.',
    }
    result['observed_cart_selection'] = copy.deepcopy(context.get(side + '_cart_selection'))
    result['actual_source_selection'] = copy.deepcopy(context.get('source_selection')) if side == 'target' else None
    # Older releases recorded the whole candidate title as if the user had
    # explicitly confirmed every SKU field. Keep real typed clarifications.
    notes = []
    for note in result.get('human_clarifications') or []:
        if note.get('type') == 'choose_candidate' and (note.get('implicit') or
                ('implicit' not in note and str(note.get('note') or '').startswith('用户已明确选择当前候选：'))):
            continue
        notes.append(note)
    result['human_clarifications'] = notes
    result.pop('human_target_confirmation', None)
    expected = result.get('expected_product')
    if isinstance(expected, dict):
        result['expected_product'] = {key: expected.get(key) for key in ('product_title', 'shop')}
        result['expected_product']['scope'] = 'PRODUCT_LINK_ONLY_NOT_SELECTED_SKU'
    if reading:
        # Model-generated demand attributes are not explicit user constraints;
        # the original task_input and typed clarifications remain available.
        result.pop('demand', None)
    if navigation:
        facts = result.get('facts') or {}
        cart = facts.get('target_cart_facts') or {}
        facts.pop('human_notes', None)
        if cart.get('target_found'):
            # Navigation acts on this observed row, not historical judgments
            # such as CAPACITY_MISMATCH produced by an older reader.
            facts['target_cart_facts'] = {key: value for key, value in cart.items() if key != 'condition_flags'}
            facts['expected_product'] = {key: cart.get(key) for key in ('product_title', 'shop', 'configuration')}
            result.pop('listing_reference', None)
            result.pop('selected_candidate', None)
            result.pop('task_input', None)
        elif isinstance(facts.get('expected_product'), dict):
            facts['expected_product'] = {key: facts['expected_product'].get(key) for key in ('product_title', 'shop')}
            facts['expected_product']['scope'] = 'PRODUCT_LINK_ONLY_NOT_SELECTED_SKU'
        result['facts'] = facts
    return result
