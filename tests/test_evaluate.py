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
