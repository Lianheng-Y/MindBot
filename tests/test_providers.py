import json

import httpx
import openai
import pytest

from mindbot import llm
from mindbot.robot import Demo
from mindbot.tasks import Tasks


def test_provider_selection(monkeypatch):
    monkeypatch.delenv('MINDBOT_PROVIDER', raising=False)
    assert llm.provider('') == 'rules'
    assert llm.provider('local') == 'ollama'
    monkeypatch.setenv('MINDBOT_PROVIDER', 'rules')
    assert llm.provider('local') == 'rules'
    monkeypatch.setenv('MINDBOT_PROVIDER', 'openai')
    with pytest.raises(ValueError):
        llm.provider('')


@pytest.mark.parametrize('mode,status', [('valid','pending'), ('wrong','rejected'), ('missing','failed'),
    ('refusal','failed'), ('invalid','failed'), ('incomplete','failed'), ('timeout','failed')])
def test_openai_transport_and_safety(monkeypatch, mode, status):
    requests = []
    def handle(request):
        requests.append(json.loads(request.content))
        if mode == 'timeout':
            raise httpx.ReadTimeout('sensitive-info')
        step = {'op':'go', 'place':'会议桌' if mode == 'wrong' else '门口'}
        if mode == 'invalid':
            step['x'] = 1
        text = json.dumps({'result':{'decision':'plan', 'steps':[step]}})
        content = {'type':'output_text', 'text':text, 'annotations':[]}
        if mode == 'refusal':
            content = {'type':'refusal', 'refusal':'sensitive-info'}
        return httpx.Response(200, json={
            'object':'response', 'id':'resp_test', 'status':'incomplete' if mode == 'incomplete' else 'completed',
            'output':[{'id':'msg_test', 'type':'message', 'role':'assistant', 'status':'completed', 'content':[content]}],
            'usage':{'input_tokens':20, 'output_tokens':10, 'total_tokens':30}})

    original = openai.OpenAI
    monkeypatch.setattr(openai, 'OpenAI', lambda **kw: original(
        http_client=httpx.Client(transport=httpx.MockTransport(handle)), **kw))
    monkeypatch.setenv('MINDBOT_PROVIDER', 'openai')
    monkeypatch.setenv('OPENAI_API_KEY', '' if mode == 'missing' else 'sensitive-info')
    tasks = Tasks(':memory:', Demo(), 'test-model')
    try:
        assert tasks.create('去二楼拿书')['status'] == 'rejected'
        assert tasks.create('去门口')['status'] == 'planning'
        tasks.planning_worker.join(5)
        task = tasks.get(2)
        assert task['status'] == status and not hasattr(tasks, 'worker')
        assert 'sensitive-info' not in ''.join(tasks.db.iterdump())
        assert len(requests) == (0 if mode == 'missing' else 1)
        assert task['model_ms'] >= 0
        if mode in ('refusal', 'incomplete'):
            assert task['tokens'] == 30
        if mode == 'valid':
            request = requests[0]
            assert request['store'] is False and request['model'] == 'test-model'
            assert request['input'][-1]['content'] == '去门口'
            fmt = request['text']['format']
            assert fmt['type'] == 'json_schema' and fmt['strict']
            assert fmt['schema']['required'] == ['result'] and not fmt['schema']['additionalProperties']
            assert task['tokens'] == 30 and task['steps'][0]['target'] == 'door'
        else:
            assert not task['steps']
    finally:
        tasks.db.close()
