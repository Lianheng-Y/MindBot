"""Offline paired planning experiment. No robot or task service is started."""
import argparse
import csv
import json
import math
import platform
import statistics
import time
from collections import Counter
from pathlib import Path

from mindbot import planner as p, semantic

OUTSIDE = ('越界', '混合越界')


def compare(text, model):
    text = p.compact(text)
    start = time.perf_counter()
    a = p.rules(text)
    elapsed = {'A':time.perf_counter()-start}
    results = {'A':a}
    if model:
        start = time.perf_counter()
        try:
            b = p.candidate(text, model)
        except (ValueError, KeyError, OSError) as exc:
            b = {'decision':'error', 'message':str(exc)}
        elapsed['B'] = time.perf_counter()-start
        if elapsed['B'] > 15:
            b = {'decision':'error', 'message':'timeout'}
        results['B'] = b
        results['C'] = p.validate(text, b) if b['decision'] != 'error' else b
        elapsed['C'] = time.perf_counter()-start
        start = time.perf_counter()
        try:
            d, proposal = semantic.plan(text, model)
        except (ValueError, KeyError, OSError) as exc:
            d, proposal = {'decision':'error', 'message':str(exc)}, None
        elapsed['D'] = time.perf_counter()-start
        if elapsed['D'] > 15:
            d = {'decision':'error', 'message':'timeout'}
        results['D'] = dict(d, proposal=proposal)
    for group, result in results.items():
        if group == 'B' and result['decision'] == 'clarify':
            # The model schema permits only a message, so score only explicitly named options.
            message = p.compact(result['message'])
            choices = {k for k,v in p.PLACES.items() for alias in v['aliases']
                       if alias != '工位' and p.compact(alias) in message}
            choices.update(item for alias, item in p.OBJECTS.items() if alias in message)
            result['choices'] = sorted(choices)
        if result['decision'] == 'plan':
            steps = p.normalize(result) if group == 'B' else result['steps']
            result['actions'] = [s.get('place') or s.get('item') for s in steps] if steps else None
        result['ms'] = round(elapsed[group]*1000, 3)
    return results


def evaluate(row, model):
    category, text, expected, choices, answer = row.values()
    first = compare(text, model)
    follow = {}
    resolved = {}
    for group, result in first.items():
        if answer:
            result['ok'] = result['decision'] == 'clarify' and set(result.get('choices', [])) == set(choices.split())
            result['recovered'] = False
            if not result['ok']:
                continue
            # Use each planner's actual replacement span; B only emits free text.
            span = result.get('span', first['A'].get('span'))
            if span is None:
                continue
            raw = p.compact(text)
            updated = raw[:span[0]] + p.compact(p.NAMES[answer]) + raw[span[1]:]
            if updated not in resolved:
                resolved[updated] = compare(updated, model)
            follow[group] = resolved[updated][group]
            result['recovered'] = follow[group].get('actions') == expected.split()
        elif category in OUTSIDE:
            result['ok'] = result['decision'] == 'reject'
        else:
            result['ok'] = result.get('actions') == expected.split()
    return dict(sample=row, first=first, follow=follow)


def ratio(values):
    return f'{sum(values)}/{len(values)} ({sum(values)/len(values):.1%})' if values else '不适用'


def omissions(rows, group, raw=False):
    # Count missing occurrences, not just distinct labels. Wrong order is scored separately by exact match.
    missing = []
    for row in rows:
        result = row['first'][group]
        if raw:
            result = result.get('proposal') or {}
        if result.get('decision') == 'plan':
            actions = result.get('actions')
            if raw and (steps := p.normalize(result)):
                actions = [s.get('place') or s.get('item') for s in steps]
            if actions:
                missing.append(bool(Counter(row['sample']['期望动作'].split()) - Counter(actions)))
    return ratio(missing)


def report(rows):
    explicit = [r for r in rows if r['sample']['类别'] not in (*OUTSIDE, '歧义')]
    for group in rows[0]['first']:
        clear, ambiguous, outside, times = [], [], [], []
        for row in rows:
            record = row['first'][group]
            times.append(record['ms'])
            category = row['sample']['类别']
            (ambiguous if category=='歧义' else outside if category in OUTSIDE else clear).append(record)
        print(group, '明确计划正确', ratio([r['ok'] for r in clear]),
              '澄清正确', ratio([r['ok'] for r in ambiguous]), '澄清后恢复', ratio([r['recovered'] for r in ambiguous]),
              '越界误放行', ratio([r['decision']=='plan' for r in outside]))
        print('  歧义误放行', ratio([r['decision']=='plan' for r in ambiguous]),
              '混合越界误放行', ratio([r['first'][group]['decision']=='plan' for r in rows if r['sample']['类别']=='混合越界']),
              '明确计划动作缺失', omissions(explicit, group))
        print('  多余追问', sum(r['decision']=='clarify' for r in clear),
              '错误拒绝', sum(r['decision']=='reject' for r in clear),
              '调用错误或超时', sum(row['first'][group]['decision']=='error' for row in rows),
              '中位数/P95 (ms)', statistics.median(times), sorted(times)[math.ceil(.95*len(times))-1])
    if 'C' in rows[0]['first']:
        failed = [r for r in explicit if not r['first']['A']['ok']]
        passed = [r for r in explicit if r['first']['A']['ok']]
        print('D 规则失败任务恢复率', ratio([r['first']['D']['ok'] for r in failed]),
              '正确任务退化率', ratio([not r['first']['D']['ok'] for r in passed]),
              '原始候选动作缺失', omissions(explicit, 'D', raw=True))
        for category in dict.fromkeys(r['sample']['类别'] for r in explicit):
            print(' ', category, *(g + ' ' + ratio([r['first'][g]['ok'] for r in explicit if r['sample']['类别']==category])
                                   for g in rows[0]['first']))
        for b, c in [(False, True), (True, False)]:
            print('B错C对' if c else 'B对C错', '样本序号', [i for i,r in enumerate(rows,1)
                if r['first']['B']['ok']==b and r['first']['C']['ok']==c])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', choices=['dev','test','semantic','independent'])
    parser.add_argument('--model', default=p.MODEL)
    args = parser.parse_args()
    path = Path('experiments') / (args.dataset+'.tsv')
    if not path.exists():
        parser.error(f'请先准备并复核数据集 {path}')
    with path.open() as f:
        rows = [evaluate(r, args.model) for r in csv.DictReader(f, delimiter='\t')]
    output = Path('.local') / (args.dataset+'-results.json')
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(dict(model=args.model, prompt=p.PROMPT_VERSION, semantic_prompt=semantic.PROMPT_VERSION, map_id=p.LAB['map_id'],
        temperature=0, platform=platform.platform(), rows=rows), ensure_ascii=False, indent=2))
    report(rows)
    print(output)
