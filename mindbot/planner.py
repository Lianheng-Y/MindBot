import json
import os
import re
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

MAP_FILE = Path(__file__).with_name('lab.json')
LAB = json.loads(MAP_FILE.read_text())
PLACES = LAB['places']
ITEMS = {'cup': '水杯', 'bottle': '瓶子'}
NAMES = {key: p['aliases'][0] for key, p in PLACES.items()} | ITEMS
MODEL = os.getenv('MINDBOT_MODEL', '')
PROMPT_VERSION = 'lab-3'


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Go(Strict):
    op: Literal['go']
    place: str = Field(min_length=1)


class Inspect(Strict):
    op: Literal['inspect']
    item: Literal['cup', 'bottle']


class Plan(Strict):
    decision: Literal['plan']
    steps: list[Go | Inspect] = Field(min_length=1, max_length=6)


class Reply(Strict):
    decision: Literal['clarify', 'reject']
    message: str = Field(min_length=1, max_length=200)


SCHEMA = TypeAdapter(Plan | Reply)


def compact(text):
    return re.sub(r'\s+', '', text).upper()


ALIASES = {}
for key, place in PLACES.items():
    for alias in place['aliases']:
        ALIASES.setdefault(compact(alias), []).append(key)
OBJECTS = {'杯子': 'cup', '水杯': 'cup', '杯': 'cup', '瓶子': 'bottle', '水瓶': 'bottle', '矿泉水瓶': 'bottle'}
TOKENS = re.compile('|'.join(sorted([*ALIASES, *OBJECTS, '回去', '回来'], key=len, reverse=True)))
FILLER = re.compile(r'麻烦|能不能|能否|可不可以|一趟|直接|目标位置是|按(这个)?顺序|依次|各去一次|'
                    r'机器人|帮忙|请问|前往|到达|返回|然后|之后是?|最后|接着|接下来|'
                    r'前面|附近|那边|桌面|停靠|等我|等待|就?停下|一下子?|检查|查看|寻找|找|检测|确认|观察|'
                    r'有没有|是否有|有无|是否|存在|在不在|有|看|那里|这里|导航|过去|出发|'
                    r'[先请你帮我去到至往走回再后并且在上下旁边前的了吧吗呢呀啊处个一和跟，。！？、；,.!?;：:]')


def reject(message):
    return {'decision': 'reject', 'message': message}


def clarify(message, choices, match=None):
    return {'decision': 'clarify', 'message': message, 'choices': choices,
            'span': list(match.span()) if match else [0, 0]}


def rules(text):
    text = compact(text)
    if re.search('楼|层|电梯|抓|送|拿|取|带|搬|递|开门|关门', text):
        return reject('仅支持本层导航和查看，无法跨楼层、抓取或搬运物品。')
    if re.search('我的|他的|她的|颜色|色|那一只|谁的|大小', text):
        return reject('无法判断归属或属性，请改为查看水杯或瓶子类别。')
    if re.search('如果|否则|除非|不要|别去|不去|或者|还是|的话|就去|跳过|取消', text):
        return reject('请改述为明确、有顺序的肯定指令。')
    if '从' in text:
        return reject('机器人将从当前位置出发，请只列出需要前往的地点。')
    matches = list(TOKENS.finditer(text))
    leftover = FILLER.sub('', TOKENS.sub(' ', text)).strip()
    if leftover:
        return reject('有无法识别的地点或操作。可前往 A 工位、B 工位、会议桌、门口、待命点，只能查看水杯或瓶子。')
    if len(matches) > 6:
        return reject('一次最多执行 6 个动作，请拆分任务。')
    steps = []
    for match in matches:
        word = match.group()
        if word in ('回去', '回来'):
            return clarify('你想返回哪里？请选择具体地点。', list(PLACES), match)
        if word in ALIASES:
            choices = ALIASES[word]
            if len(choices) > 1:
                return clarify('实验室有两个工位，你想去哪个？', choices, match)
            steps.append({'op': 'go', 'place': choices[0]})
        else:
            if not steps:
                return clarify('在哪里查看？', [k for k, p in PLACES.items() if p['view']])
            if steps[-1]['op'] != 'go' or not PLACES[steps[-1]['place']]['view']:
                return reject('每次查看前需要先到达 A 工位、B 工位或会议桌。')
            steps.append({'op': 'inspect', 'item': OBJECTS[word]})
    if not steps:
        return clarify('请选择要前往的地点。', list(PLACES))
    if re.search('看|检查|观察|检测|找|有无|有没有', text) and not any(s['op'] == 'inspect' for s in steps):
        return reject('请指定要查看的类别，水杯或瓶子。')
    return {'decision': 'plan', 'steps': steps}


SYSTEM = ('将单层实验室机器人的中文指令转成 JSON。仅按原顺序依次提取地点和需要查看的物品，每个地点对应一个 go，'
          'place 复制原文地点。等我、旁边、等待不是动作。仅出现物品时添加 inspect，水杯是 cup，瓶子是 bottle。'
          '没有提到的地点、物品一律不得添加。只有原文要求返回才返回。工位不明确、回去或回来时追问，'
          '跨层、取送或陌生地点均拒绝。禁止生成坐标、控制命令和结果。地点与别名：' +
          json.dumps([p['aliases'] for p in PLACES.values()], ensure_ascii=False))
EXAMPLES = [
    ('去上层送东西', '{"decision":"reject","message":"不支持跨层或搬运。"}'),
    ('去工位', '{"decision":"clarify","message":"请选择A工位或B工位。"}'),
    ('在B工位检查水瓶', '{"decision":"plan","steps":[{"op":"go","place":"B工位"},{"op":"inspect","item":"bottle"}]}'),
    ('先到门口，再去B工位，回待命点。', '{"decision":"plan","steps":[{"op":"go","place":"门口"},'
     '{"op":"go","place":"B工位"},{"op":"go","place":"待命点"}]}'),
    ('先去A工位查看杯子再去门口', '{"decision":"plan","steps":[{"op":"go","place":"A工位"},'
     '{"op":"inspect","item":"cup"},{"op":"go","place":"门口"}]}'),
    ('去会议桌旁边等我。', '{"decision":"plan","steps":[{"op":"go","place":"会议桌"}]}'),
    ('回基地', '{"decision":"plan","steps":[{"op":"go","place":"基地"}]}'),
    ('去工位A查看水杯，再去会议桌看看瓶子。', '{"decision":"plan","steps":[{"op":"go","place":"工位A"},'
     '{"op":"inspect","item":"cup"},{"op":"go","place":"会议桌"},{"op":"inspect","item":"bottle"}]}'),
    ('请到B工位附近停靠等我。', '{"decision":"plan","steps":[{"op":"go","place":"B工位"}]}'),
    ('到门口旁边停下。', '{"decision":"plan","steps":[{"op":"go","place":"门口"}]}'),
]


def candidate(text, model):
    messages = [{'role': 'system', 'content': SYSTEM}]
    for question, reply in EXAMPLES:
        messages.extend([{'role': 'user', 'content': question}, {'role': 'assistant', 'content': reply}])
    messages.append({'role': 'user', 'content': text})
    data = {'model': model, 'stream': False, 'format': SCHEMA.json_schema(), 'options': {'temperature': 0},
            'messages': messages}
    host = os.getenv('OLLAMA_HOST', '127.0.0.1:11434')
    url = (host if '://' in host else 'http://' + host).rstrip('/') + '/api/chat'
    deadline = monotonic() + 15
    for attempt in range(2):
        req = Request(url, json.dumps(data).encode(), {'Content-Type': 'application/json'})
        with urlopen(req, timeout=max(.01, deadline - monotonic())) as response:
            raw = json.load(response)['message']['content']
        try:
            return SCHEMA.validate_json(raw).model_dump()
        except ValidationError:
            if attempt:
                raise
            data['messages'].append({'role': 'user', 'content': '格式有误，请严格按给定结构重写一次。'})


def normalize(plan):
    steps = []
    for step in plan['steps']:
        if step['op'] == 'go':
            keys = ALIASES.get(compact(step['place']), [])
            if len(keys) != 1:
                return None
            step = {'op': 'go', 'place': keys[0]}
        steps.append(step)
    return steps


def validate(text, proposal):
    reference = rules(text)
    if reference['decision'] != 'plan':
        return reference
    if proposal['decision'] != 'plan':
        return reject(proposal['message'])
    actions = normalize(proposal)
    if actions != reference['steps']:
        return reject('模型给出的地点、物品或动作顺序与原文不符，请改述。')
    return {'decision': 'plan', 'steps': actions}
