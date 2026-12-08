"""Offline evaluator tests with invented cases, never reviewed gold evidence."""
import copy
import unittest

from evaluation.core import deterministic_score, release_eligible, validate_candidate, validate_case


def case():
    return {
        'schema_version': 1, 'id': 'example', 'group_id': 'session-one', 'platform': 'JD',
        'split': 'development',
        'provenance': {'kind': 'synthetic', 'used_for_development': True},
        'review': {'status': 'candidate', 'author': 'fixture-author', 'reviewer': '', 'reviewer_kind': 'agent'},
        'input': {'user_request': '核对金额和使用门槛', 'evidence': [{'id': 'e1', 'text': '满500减50'}]},
        'reference': {
            'facts': [{'id': 'f1', 'text': '门槛500元，减50元', 'evidence_ids': ['e1'], 'critical': True}],
            'requirements': [{'id': 'r1', 'text': '保留优惠条件', 'dimension': 'structure', 'critical': True}],
            'checks': [
                {'id': 'threshold', 'stage': 'reading', 'path': '/threshold_minor', 'op': 'equals', 'expected': 50000, 'critical': True},
                {'id': 'amount', 'stage': 'raw_output', 'path': '/amount_minor', 'op': 'equals', 'expected': 5000, 'critical': True},
                {'id': 'condition', 'stage': 'delivered_output', 'path': '/condition', 'op': 'contains', 'expected': '满500', 'critical': True}
            ]}}


def candidate():
    return {'case_id': 'example', 'reading': {'threshold_minor': 50000},
            'raw_output': {'amount_minor': 5000}, 'delivered_output': {'condition': '满500减50'},
            'run': {'mode': 'fixture', 'model': 'invented-fixture', 'prompt_sha256': 'a' * 64}}


def one_check(op, expected, actual, path=''):
    reference = case()
    reference['reference']['checks'] = [{'id': 'one', 'stage': stage, 'path': path, 'op': op,
                                        'expected': expected, 'critical': True} for stage in ('reading',)]
    output = candidate();output['reading'] = actual
    return deterministic_score(reference, output)['stages']['reading']['checks'][0]


class ValidationTests(unittest.TestCase):
    def test_candidate_case_accepts_user_requirements_and_extra_metadata(self):
        reference, output = case(), candidate()
        reference['input']['evidence'][0].update(image={'path': 'images/source.png', 'sha256': 'b' * 64})
        output['run'].update(cost=0, duration_ms=12, version='test')
        self.assertTrue(validate_case(reference)['valid'])
        self.assertTrue(validate_candidate(reference, output)['valid'])
        self.assertFalse(release_eligible(reference))

    def test_unknown_or_duplicate_evidence_and_check_ids_are_errors(self):
        reference = case();reference['reference']['facts'][0]['evidence_ids'] = ['missing']
        self.assertIn('unknown_evidence', [e['code'] for e in validate_case(reference)['errors']])
        reference = case();reference['reference']['checks'].append(copy.deepcopy(reference['reference']['checks'][0]))
        self.assertIn('duplicate_id', [e['code'] for e in validate_case(reference)['errors']])

    def test_missing_group_id_and_boolean_schema_version_do_not_validate(self):
        for name, value in [('group_id', ''), ('schema_version', True)]:
            reference = case();reference[name] = value
            self.assertFalse(validate_case(reference)['valid'])

    def test_invalid_candidate_metadata_and_case_mismatch_fail_explicitly(self):
        for mutate in (lambda row: row.update(case_id='other'), lambda row: row.pop('run'),
                       lambda row: row['run'].pop('mode'), lambda row: row['run'].pop('model'),
                       lambda row: row['run'].update(prompt_sha256='not-a-hash')):
            output = candidate();mutate(output)
            result = deterministic_score(case(), output)
            self.assertEqual(result['status'], 'fail')
            self.assertTrue(result['errors'])
            self.assertTrue(all(s['reason'] == 'invalid_input' for s in result['stages'].values()))

    def test_unsafe_image_paths_are_rejected_without_reading_files(self):
        for path in ('/tmp/x.png', '../x.png', 'images/../x.png', 'C:/x.png', r'C:\x.png',
                     'https://example.com/x.png', './x.png', '~user/x.png', 'images//x.png',
                     'images' + chr(92) + 'x.png', 'images/' + chr(0) + 'x.png'):
            reference = case();reference['input']['evidence'][0]['image'] = {'path': path, 'sha256': 'b' * 64}
            self.assertFalse(validate_case(reference)['valid'], path)

    def test_non_json_data_is_rejected_including_nan_and_cycles(self):
        for value in (float('nan'), float('inf'), {1: 'numeric key'}, (1, 2)):
            output = candidate();output['reading'] = value
            self.assertFalse(validate_candidate(case(), output)['valid'])
        output = candidate();output['reading'] = [];output['reading'].append(output['reading'])
        self.assertFalse(validate_candidate(case(), output)['valid'])

    def test_invalid_operator_pointer_and_minor_reference_are_validation_errors(self):
        for changes in ({'op': 'roughly_equal'}, {'path': '$.amount'}, {'path': '/bad~2key'},
                        {'expected': 50000.0}, {'expected': True}):
            reference = case();reference['reference']['checks'][0].update(changes)
            self.assertFalse(validate_case(reference)['valid'], changes)


    def test_fixture_only_is_optional_but_must_be_a_boolean(self):
        for value in (True, False):
            reference = case();reference['reference']['checks'][2]['fixture_only'] = value
            self.assertTrue(validate_case(reference)['valid'])
        for value in (None, 0, 1, 'true'):
            reference = case();reference['reference']['checks'][2]['fixture_only'] = value
            errors = validate_case(reference)['errors']
            self.assertTrue(any(e['path'].endswith('/fixture_only') and e['code'] == 'type' for e in errors))

    def test_empty_semantic_standards_are_invalid_even_with_hard_checks(self):
        for name in ('facts', 'requirements'):
            reference = case();reference['reference'][name] = []
            result = deterministic_score(reference, candidate())
            self.assertEqual(result['status'], 'fail')
            self.assertTrue(any(e['path'] == '/reference/' + name and e['code'] == 'empty' for e in result['errors']))


class EligibilityTests(unittest.TestCase):
    def approved_metadata_fixture(self):
        reference = case()
        reference.update(split='holdout', provenance={'kind': 'fresh_capture', 'used_for_development': False},
                         review={'status': 'approved', 'author': 'Reviewer A', 'reviewer': 'Reviewer B', 'reviewer_kind': 'human'})
        return reference

    def test_only_independently_reviewed_fresh_undeveloped_holdout_is_eligible(self):
        reference = self.approved_metadata_fixture()
        self.assertTrue(release_eligible(reference))
        changes = [('split', 'development'), ('provenance.kind', 'historical'), ('provenance.kind', 'synthetic'),
                   ('provenance.used_for_development', True), ('review.status', 'candidate'),
                   ('review.reviewer_kind', 'agent'), ('review.reviewer', ' reviewer a '), ('review.reviewer', '')]
        for field, value in changes:
            changed = copy.deepcopy(reference)
            keys = field.split('.');obj = changed if len(keys) == 1 else changed[keys[0]]
            obj[keys[-1]] = value
            self.assertFalse(release_eligible(changed), field)
        reference['group_id'] = ''
        self.assertFalse(release_eligible(reference))


class ScoringTests(unittest.TestCase):
    def test_all_declared_stages_succeed_without_promoting_development_to_release(self):
        reference, output = case(), candidate();before = copy.deepcopy((reference, output))
        result = deterministic_score(reference, output)
        self.assertEqual(result['status'], 'done')
        self.assertFalse(result['release_eligible'])
        self.assertEqual(result['critical_failures'], [])
        self.assertEqual((reference, output), before)

    def test_threshold_and_discount_cannot_swap_even_with_the_same_number_set(self):
        output = candidate();output['reading']['threshold_minor'] = 5000;output['raw_output']['amount_minor'] = 50000
        result = deterministic_score(case(), output)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['critical_failures'], [{'stage': 'reading', 'id': 'threshold'}, {'stage': 'raw_output', 'id': 'amount'}])

    def test_delivered_repair_does_not_hide_raw_failure(self):
        output = candidate();output['raw_output']['amount_minor'] = 4999
        result = deterministic_score(case(), output)
        self.assertEqual(result['stages']['raw_output']['status'], 'fail')
        self.assertEqual(result['stages']['delivered_output']['status'], 'done')
        self.assertEqual(result['status'], 'fail')

    def test_missing_stage_is_not_evaluated_and_cannot_be_overall_done(self):
        output = candidate();output.pop('reading')
        self.assertTrue(validate_candidate(case(), output)['valid'])
        result = deterministic_score(case(), output)
        self.assertEqual(result['status'], 'not_evaluated')
        self.assertEqual(result['stages']['reading']['checks'][0]['status'], 'not_evaluated')
        self.assertEqual(result['stages']['raw_output']['status'], 'done')

    def test_empty_check_stage_cannot_be_assumed_done(self):
        reference = case();reference['reference']['checks'] = []
        result = deterministic_score(reference, candidate())
        self.assertEqual(result['status'], 'not_evaluated')
        self.assertTrue(all(s['reason'] == 'no_checks' for s in result['stages'].values()))


    def test_fixture_only_literal_is_still_enforced_for_fixture_candidates(self):
        reference, output = case(), candidate()
        reference['reference']['checks'][2]['fixture_only'] = True
        output['delivered_output']['condition'] = '消费达到五百元可减五十元'
        result = deterministic_score(reference, output)
        self.assertEqual(result['status'], 'fail')
        self.assertEqual(result['critical_failures'], [{'stage': 'delivered_output', 'id': 'condition'}])
        self.assertEqual(result['stages']['delivered_output']['checks'][0]['error']['code'], 'mismatch')

    def test_recorded_and_live_paraphrases_defer_only_fixture_checks(self):
        for mode in ('recorded', 'live'):
            reference, output = case(), candidate()
            reference['reference']['checks'][2]['fixture_only'] = True
            output['run']['mode'] = mode
            output['delivered_output'] = '消费达到五百元可减五十元'
            before = copy.deepcopy((reference, output))
            result = deterministic_score(reference, output)
            stage = result['stages']['delivered_output']
            self.assertEqual(stage['status'], 'done')
            self.assertEqual(stage['reason'], 'semantic_checks_deferred')
            self.assertEqual(stage['checks'][0]['status'], 'not_evaluated')
            self.assertEqual(stage['checks'][0]['reason'], 'fixture_only')
            self.assertNotIn('actual', stage['checks'][0])
            self.assertEqual(result['status'], 'done')
            self.assertEqual(result['critical_failures'], [])
            self.assertFalse(result['release_eligible'])
            self.assertEqual((reference, output), before)

    def test_deferred_literal_does_not_hide_amount_failure_or_missing_hard_path(self):
        reference = case()
        reference['reference']['checks'].append({'id': 'literal', 'stage': 'raw_output', 'path': '/wording',
            'op': 'contains', 'expected': '优惠', 'critical': True, 'fixture_only': True})
        for actual in ({'amount_minor': 5000}, {'amount_minor': 1}, {}):
            output = candidate();output['run']['mode'] = 'recorded';output['raw_output'] = actual
            result = deterministic_score(reference, output)
            stage = result['stages']['raw_output']
            self.assertEqual(stage['checks'][1]['reason'], 'fixture_only')
            if actual.get('amount_minor') == 5000:
                self.assertEqual(stage['status'], 'done')
                self.assertEqual(stage['reason'], 'semantic_checks_deferred')
            else:
                self.assertEqual(stage['status'], 'fail')
                self.assertEqual(result['critical_failures'], [{'stage': 'raw_output', 'id': 'amount'}])

    def test_deferred_check_cannot_make_a_missing_stage_done(self):
        reference, output = case(), candidate()
        reference['reference']['checks'][2]['fixture_only'] = True
        output['run']['mode'] = 'live';output.pop('delivered_output')
        result = deterministic_score(reference, output)
        stage = result['stages']['delivered_output']
        self.assertEqual(stage['status'], 'not_evaluated')
        self.assertEqual(stage['reason'], 'missing_stage')
        self.assertEqual(stage['checks'][0]['reason'], 'missing_stage')
        self.assertEqual(result['status'], 'not_evaluated')

    def test_false_or_omitted_fixture_flag_preserves_live_literal_checks(self):
        for flag in (False, None):
            reference, output = case(), candidate()
            if flag is not None:
                reference['reference']['checks'][2]['fixture_only'] = flag
            output['run']['mode'] = 'live';output['delivered_output']['condition'] = '消费达到五百元可减五十元'
            result = deterministic_score(reference, output)
            self.assertEqual(result['stages']['delivered_output']['status'], 'fail')
            self.assertEqual(result['status'], 'fail')

    def test_missing_path_fails_even_for_not_contains_and_null_expected(self):
        for op, expected in [('equals', None), ('not_contains', 'unsafe')]:
            result = one_check(op, expected, {}, '/missing')
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(result['error']['code'], 'missing_path')

    def test_null_is_a_present_json_value_and_root_pointer_works(self):
        self.assertEqual(one_check('equals', None, None)['status'], 'done')
        self.assertEqual(one_check('equals', None, {'value': None}, '/value')['status'], 'done')

    def test_json_pointer_decodes_keys_and_array_indices_without_aliasing(self):
        actual = {'a/b': {'~key': [10, {'': 'value'}]}, '01': 'object-key'}
        self.assertEqual(one_check('equals', 'value', actual, '/a~1b/~0key/1/')['status'], 'done')
        self.assertEqual(one_check('equals', 'object-key', actual, '/01')['status'], 'done')
        for path in ('/a~1b/~0key/01', '/a~1b/~0key/-1', '/a~1b/~0key/2'):
            self.assertEqual(one_check('equals', 10, actual, path)['error']['code'], 'missing_path')

    def test_type_strict_nested_equality_prevents_boolean_or_float_amounts(self):
        for value in (True, 1.0, '1'):
            self.assertEqual(one_check('equals', {'amount_minor': 1}, {'amount_minor': value})['status'], 'fail')
        self.assertEqual(one_check('equals', [1, {'ok': True}], [1, {'ok': True}])['status'], 'done')

    def test_unique_uses_deep_json_equality_not_object_order_or_stringification(self):
        repeated = [{'x': [1, 2], 'y': None}, {'y': None, 'x': [1, 2]}]
        self.assertEqual(one_check('unique', True, repeated)['status'], 'fail')
        self.assertEqual(one_check('unique', False, repeated)['status'], 'done')
        self.assertEqual(one_check('unique', True, [1, True, 1.0, '1'])['status'], 'done')
        self.assertEqual(one_check('unique', True, {'x': 1})['error']['code'], 'comparison_type')

    def test_contains_has_explicit_literal_structural_semantics(self):
        for expected, actual in [('满500', '满500减50'), ({'a': [1]}, [{'a': [1]}]), ({'a': [1]}, {'a': [1], 'b': 2})]:
            self.assertEqual(one_check('contains', expected, actual)['status'], 'done')
            self.assertEqual(one_check('not_contains', expected, actual)['status'], 'fail')
        self.assertEqual(one_check('contains', {'a': True}, {'a': 1})['status'], 'fail')
        self.assertEqual(one_check('not_contains', 1, 2)['error']['code'], 'comparison_type')


if __name__ == '__main__':
    unittest.main()
