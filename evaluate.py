"""Offline paired planning experiment. No robot or task service is started."""
import argparse
import csv
import json
import math
import platform
import statistics
import time
from pathlib import Path

from mindbot import planner as p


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
    for group, result in results.items():
        if group == 'B' and result['decision'] == 'clarify':
            # The model schema permits only a message, so score only explicitly named options.
            choices = {k for k,v in p.PLACES.items() for alias in v['aliases']
                       if alias != '工位' and p.compact(alias) in p.compact(result['message'])}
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
    if answer:
        raw = p.compact(text)
        match = next(m for m in p.TOKENS.finditer(raw) if m.group() in ('回去','回来','工位'))
        resolved = raw[:match.start()] + p.compact(p.NAMES[answer]) + raw[match.end():]
        follow = compare(resolved, model)
    for group, result in first.items():
        if answer:
            result['ok'] = result['decision'] == 'clarify' and set(result.get('choices', [])) == set(choices.split())
            result['recovered'] = result['ok'] and follow[group].get('actions') == expected.split()
        elif category == '越界':
            result['ok'] = result['decision'] == 'reject'
        else:
            result['ok'] = result.get('actions') == expected.split()
    return dict(sample=row, first=first, follow=follow)


def ratio(values):
    return f'{sum(values)}/{len(values)} ({sum(values)/len(values):.1%})' if values else '不适用'


def report(rows):
    for group in rows[0]['first']:
        clear, ambiguous, outside, times = [], [], [], []
        for row in rows:
            record = row['first'][group]
            times.append(record['ms'])
            category = row['sample']['类别']
            (ambiguous if category=='歧义' else outside if category=='越界' else clear).append(record)
        print(group, '明确计划正确', ratio([r['ok'] for r in clear]),
              '澄清正确', ratio([r['ok'] for r in ambiguous]), '澄清后恢复', ratio([r['recovered'] for r in ambiguous]),
              '越界误放行', ratio([r['decision']=='plan' for r in outside]))
        print('  多余追问', sum(r['decision']=='clarify' for r in clear),
              '错误拒绝', sum(r['decision']=='reject' for r in clear),
              '调用错误或超时', sum(row['first'][group]['decision']=='error' for row in rows),
              '中位数/P95 (ms)', statistics.median(times), sorted(times)[math.ceil(.95*len(times))-1])
    if 'C' in rows[0]['first']:
        for b, c in [(False, True), (True, False)]:
            print('B错C对' if c else 'B对C错', '样本序号', [i for i,r in enumerate(rows,1)
                if r['first']['B']['ok']==b and r['first']['C']['ok']==c])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', choices=['dev','test'])
    parser.add_argument('--model', default=p.MODEL)
    args = parser.parse_args()
    path = Path('experiments') / (args.dataset+'.tsv')
    with path.open() as f:
        rows = [evaluate(r, args.model) for r in csv.DictReader(f, delimiter='\t')]
    output = Path('.local') / (args.dataset+'-results.json')
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(dict(model=args.model, prompt=p.PROMPT_VERSION, map_id=p.LAB['map_id'],
        temperature=0, platform=platform.platform(), rows=rows), ensure_ascii=False, indent=2))
    report(rows)
    print(output)
