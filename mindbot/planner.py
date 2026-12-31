import json
import os
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from . import llm

SCENE = os.getenv('MINDBOT_SCENE', 'lab')
if SCENE not in ('lab', 'office'):
    raise ValueError('MINDBOT_SCENE 必须是 lab 或 office')
MAP_FILE = Path(__file__).with_name(SCENE + '.json')
LAB = json.loads(MAP_FILE.read_text())
PLACES = LAB['places']
ITEMS = {'cup': '水杯', 'bottle': '瓶子'}
NAMES = {key: p['aliases'][0] for key, p in PLACES.items()} | ITEMS
MODEL = os.getenv('MINDBOT_MODEL', '')
PROMPT_VERSION = 'indoor-4'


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


class Envelope(Strict):
    result: Plan | Reply


SCHEMA = TypeAdapter(Plan | Reply)


def compact(text):
    return re.sub(r'\s+', '', text).upper()


ALIASES = {}
for key, place in PLACES.items():
    for alias in place['aliases']:
        ALIASES.setdefault(compact(alias), []).append(key)
OBJECTS = {'杯子': 'cup', '水杯': 'cup', '杯': 'cup', '瓶子': 'bottle', '水瓶': 'bottle', '矿泉水瓶': 'bottle'}
TOKENS = re.compile('|'.join(sorted([*ALIASES, *OBJECTS, '回去', '回来'], key=len, reverse=True)))
INSPECT = re.compile(r'(?:查看|看|检查|观察|检测|寻找|找|确认|有无|有没有|是否有)(?:一下子?)?')
WAIT = re.compile('等我|等待')
SEPARATOR = re.compile(r'(?:[，。；,;]|再|然后|之后|接着|接下来|最后)')
REFERENCE = re.compile('刚才那个地方|刚才那里|那边|那里')
PREFIX = re.compile(SEPARATOR.pattern + r'(?:请|帮我|去)*(?:' + INSPECT.pattern + r')+$')
FILLER = re.compile(r'麻烦|能不能|能否|可不可以|一趟|直接|目标位置是|按(这个)?顺序|依次|各去一次|'
                    r'机器人|帮忙|请问|前往|到达|返回|然后|之后是?|最后|接着|接下来|'
                    r'前面|附近|那边|桌面|停靠|等我|等待|就?停下|一下子?|检查|查看|寻找|找|检测|确认|观察|'
                    r'有没有|是否有|有无|是否|存在|在不在|有|看|那里|这里|导航|过去|出发|'
                    r'[先请你帮我去到至往走回再后并且在上下旁边前的了吧吗呢呀啊处个一和跟，。！？、；,.!?;：:]')


def reject(message):
    return {'decision': 'reject', 'message': message}


def clarify(message, choices, span=(0, 0)):
    return {'decision': 'clarify', 'message': message, 'choices': choices,
            'span': list(span)}


def clauses(text, matches):
    # “门口看一下，再去A工位” and “门口，再检查A工位” bind the verb to different places.
    start = 0
    place = None
    items = []
    for i, match in enumerate(matches):
        if match.group() in OBJECTS:
            items.append(OBJECTS[match.group()])
            continue
        if place:
            prefix = PREFIX.search(text, matches[i-1].end(), match.start())
            end = prefix.start() if prefix else match.start()
            yield place, items, start, end
            start, items = end, []
        place = match
    if place:
        yield place, items, start, len(text)


def check_boundary(text):
    if re.search('楼|层|电梯|抓|送|拿|取|带|搬|递|开门|关门', text):
        return reject('仅支持本层导航和查看，无法跨楼层、抓取或搬运物品。')
    if re.search('我的|他的|她的|颜色|色|那一只|谁的|大小', text):
        return reject('无法判断归属或属性，请改为查看水杯或瓶子类别。')
    if re.search('如果|否则|除非|不要|别去|不去|或者|还是|的话|就去|跳过|取消', text):
        return reject('请改述为明确、有顺序的肯定指令。')
    if '从' in text:
        return reject('机器人将从当前位置出发，请只列出需要前往的地点。')


def targets(text):
    # An explicit destination immediately following 回去/回来 is a single go action.
    return [m for m in TOKENS.finditer(text)
            if m.group() not in ('回去', '回来') or not text.startswith(tuple(ALIASES), m.end())]


def reference(text):
    # “会议桌那边” is already grounded; “再去那边” is not.
    return next((m for m in REFERENCE.finditer(text) if not (
        m.group() in ('那边', '那里') and text[:m.start()].endswith(tuple(ALIASES)))), None)


def check_sequence(text, matches):
    if len(matches) > 6:
        return reject('一次最多执行 6 个动作，请拆分任务。')
    wait = WAIT.search(text)
    if wait and (TOKENS.search(text, wait.end()) or INSPECT.search(text, wait.end())):
        return reject('暂不支持中途等待，请把等待前后的任务分开发送。')


def check_place(match):
    word = match.group()
    if word in ('回去', '回来'):
        return clarify('你想返回哪里？请选择具体地点。', list(PLACES), match.span())
    choices = ALIASES[word]
    if len(choices) > 1:
        return clarify('你想去哪个工位？', choices, match.span())


def check_inspection(text, match, place, items, start, end):
    verbs = list(INSPECT.finditer(text, start, end))
    if not items and not verbs:
        return
    if not PLACES[place]['view']:
        return reject(f'{NAMES[place]}不支持查看，请选择带观察点的地点。')
    if len(items) > 1 or (len(verbs) > 1 and SEPARATOR.search(text, verbs[0].end(), verbs[-1].start())):
        return reject('每次到达只能查看一次，请拆分任务。')
    if not items:
        pos = max(match.end(), verbs[-1].end())
        return clarify(f'在 {NAMES[place]} 要查看什么？', list(ITEMS), (pos, pos))


# Branches are compiled only from complete, closed templates. Never interpret a
# partially matched conditional as a linear plan.
SITE = '|'.join(map(re.escape, [*ALIASES, *LAB['regions']]))
ITEM = '|'.join(OBJECTS)
SITES = rf'(?:{SITE})(?:[、和](?:{SITE}))*'
PATROL = re.compile(rf'(巡检|检查)({SITES})(所有工位)?(?:的|有没有|有无)?({ITEM})')
SEARCH = re.compile(rf'依次在?({SITES})(?:搜索|寻找|找)({ITEM})')
REGION_SEARCH = re.compile(
    rf'在({SITE})(?:搜索|寻找|找)(?:一下)?({ITEM})(?:，?先从({SITE})开始)?'
    rf'(?:，?如果(办公区)?都没找到，?就去({SITE})看看)?(?:，?找到之后就不用继续搜索了)?')
FALLBACK = re.compile(rf'先去({SITE})找({ITEM})，?如果没(?:有)?找到，?就去({SITE})找({ITEM})?')
RETURN = re.compile('，?(?:最后|然后|再)?(?:返回|回到|回)(?:待命点|基地)$')


def mission(text):
    text = re.sub('^(?:请)?(?:帮我)?', '', text).replace(',', '，').removesuffix('。')
    report = re.search(rf'，告诉我在哪里看到了({ITEM})$', text)
    if report:
        text = text[:report.start()]
    home = RETURN.search(text)
    if home:
        text = text[:home.start()]
    kind = 'search'
    if match := PATROL.fullmatch(text):
        verb, sites, all_desks, item = match.groups()
        if verb == '检查' and sites in ALIASES and not all_desks:
            return None  # ordinary inspection, including clarification
        if all_desks and sites != '办公区':
            return reject('请明确巡检范围。')
        kind = 'patrol'
        names = re.split('[、和]', sites)
    elif match := SEARCH.fullmatch(text):
        names, item = re.split('[、和]', match[1]), match[2]
    elif match := REGION_SEARCH.fullmatch(text):
        region, item, first, scope, extra = match.groups()
        if region not in LAB['regions'] and not first and not extra:
            return None
        if region not in LAB['regions'] or (scope and scope != region):
            return reject('请明确搜索区域。')
        names = [region]
        if first and ALIASES.get(first) != [LAB['regions'][region][0]]:
            return reject('区域搜索只支持按地图顺序查看。')
        if extra:
            names.append(extra)
    elif match := FALLBACK.fullmatch(text):
        start, item, end, other = match.groups()
        if other and OBJECTS[item] != OBJECTS[other]:
            return reject('一次搜索只能指定一类物品。')
        names = [start, end]
    else:
        return None
    if report and OBJECTS[report[1]] != OBJECTS[item]:
        return reject('报告物品与查看物品不一致。')
    places = []
    for name in names:
        if name in LAB['regions']:
            places.extend(LAB['regions'][name])
        elif len(ALIASES[name]) == 1:
            places.extend(ALIASES[name])
        else:
            return reject('请明确每一个观察点。')
    if not 1 <= len(places) <= 5 or len(set(places)) != len(places) or not all(PLACES[p]['view'] for p in places):
        return reject('请指定 1 到 5 个不重复、支持查看的观察点。')
    steps = []
    for place in places:
        steps.extend([{'op': 'go', 'place': place}, {'op': 'inspect', 'item': OBJECTS[item]}])
    if home:
        steps.append({'op': 'go', 'place': 'home'})
    return dict(decision='plan', kind=kind, return_home=bool(home), steps=steps)


def rules(text):
    text = compact(text)
    if result := mission(text):
        return result
    if problem := check_boundary(text):
        return problem
    leftover = FILLER.sub('', TOKENS.sub(' ', REFERENCE.sub(' ', text))).strip()
    if leftover:
        return reject('有无法识别的地点或操作。请使用地图上的地点，只能查看水杯或瓶子。')
    matches = targets(text)
    if ref := reference(text):
        return clarify('指的是哪个地点？', list(PLACES), ref.span())
    if problem := check_sequence(text, matches):
        return problem
    if matches and matches[0].group() in OBJECTS:
        return clarify('在哪里查看？', [k for k, p in PLACES.items() if p['view']])
    steps = []
    for match, items, start, end in clauses(text, matches):
        if problem := check_place(match):
            return problem
        place = ALIASES[match.group()][0]
        if items and steps and text[match.start()-1] in '和跟、':
            return reject('并列地点的查看范围不明确，请逐处说明或使用巡检。')
        steps.append({'op': 'go', 'place': place})
        if problem := check_inspection(text, match, place, items, start, end):
            return problem
        if items:
            steps.append({'op': 'inspect', 'item': items[0]})
    if not steps:
        return clarify('请选择要前往的地点。', list(PLACES))
    return {'decision': 'plan', 'steps': steps}


SYSTEM = ('将单层室内机器人的中文指令转成 JSON。仅按原顺序依次提取地点和需要查看的物品，每个地点对应一个 go，'
          'place 复制原文地点。等我、旁边、等待不是动作。仅出现物品时添加 inspect，水杯是 cup，瓶子是 bottle。'
          '没有提到的地点、物品一律不得添加。只有原文要求返回才返回。工位不明确、回去或回来时追问，'
          '跨层、取送或陌生地点均拒绝。禁止生成坐标、控制命令和结果。地点与别名：' +
          json.dumps([p['aliases'] for p in PLACES.values()], ensure_ascii=False))
EXAMPLES = [
    ('去上层送东西', '{"decision":"reject","message":"不支持跨层或搬运。"}'),
    ('去工位', '{"decision":"clarify","message":"请选择具体工位。"}'),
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


def candidate(text, model, *, system=SYSTEM, examples=EXAMPLES):
    messages = [{'role': 'system', 'content': system}]
    for question, reply in examples:
        messages.extend([{'role': 'user', 'content': question}, {'role': 'assistant', 'content': reply}])
    messages.append({'role': 'user', 'content': text})
    llm.usage.set(None)
    provider = llm.provider(model)
    if provider == 'openai':
        messages[0]['content'] += '将完整回答放在 result 字段中。'
        for message in messages:
            if message['role'] == 'assistant':
                message['content'] = '{"result":' + message['content'] + '}'
        return llm.openai_plan(model, messages, Envelope)
    if provider == 'ollama':
        return llm.ollama_plan(model, messages, SCHEMA)
    raise ValueError('规则模式不能调用模型')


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
    if 'kind' in reference:
        return reject('线性模型计划不能代替带执行策略的任务。')
    if proposal['decision'] != 'plan':
        return reject(proposal['message'])
    actions = normalize(proposal)
    if actions != reference['steps']:
        return reject('模型给出的地点、物品或动作顺序与原文不符，请改述。')
    return {'decision': 'plan', 'steps': actions}
