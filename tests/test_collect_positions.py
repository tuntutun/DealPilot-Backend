"""Image collection records positions; the text-only result cannot invent them."""
import copy
import json
from pathlib import Path
import unittest
from unittest import mock

import test_mobile_host as fixture
from PIL import Image
from dealpilot_algorithm.roles import schema_for
from mobile_host import (_collection_checklist, _ground_positions, _position_anchors,
                         STRUCTURE_POSITION_RULE)

COLLECTED = ('页面：淘宝商品详情，已加载。\n'
             '优惠明细：中心(575, 655)，矩形[450, 620, 700, 690]\n'
             '商品标题：矩形[440, 330, 1040, 410]\n'
             '底部按钮区：矩形[0, 2200, 1080, 2400]\n'
             '客服入口：位置未知')
SIZE = {'width': 1080, 'height': 2400}


def minimal(schema):
    """Any valid instance of the closed role schemas, for fixtures."""
    if 'anyOf' in schema and schema.get('type') == 'array':
        return []
    kind = schema.get('type')
    kind = kind[0] if isinstance(kind, list) else kind
    if 'enum' in schema:
        return schema['enum'][0]
    if kind == 'object':
        return {key: minimal(child) for key, child in schema.get('properties', {}).items()}
    return {'array': [], 'string': '', 'integer': 0, 'number': 0, 'boolean': False, 'null': None}[kind]


class ChecklistTests(unittest.TestCase):
    def test_collector_is_told_what_to_observe_in_words_not_the_field_contract(self):
        checklist = _collection_checklist(schema_for('page_info', 'CANDIDATES_SCORED'))
        text = json.dumps(checklist, ensure_ascii=False)
        self.assertIn('商品卡片', text)
        self.assertIn('中心(x, y)', checklist['position_format'])
        for name in ('landmarks', 'identity_bounds', 'candidates', 'panel_x', '"x"'):
            self.assertNotIn(name, text)
        detail = json.dumps(_collection_checklist(schema_for('page_info', 'DETAIL_OFFER_ENTRY', 'identity')), ensure_ascii=False)
        self.assertIn('商品标题身份区域', detail)


class GroundingTests(unittest.TestCase):
    def setUp(self):
        self.anchors = _position_anchors(COLLECTED, {'pc_ocr': {'records': [{'text': '全选', 'bounds': [40, 2260, 140, 2320]}]},
                                                     'chosen_candidate': {'x': 333, 'y': 444}})

    def navigator_answer(self):
        schema = schema_for('navigator', 'navigate_once')
        answer = minimal(schema)
        answer['data']['page']['landmarks'] = [{'label': '优惠明细', 'x': 576, 'y': 653},
                                               {'label': '全选', 'x': 90, 'y': 2290},
                                               {'label': '编造的入口', 'x': 333, 'y': 444}]
        answer['data']['action'].update(type='tap', x=333, y=444, target_text='编造的入口')
        return schema, answer

    def test_recorded_positions_stay_and_invented_ones_are_removed(self):
        schema, answer = self.navigator_answer()
        answer, removed = _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual([m['label'] for m in answer['data']['page']['landmarks']], ['优惠明细', '全选'])
        self.assertEqual((answer['data']['action']['x'], answer['data']['action']['y']), (None, None))
        self.assertEqual(removed, ['$.data.page.landmarks[2]', '$.data.action.x/y'])

    def test_a_point_inside_a_recorded_control_is_grounded(self):
        schema, answer = self.navigator_answer()
        answer['data']['action'].update(x=620, y=640)
        answer, _ = _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual((answer['data']['action']['x'], answer['data']['action']['y']), (620, 640))

    def test_a_scroll_gesture_is_not_a_target_position(self):
        schema, answer = self.navigator_answer()
        answer['data']['action'].update(type='swipe', x=540, y=1900, x2=540, y2=900)
        answer, _ = _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual(answer['data']['action']['y2'], 900)

    def test_unrecorded_rectangles_become_empty(self):
        schema = schema_for('page_info', 'DETAIL_OFFER_ENTRY', 'identity')
        answer = minimal(schema)
        answer['data']['identity_bounds'] = [440, 330, 1040, 410]
        _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual(answer['data']['identity_bounds'], [440, 330, 1040, 410])
        answer['data']['identity_bounds'] = [10, 20, 30, 999]
        _, removed = _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual(answer['data']['identity_bounds'], [])
        self.assertEqual(removed, ['$.data.identity_bounds'])

    def test_a_card_without_an_observed_position_is_dropped(self):
        schema = schema_for('page_info', 'CANDIDATES_SCORED')
        answer = minimal(schema)
        card = minimal(schema['properties']['data']['properties']['candidates']['items'])
        answer['data']['candidates'] = [{**card, 'id': 'a', 'x': 575, 'y': 655}, {**card, 'id': 'b', 'x': 700, 'y': 1800}]
        _ground_positions(answer, schema, self.anchors, SIZE)
        self.assertEqual([c['id'] for c in answer['data']['candidates']], ['a'])

    def test_historical_positions_are_not_evidence(self):
        self.assertFalse(any(p == [333, 444] for p in self.anchors['points']))


class EngineTests(unittest.TestCase):
    setUp = fixture.ModelAdapterTests.setUp
    tearDown = fixture.ModelAdapterTests.tearDown

    def test_collect_gets_the_checklist_and_result_positions_are_grounded(self):
        directory = self.store.data_dir / 'tasks' / self.task['id']
        directory.mkdir(parents=True, exist_ok=True)
        image = directory / 'frame.png'
        Image.new('RGB', (1080, 2400), 'white').save(image)
        schema = schema_for('navigator', 'navigate_once')
        answer = minimal(schema)
        answer['data']['page']['landmarks'] = [{'label': '优惠明细', 'x': 575, 'y': 655},
                                               {'label': '编造', 'x': 900, 'y': 1500}]
        requests = []
        replies = [{'ok': True, 'provider': 'doubao', 'model': 'm', 'content': COLLECTED},
                   {'ok': True, 'provider': 'doubao', 'model': 'm', 'content': json.dumps(answer, ensure_ascii=False)}]

        def respond(bridge, method, payload):
            requests.append(copy.deepcopy(payload))
            return replies.pop(0)
        with mock.patch('mobile_host._rpc', side_effect=respond):
            result = self.engine.call('navigator', self.task['id'],
                {'subtask': 'navigate_once', 'input_refs': [], 'image_size': SIZE}, images=[str(image)])
        self.assertEqual(requests[0]['response_mode'], 'collect')
        self.assertIn('collection_checklist', requests[0]['input'])
        self.assertNotIn(STRUCTURE_POSITION_RULE.strip(), requests[0]['instructions'])
        self.assertEqual(requests[1]['response_mode'], 'structure')
        self.assertNotIn('collection_checklist', requests[1]['input'])
        self.assertIn(STRUCTURE_POSITION_RULE.strip(), requests[1]['instructions'])
        self.assertEqual([m['label'] for m in result['data']['page']['landmarks']], ['优惠明细'])
        kinds = [e['kind'] for e in self.store.events(self.task['id'])]
        self.assertIn('POSITION_UNGROUNDED', kinds)

    def test_text_only_requests_are_unchanged(self):
        self.responses = [self.answer]
        self.engine.call('evidence_reviewer', self.task['id'], {'subtask': 'verify_cart_quote', 'input_refs': ['original-frame']})
        self.assertNotIn('collection_checklist', self.requests[0]['input'])
        self.assertNotIn(STRUCTURE_POSITION_RULE.strip(), self.requests[0]['instructions'])


if __name__ == '__main__':
    unittest.main()
