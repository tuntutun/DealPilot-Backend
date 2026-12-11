"""Connection checks for the app's settings screen, run with the server's Ark key.

Ported from NativeBridge.checkModel / checkSearch: a synthetic picture of the
number 37 must be read through collect -> strict structure, and a web search
must return real citations.
"""

import json
import uuid
from pathlib import Path

from .ark import ModelError


def check_model(ark, data_dir):
    from PIL import Image, ImageDraw, ImageFont
    image = Path(data_dir) / 'checks' / 'doubao-vision-check.png'
    image.parent.mkdir(parents=True, exist_ok=True)
    picture = Image.new('RGB', (240, 120), 'white')
    try:
        font = ImageFont.load_default(size=76)
    except TypeError:  # Pillow < 10.1
        font = ImageFont.load_default()
    ImageDraw.Draw(picture).text((60, 14), '37', fill='black', font=font)
    picture.save(image)
    request = {'task_id': 'connection-check', 'request_id': uuid.uuid4().hex,
               'instructions': '读取测试图片中可见的两位数，不要推测被遮挡的数字。',
               'input': {'purpose': 'vision_and_json_connection_check'},
               'schema': {'type': 'object', 'properties': {'code': {'type': 'integer', 'description': '测试图中实际可见的两位数'}},
                          'required': ['code'], 'additionalProperties': False},
               'images': [str(image)]}
    try:
        collected = ark.call(dict(request, response_mode='collect'))
        request.update(images=[], response_mode='structure', request_id=uuid.uuid4().hex)
        request['input'] = dict(request['input'], collected_observation=collected['content'])
        answer = json.loads(ark.call(request)['content'])
    except ModelError as error:
        return {'ok': False, 'message': error.message}
    if set(answer) != {'code'} or answer.get('code') != 37 or isinstance(answer.get('code'), bool):
        return {'ok': False, 'message': 'HTTP 已返回，但看图或严格结构化输出检查未通过；请检查模型能力'}
    return {'ok': True, 'model': ark.model_name,
            'message': 'HTTP 200；服务端看图采集与严格结构化输出检查通过。真实双平台效果需继续用购物任务验收。'}


def check_search(ark):
    request = {'task_id': 'search-connection-check', 'request_id': uuid.uuid4().hex, 'response_mode': 'collect',
               'web_search': True, 'images': [], 'request_budget_ms': 45000,
               'instructions': '请实际调用 web_search，检索火山方舟官方联网内容插件文档，简要说明文档主题并引用真实来源。',
               'input': {'purpose': 'search_connection_check'}}
    try:
        outer = ark.call(request)['research_response']
    except ModelError as error:
        return {'ok': False, 'message': error.message}
    output = outer.get('output') or []
    calls = [item for item in output if item.get('type') == 'web_search_call']
    if not calls or not all(item.get('status') == 'completed' for item in calls):
        return {'ok': False, 'message': '豆包返回了内容，但实际联网搜索尚未全部完成，检查未通过'}
    sources = {}
    for item in output:
        if item.get('type') != 'message' or item.get('role') != 'assistant':
            continue
        for part in item.get('content') or []:
            if part.get('type') != 'output_text':
                continue
            for note in part.get('annotations') or []:
                url = note.get('url') or ''
                if note.get('type') == 'url_citation' and note.get('title') and url.startswith(('https://', 'http://')):
                    sources.setdefault(url, note['title'])
    if not sources:
        return {'ok': False, 'message': '豆包已调用搜索，但没有可核验的网页引用，检查未通过'}
    return {'ok': True, 'source_count': len(sources),
            'message': '豆包联网搜索通过，已完成实际搜索并返回 %d 条网页引用。' % len(sources)}
