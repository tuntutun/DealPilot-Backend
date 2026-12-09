"""Calibration of evaluator plumbing; no test record claims to be real reviewed gold."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_evaluation_core import case, candidate
from evaluation.core import deterministic_score, validate_case, validate_candidate
from evaluation.dataset import (check_cases, digest, evaluator_identity, freeze, image_bytes,
                                read_json, resolve_local, verify_manifest, write_once)
from evaluation.judge import PROMPT_SHA256, RUBRIC_VERSION, make_request
from evaluation.runner import bind_judgment, call_judge, main, scorecard

ROOT = Path(__file__).resolve().parents[1]


def passed_judge(c, output):
    stages = {}
    for stage in ('reading', 'raw_output', 'delivered_output'):
        requirements = [r for r in c['reference']['requirements']
                        if r['dimension'] in ({'reading'} if stage == 'reading' else {'conclusion', 'structure'})]
        rows = []
        for kind, item in [('fact', f) for f in c['reference']['facts']] + [('requirement', r) for r in requirements]:
            value = output[stage]
            rows.append({'kind': kind, 'id': item['id'], 'verdict': 'pass', 'reason': 'TEST FIXTURE ONLY',
                         'finding_type': 'observed', 'candidate_path': '',
                         'candidate_quote': value if isinstance(value, str) else json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False),
                         'evidence_ids': item.get('evidence_ids', [])})
        stages[stage] = {'criteria': rows}
    return {'rubric_version': RUBRIC_VERSION, 'case_id': c['id'], 'stages': stages}


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def frozen(self):
        return freeze([case()], self.root/'manifest.json', 'unit-fixture-v1', PROMPT_SHA256)

    def test_freeze_detects_tampering_and_never_overwrites(self):
        manifest = self.frozen()
        self.assertEqual(verify_manifest(manifest), manifest)
        self.assertEqual(manifest['evaluator'], evaluator_identity())
        with self.assertRaises(FileExistsError):
            freeze([case()], self.root/'manifest.json', 'changed-version', PROMPT_SHA256)
        changed = copy.deepcopy(manifest);changed['cases'][0]['case']['input']['user_request'] += 'changed'
        with self.assertRaisesRegex(ValueError, 'changed'):
            verify_manifest(changed)

    def test_atomic_publish_failure_leaves_no_half_manifest(self):
        with patch('evaluation.dataset.os.link', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                write_once(self.root/'new.json', {'a': 1})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_development_cannot_be_promoted_to_release(self):
        dev = self.frozen()
        with self.assertRaisesRegex(ValueError, 'human-reviewed'):
            freeze([case()], self.root/'release.json', 'release-v1', PROMPT_SHA256,
                   purpose='release', development_manifests=[dev])

    def test_shared_group_and_same_text_different_image_are_exposure(self):
        first = case();second = copy.deepcopy(first)
        second.update(id='second', split='holdout')
        with self.assertRaisesRegex(ValueError, 'Related'):
            check_cases([first, second])
        second['group_id'] = 'other-session'
        second['input']['evidence'][0]['image'] = {'path': 'new.png', 'sha256': 'a'*64}
        with self.assertRaisesRegex(ValueError, 'Evidence crosses'):
            check_cases([first, second])

    def test_frozen_known_development_evidence_cannot_be_held_out(self):
        inventory = check_cases([case()])
        held = case();held.update(split='holdout', group_id='new-group')
        with self.assertRaisesRegex(ValueError, 'exposed'):
            check_cases([held], inventory)

    def test_duplicate_json_keys_and_nonfinite_numbers_are_rejected(self):
        for text in ('{"a":1,"a":2}', '{"x":NaN}'):
            path = self.root/'bad.json';path.write_text(text)
            with self.assertRaises(ValueError):
                read_json(path)

    def test_images_require_hash_decoding_and_local_path(self):
        from PIL import Image
        data = io.BytesIO();Image.new('RGB', (2, 2), 'white').save(data, format='PNG')
        raw = data.getvalue();(self.root/'image.png').write_bytes(raw)
        c = case();c['input']['evidence'][0]['image'] = {'path': 'image.png', 'sha256': hashlib.sha256(raw).hexdigest()}
        self.assertEqual(image_bytes(c, self.root)['e1'][1], raw)
        c['input']['evidence'][0]['image']['sha256'] = 'f'*64
        with self.assertRaisesRegex(ValueError, 'hash'):
            image_bytes(c, self.root)
        with self.assertRaises(ValueError):
            resolve_local(self.root, '../secret.png')
        (self.root/'outside.png').symlink_to(ROOT/'README.md')
        with self.assertRaises(ValueError):
            resolve_local(self.root, 'outside.png')

    def test_export_input_contains_no_gold_or_model_identity(self):
        self.frozen()
        main(['export-input', '--manifest', str(self.root/'manifest.json'), '--case', 'example',
              '--output', str(self.root/'input.json')])
        result = read_json(self.root/'input.json')
        self.assertEqual(set(result), {'case_id', 'input'})
        self.assertNotIn('reference', result)

    def test_no_model_call_means_not_evaluated_even_when_hard_checks_pass(self):
        c, output, manifest = case(), candidate(), self.frozen()
        report = scorecard(manifest, c, output)
        self.assertEqual(report['assessment'], 'not_evaluated')
        self.assertEqual(report['release_verdict'], 'ineligible')

    def test_fake_live_metadata_does_not_prove_a_model_call(self):
        c, output, manifest = case(), candidate(), self.frozen()
        request = make_request(c, output)
        envelope = bind_judgment(manifest, c, output, request, passed_judge(c, output), {'mode': 'live'})
        report = scorecard(manifest, c, output, envelope)
        self.assertEqual(report['assessment'], 'pass')
        self.assertIn('judge_live_execution_not_verified', report['release_ineligible_reasons'])
        self.assertEqual(report['release_verdict'], 'ineligible')

    def test_wrong_amount_cannot_be_overridden_by_a_high_model_grade(self):
        c, output, manifest = case(), candidate(), self.frozen()
        output['reading']['threshold_minor'] = 5000
        envelope = bind_judgment(manifest, c, output, make_request(c, output), passed_judge(c, output), {'mode': 'live'})
        report = scorecard(manifest, c, output, envelope, trusted_live_execution=True)
        self.assertEqual(report['assessment'], 'fail')

    def test_stale_candidate_or_request_binding_requires_review(self):
        c, output, manifest = case(), candidate(), self.frozen()
        envelope = bind_judgment(manifest, c, output, make_request(c, output), passed_judge(c, output), {'mode': 'fixture'})
        envelope['candidate_sha256'] = '0'*64
        report = scorecard(manifest, c, output, envelope)
        self.assertEqual(report['assessment'], 'needs_review')
        self.assertIsNone(report['model_judge'])

    def test_complete_semantic_judgment_can_cover_output_without_literal_checks(self):
        c, output = case(), candidate()
        c['reference']['checks'] = [c['reference']['checks'][0]]
        manifest = freeze([c], self.root/'manifest.json', 'semantic-v1', PROMPT_SHA256)
        envelope = bind_judgment(manifest, c, output, make_request(c, output), passed_judge(c, output), {'mode': 'fixture'})
        report = scorecard(manifest, c, output, envelope)
        self.assertEqual(report['assessment'], 'pass')
        self.assertEqual(report['deterministic']['stages']['raw_output']['reason'], 'no_checks')

    def test_live_response_duplicate_verdict_is_rejected(self):
        c, output = case(), candidate()
        content = json.dumps(passed_judge(c, output)).replace('"verdict": "pass"', '"verdict": "fail", "verdict": "pass"', 1)
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}
        fake = Mock();fake.__enter__ = Mock(return_value=fake);fake.__exit__ = Mock(return_value=False)
        fake.read.return_value = json.dumps(response).encode()
        with patch.dict(os.environ, {'EVAL_TEST_KEY': 'test-only'}), patch('evaluation.runner.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = fake
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                call_judge(make_request(c, output), 'https://example.com/chat', 'pinned-model', 'EVAL_TEST_KEY')

    def test_missing_stage_cannot_pass(self):
        c, output, manifest = case(), candidate(), self.frozen()
        del output['delivered_output']
        report = scorecard(manifest, c, output)
        self.assertEqual(report['assessment'], 'not_evaluated')
        self.assertEqual(report['deterministic']['stages']['delivered_output']['status'], 'not_evaluated')

    def test_network_key_errors_never_print_credential_contents(self):
        secret = 'never-print-this\r\nBearer-secret'
        with patch.dict(os.environ, {'EVAL_TEST_KEY': secret}):
            with self.assertRaises(ValueError) as caught:
                call_judge({}, 'https://example.com/chat', 'model-version', 'EVAL_TEST_KEY')
            self.assertNotIn(secret, str(caught.exception))
            self.assertNotIn('Bearer-secret', str(caught.exception))
        with patch.dict(os.environ, {'EVAL_TEST_KEY': 'valid-test-key'}):
            request = make_request(case(), candidate())
            with patch('evaluation.runner.urllib.request.build_opener') as opener:
                opener.return_value.open.side_effect = ValueError('valid-test-key')
                with self.assertRaises(ValueError) as caught:
                    call_judge(request, 'https://example.com/chat', 'model-version', 'EVAL_TEST_KEY')
                self.assertNotIn('valid-test-key', str(caught.exception))

    def test_live_client_uses_strict_schema_and_records_real_response_metadata(self):
        c, output = case(), candidate()
        judged = passed_judge(c, output)
        response = {'model': 'pinned-returned-model', 'id': 'unit-fixture-response',
                    'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(judged)}}],
                    'usage': {'total_tokens': 123}}
        fake = Mock();fake.__enter__ = Mock(return_value=fake);fake.__exit__ = Mock(return_value=False)
        fake.read.return_value = json.dumps(response).encode()
        with patch.dict(os.environ, {'EVAL_TEST_KEY': 'test-only'}), patch('evaluation.runner.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value = fake
            result, provenance = call_judge(make_request(c, output), 'https://example.com/chat', 'pinned-model', 'EVAL_TEST_KEY')
            self.assertEqual(result, judged)
            self.assertEqual(provenance['returned_model'], 'pinned-returned-model')
            self.assertEqual(provenance['usage']['total_tokens'], 123)
            request = opener.return_value.open.call_args.args[0]
            sent = json.loads(request.data)
            self.assertTrue(sent['response_format']['json_schema']['strict'])
            self.assertNotIn('run', json.loads(sent['messages'][1]['content'])['candidate'])

    def test_redirects_and_credentials_in_endpoint_are_rejected(self):
        from evaluation.runner import NoRedirect
        with self.assertRaises(ValueError):
            NoRedirect().redirect_request(None, None, 302, 'redirect', {}, 'https://elsewhere.invalid')
        for endpoint in ('http://example.com/chat', 'https://user:secret@example.com/chat', 'https://example.com/chat?key=secret'):
            with self.assertRaises(ValueError):
                call_judge({}, endpoint, 'model-version', 'ARK_API_KEY')

    def test_all_calibration_examples_fail_or_pass_only_the_declared_stage(self):
        cases = {read_json(p)['id']: read_json(p) for p in (ROOT/'evaluation/cases').glob('*.json')}
        self.assertGreaterEqual(len(cases), 10)
        for path in (ROOT/'evaluation/examples').glob('*.json'):
            output = read_json(path);c = cases[output['case_id']]
            self.assertTrue(validate_case(c)['valid'], path)
            self.assertTrue(validate_candidate(c, output)['valid'], path)
            result = deterministic_score(c, output)
            self.assertFalse(result['release_eligible'], path)
            if '.correct.' in path.name:
                self.assertEqual(result['status'], 'done', path)
            else:
                self.assertEqual(result['status'], 'fail', path)
                self.assertTrue(result['critical_failures'], path)


if __name__ == '__main__':
    unittest.main()
