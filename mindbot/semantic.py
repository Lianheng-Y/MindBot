"""Offline planning experiment. Never dispatch a model proposal to the robot."""
import re

from . import planner as p

PROMPT_VERSION = 'semantic-2'
SYSTEM = p.SYSTEM + (
    '理解口语：跑一趟是前往，瞅瞅是查看，完事儿表示接下来。两个地点都检查时，每到一处立即查看一次。'
    '“同样的东西”只指本句前文唯一的物品类别。有多个可能时追问。水瓶和矿泉水瓶都是 bottle。'
    '没有要求共同查看时，只在提到物品的地点查看。每次到达最多查看一次，门口和基地不能查看。不得跳过不支持的要求执行剩余部分。')
EXAMPLES = [
    ('去会议桌和A工位，两处都找瓶子', '{"decision":"plan","steps":[{"op":"go","place":"会议桌"},'
     '{"op":"inspect","item":"bottle"},{"op":"go","place":"A工位"},{"op":"inspect","item":"bottle"}]}'),
    ('在B工位瞅瞅杯子，完事儿去会议桌也看同样的东西', '{"decision":"plan","steps":[{"op":"go","place":"B工位"},'
     '{"op":"inspect","item":"cup"},{"op":"go","place":"会议桌"},{"op":"inspect","item":"cup"}]}'),
] + p.EXAMPLES
BOTH = re.compile('(?:两个地方|两处)?都')
SAME = re.compile('同样的(?:东西|物品)')
SPOKEN = re.compile('跑一趟(?=' + '|'.join(map(re.escape, p.ALIASES)) + ')|也(?=' + p.INSPECT.pattern + ')')


def validate_steps(steps):
    # candidate() enforces the strict schema; normalize() rejects non-unique aliases.
    if not steps:
        return p.reject('模型未给出计划，或计划中的地点未知、不唯一。')
    for i, step in enumerate(steps):
        if step['op'] == 'inspect':
            if not i or steps[i-1]['op'] != 'go' or not p.PLACES[steps[i-1]['place']]['view']:
                return p.reject('查看必须紧跟一次前往可查看地点的导航。')


def validate_intent(text, matches, steps):
    # Never discard an unknown clause just because the proposed actions are legal.
    rest = p.TOKENS.sub(' ', SPOKEN.sub(' ', text))
    for pattern in (BOTH, SAME, p.FILLER):
        rest = pattern.sub(' ', rest)
    if rest.strip():
        return p.reject('存在无法核实的地点或操作，请重新描述整个任务。')
    if ref := p.reference(text):
        return p.clarify('指的是哪个地点？', list(p.PLACES), ref.span())
    if not matches and not p.INSPECT.search(text):
        return p.clarify('请选择要前往的地点。', list(p.PLACES))
    if not matches or matches[0].group() in p.OBJECTS:
        return p.clarify('在哪里查看？', [k for k, v in p.PLACES.items() if v['view']])

    places = []
    inspections = {}  # keyed by visit number, not place: a route may revisit a desk
    for i, (match, items, start, end) in enumerate(p.clauses(text, matches)):
        if problem := p.check_place(match):
            return problem
        place = p.ALIASES[match.group()][0]
        places.append(place)
        same = list(SAME.finditer(text, start, end))
        both = list(BOTH.finditer(text, start, end))
        if same:
            known = set(inspections.values())
            if (len(same) != 1 or items or len(known) != 1 or
                    not p.INSPECT.search(text, match.end(), same[0].start())):
                return p.reject('无法唯一确定指代的物品，请逐处说明。')
            items = list(known)
        if both:
            if (len(both) != 1 or i != 1 or inspections or same or len(items) != 1 or
                    both[0].start() < match.end() or not p.INSPECT.search(text, both[0].end(), end)):
                return p.reject('无法确定共同查看的范围，请逐处说明。')
            inspections[0] = items[0]
        elif i and items and text[match.start()-1] in '和跟、':
            return p.reject('并列地点的查看范围不明确，请逐处说明或明确说两处都查看。')
        if problem := p.check_inspection(text, match, place, items, start, end):
            return problem
        if items:
            inspections[i] = items[0]

    if problem := validate_steps(steps):
        return problem
    visits = [j for j, s in enumerate(steps) if s['op'] == 'go']
    if [steps[j]['place'] for j in visits] != places:
        return p.reject('模型遗漏、增加或调换了地点。')
    for i, j in enumerate(visits):
        item = steps[j+1].get('item') if j+1 < len(steps) else None
        if item != inspections.get(i):
            return p.reject('模型改变了查看地点、物品或次数。')


def plan(text, model):
    text = p.compact(text)
    # Preserve original offsets for clarification, and send the unmodified wording to the model.
    checked = text.replace('瞅', '看').replace('完事儿', '然后，').replace('完事', '然后')
    matches = p.targets(checked)
    if problem := p.check_boundary(checked) or p.check_sequence(checked, matches):
        return problem, None
    raw = p.candidate(text, model, system=SYSTEM, examples=EXAMPLES)
    steps = p.normalize(raw) if raw['decision'] == 'plan' else None
    if problem := validate_intent(checked, matches, steps):
        return problem, raw
    return {'decision': 'plan', 'steps': steps}, raw
