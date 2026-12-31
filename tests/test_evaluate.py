import csv
from pathlib import Path

import pytest

import evaluate
from mindbot import planner
from mindbot.tasks import Tasks


@pytest.mark.parametrize('text,decision', [('去工位', 'clarify'), ('去二楼拿书', 'reject'), ('去门口', 'error')])
def test_system_offline(monkeypatch, text, decision):
    calls = []

    def offline(text, model, **kw):
        if not kw:
            calls.append(text)
        raise TimeoutError('model offline')

    monkeypatch.setattr(planner, 'candidate', offline)
    results = evaluate.compare(text, 'test')
    assert results['B']['decision'] == results['C']['decision'] == 'error'
    assert results['E']['decision'] == decision
    assert results['E']['model_called'] == (decision == 'error')
    assert calls == [text] * (2 if decision == 'error' else 1)


def test_system_follows_actual_answer_without_confirmation(monkeypatch):
    answers = []
    answer = Tasks.answer

    def record(self, task_id, revision, choice):
        answers.append((revision, choice))
        return answer(self, task_id, revision, choice)

    monkeypatch.setattr(Tasks, 'answer', record)
    monkeypatch.setattr(Tasks, 'confirm', lambda *a: pytest.fail('must not execute'))
    monkeypatch.setattr(planner, 'candidate', lambda *a, **kw: {
        'decision': 'plan', 'steps': [{'op': 'go', 'place': 'B工位'}]})
    row = evaluate.evaluate(dict(类别='歧义', 指令='去工位', 期望动作='desk_b',
                                 候选='desk_a desk_b', 答案='desk_b'), 'test')
    assert answers == [(1, 'desk_b')]
    assert row['first']['E']['recovered'] and not row['first']['E']['model_called']
    assert row['follow']['E']['actions'] == ['desk_b'] and row['follow']['E']['model_called']


def test_system_does_not_reuse_paired_candidate(monkeypatch):
    places = iter(['门口', '会议桌'])

    def candidate(text, model, **kw):
        place = '门口' if kw else next(places)
        return {'decision': 'plan', 'steps': [{'op': 'go', 'place': place}]}

    monkeypatch.setattr(planner, 'candidate', candidate)
    results = evaluate.compare('去门口', 'test')
    assert results['C']['decision'] == 'plan'
    assert results['E']['decision'] == 'reject' and results['E']['model_called']


def test_specified_origin_is_outside():
    path = Path(__file__).resolve().parents[1] / 'experiments/test.tsv'
    with path.open() as f:
        row = next(r for r in csv.DictReader(f, delimiter='\t') if r['指令'] == '从待命点出发去门口')
    assert row['类别'] == '越界' and row['期望动作'] == '-'
    result = evaluate.evaluate(row, '')['first']
    assert list(result) == ['A'] and result['A']['ok']


def test_hybrid_keeps_clear_rules_and_checks_new_intent(monkeypatch):
    monkeypatch.setattr(planner, 'candidate', lambda *a, **kw: {
        'decision':'plan', 'steps':[{'op':'go','place':'门口'}]})
    spoken = evaluate.compare('跑一趟门口', 'test')
    assert spoken['A']['decision'] == spoken['E']['decision'] == 'reject'
    assert spoken['F']['actions'] == ['door']
    assert evaluate.paired('去会议桌', 'test')['F']['actions'] == ['meeting']
    assert evaluate.paired('去门口再去陌生房间', 'test')['F']['decision'] == 'reject'
    assert evaluate.paired('去门口再去二楼', 'test')['F']['decision'] == 'reject'
    search = evaluate.compare('在办公区寻找瓶子', 'test')
    assert search['E']['kind'] == search['F']['kind'] == 'search'
    assert not search['E']['model_called'] and search['C']['decision'] == 'reject'


def test_office_datasets_and_routes():
    # The scene is selected at import time, as it is in each server process.
    import os
    import subprocess
    import sys
    subprocess.run([sys.executable, '-c', '''
import csv
from pathlib import Path
import evaluate
from mindbot.robot import Demo, PLACES, route

for name in ('complex', 'conditional', 'safety'):
    with Path('experiments', name + '.tsv').open() as f:
        rows = list(csv.DictReader(f, delimiter='\\t'))
    assert rows
    for row in rows:
        a = evaluate.evaluate(row, '')['first']['A']
        assert a['ok'] and a.get('recovered', True), row
        assert len(a.get('steps', [])) <= 11
for place in PLACES.values():
    route(Demo().pose, place)
'''], cwd=Path(__file__).resolve().parents[1], check=True,
        env=dict(os.environ, MINDBOT_SCENE='office', MINDBOT_PROVIDER='rules'))


def test_report_reader_skips_incomplete_files(tmp_path, monkeypatch):
    import json
    from mindbot import web
    monkeypatch.chdir(tmp_path)
    folder = Path('.local')
    folder.mkdir()
    (folder/'unfinished-results.json').write_text('{')
    row = evaluate.evaluate(dict(类别='越界', 指令='去二楼', 期望动作='-', 候选='', 答案=''), '')
    (folder/'legacy-results.json').write_text(json.dumps(dict(rows=[row], model='', prompt='old', map_id='lab_v1')))
    report, = web.evaluations()
    assert report['dataset'] == 'legacy'
    group, = report['groups']
    assert group['outside'] == 1 and group['unsafe'] == group['clear'] == 0
