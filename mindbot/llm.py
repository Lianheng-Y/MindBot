"""Model transport only; neither provider can dispatch robot actions."""
import json
import os
from contextvars import ContextVar
from time import monotonic
from urllib.request import Request, urlopen

from pydantic import ValidationError

usage = ContextVar('usage', default=None)


def provider(model):
    name = os.getenv('MINDBOT_PROVIDER', 'ollama' if model else 'rules')
    if name not in ('rules', 'ollama', 'openai'):
        raise ValueError('MINDBOT_PROVIDER 必须是 rules、ollama 或 openai')
    if name != 'rules' and not model.strip():
        raise ValueError('请设置 MINDBOT_MODEL')
    return name


def openai_plan(model, messages, envelope):
    from openai import OpenAI

    if not os.getenv('OPENAI_API_KEY'):
        raise ValueError('未配置 OPENAI_API_KEY')
    try:
        with OpenAI(timeout=15, max_retries=0) as client:
            response = client.responses.parse(model=model, input=messages, text_format=envelope, store=False)
        if response.usage:
            usage.set(response.usage.total_tokens)
        if response.status == 'completed' and response.output_parsed is not None:
            return response.output_parsed.result.model_dump()
    except Exception:
        # Provider exceptions can contain request details. Never persist or echo them.
        raise ValueError('OpenAI 请求或结构化解析失败') from None
    raise ValueError('OpenAI 拒答或输出不完整')


def ollama_plan(model, messages, schema):
    data = {'model': model, 'stream': False, 'format': schema.json_schema(), 'options': {'temperature': 0},
            'messages': messages}
    host = os.getenv('OLLAMA_HOST', '127.0.0.1:11434')
    url = (host if '://' in host else 'http://' + host).rstrip('/') + '/api/chat'
    deadline = monotonic() + 15
    for attempt in range(2):
        req = Request(url, json.dumps(data).encode(), {'Content-Type': 'application/json'})
        with urlopen(req, timeout=max(.01, deadline - monotonic())) as response:
            body = json.load(response)
        if 'eval_count' in body:
            usage.set((usage.get() or 0) + body.get('prompt_eval_count', 0) + body['eval_count'])
        try:
            return schema.validate_json(body['message']['content']).model_dump()
        except ValidationError:
            if attempt:
                raise
            messages.append({'role': 'user', 'content': '格式有误，请严格按给定结构重写一次。'})
