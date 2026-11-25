"""Ark Responses envelope from the official web_search response contract."""


def search_response(text='当前系列', url='https://official.example/current-series', title='官方系列'):
    return {'id': 'resp_fixture', 'status': 'completed', 'output': [
        {'type': 'web_search_call', 'id': 'search_fixture', 'status': 'completed'},
        {'type': 'message', 'role': 'assistant', 'content': [
            {'type': 'output_text', 'text': text, 'annotations': [
                {'type': 'url_citation', 'url': url, 'title': title}]}]}],
        'usage': {'tool_usage': {'web_search': 1}}}
