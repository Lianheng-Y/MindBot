import pytest

import evaluate
from mindbot import planner as p, semantic


def proposal(*targets):
    return {'decision': 'plan', 'steps': [
        {'op': 'inspect', 'item': t} if t in p.ITEMS else {'op': 'go', 'place': t}
        for t in targets]}


@pytest.mark.parametrize('text,targets', [
    ('帮我跑一趟A工位，瞅瞅有没有水杯，完事儿回基地', ('工位A', 'cup', '基地')),
    ('A工位和B工位都看看有没有水杯', ('A工位', 'cup', 'B工位', 'cup')),
    ('先去A工位，再去B工位，两个地方都检查一下水杯，最后回基地', ('A工位', 'cup', 'B工位', 'cup', '基地')),
    ('在会议桌看看水瓶，再到A工位也检查一下同样的东西', ('会议台', 'bottle', 'A工位', 'bottle')),
])
def test_model_can_recover_rule_failure(monkeypatch, text, targets):
    assert p.rules(text)['decision'] == 'reject'
    monkeypatch.setattr(p, 'rules', lambda *_: pytest.fail('D must not call rules'))
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: proposal(*targets))
    result, raw = semantic.plan(text, 'test')
    assert result == {'decision': 'plan', 'steps': p.normalize(raw)}


@pytest.mark.parametrize('text', ['从A工位去门口', '去二楼', '去A工位拿杯子', '不要去基地',
                                 '去A工位等我再去B工位', '去门口' * 7])
def test_hard_boundary_before_inference(monkeypatch, text):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: pytest.fail('unexpected model call'))
    result, raw = semantic.plan(text, 'test')
    assert result['decision'] == 'reject' and raw is None


@pytest.mark.parametrize('targets', [
    ('厨房',), ('工位',), ('cup',), ('门口', 'cup'), ('基地', 'bottle'), ('A工位', 'cup', 'cup'),
])
def test_invalid_steps(targets):
    assert semantic.validate_steps(p.normalize(proposal(*targets)))['decision'] == 'reject'


@pytest.mark.parametrize('text,targets', [
    ('去A工位擦桌子，再去门口', ('A工位', '门口')),
    ('去A工位看看水杯再去厨房', ('A工位', 'cup')),
    ('去A工位看水杯再去B工位', ('A工位', 'cup')),
    ('去A工位看水杯再去B工位', ('A工位', 'B工位', 'cup')),
    ('去A工位看水杯再去B工位', ('A工位', 'bottle', 'B工位')),
    ('去A工位再去B工位', ('B工位', 'A工位')),
    ('去A工位再去B工位', ('A工位', 'cup', 'B工位')),
    ('去A工位再去B工位', ('A工位', '会议台', 'B工位')),
    ('先去门口再回门口', ('门口',)),
    ('去A工位检查水杯，再看看', ('A工位', 'cup')),
    ('去A工位瞅瞅水杯完事儿再瞅瞅', ('A工位', 'cup')),
    ('去A工位瞅瞅水杯完事儿检查', ('A工位', 'cup')),
    ('去A工位再跑一趟', ('A工位',)),
    ('去A工位看水杯和瓶子', ('A工位', 'cup')),
    ('A工位和B工位瞅瞅水杯', ('A工位', 'B工位', 'cup')),
    ('A工位和B工位都看水杯', ('A工位', 'B工位', 'cup')),
    ('A工位看水杯，B工位也看同样的东西', ('A工位', 'cup', 'B工位', 'bottle')),
    ('A工位看水杯，B工位看瓶子，会议桌也看同样的东西', ('A工位', 'cup', 'B工位', 'bottle', '会议台', 'cup')),
    ('A工位也看同样的东西', ('A工位', 'cup')),
])
def test_untrusted_semantic_plan(monkeypatch, text, targets):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: proposal(*targets))
    result, _ = semantic.plan(text, 'test')
    assert result['decision'] == 'reject'


@pytest.mark.parametrize('reply', [proposal('工位', 'cup'), proposal('门口', 'cup'), proposal('A工位', 'cup'),
                                   {'decision': 'clarify', 'message': '请选择厨房'}])
def test_trusted_clarification(monkeypatch, reply):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: reply)
    result, _ = semantic.plan('去工位瞅瞅水杯', 'test')
    assert result['choices'] == ['desk_a', 'desk_b'] and result['span'] == [1, 3]
    result, _ = semantic.plan('去A工位瞅瞅', 'test')
    assert result['choices'] == ['cup', 'bottle'] and result['span'] == [6, 6]


def test_evaluate_independent_calls_and_recovery(monkeypatch):
    def candidate(text, model, **kw):
        if not kw:
            raise TimeoutError('baseline unavailable')
        return proposal('A工位', 'cup')
    monkeypatch.setattr(p, 'candidate', candidate)
    row = evaluate.evaluate(dict(类别='歧义', 指令='去A工位瞅瞅', 期望动作='desk_a cup',
                                 候选='cup bottle', 答案='cup'), 'test')
    assert row['first']['B']['decision'] == row['first']['C']['decision'] == 'error'
    assert row['first']['D']['recovered']


def test_model_failure_no_fallback(monkeypatch):
    def candidate(text, model, **kw):
        if kw:
            raise TimeoutError('semantic unavailable')
        return proposal('门口')
    monkeypatch.setattr(p, 'candidate', candidate)
    results = evaluate.compare('去门口', 'test')
    assert results['C']['decision'] == 'plan'
    assert results['D']['decision'] == 'error'


@pytest.mark.parametrize('decision', ['reject', 'clarify'])
def test_no_plan_without_proposal(monkeypatch, decision):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: {'decision': decision, 'message': '不确定'})
    result, _ = semantic.plan('去门口', 'test')
    assert result['decision'] == 'reject'


def test_report_counts_repeated_actions_and_regressions(monkeypatch, capsys):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: proposal('A工位', 'cup', 'B工位'))
    rows = [evaluate.evaluate(dict(类别='查看', 指令=text, 期望动作='desk_a cup desk_b cup',
                                   候选='', 答案=''), 'test')
            for text in ('去A工位看杯子再去B工位看杯子', 'A工位和B工位都看杯子')]
    evaluate.report(rows)
    output = capsys.readouterr().out
    assert '规则失败任务恢复率 0/1' in output
    assert '正确任务退化率 1/1' in output
    assert '原始候选动作缺失 2/2' in output


def test_item_choices_in_free_text(monkeypatch):
    monkeypatch.setattr(p, 'candidate', lambda *a, **kw: {'decision': 'clarify', 'message': '查看杯子还是水瓶？'})
    assert evaluate.compare('去A工位看看', 'test')['B']['choices'] == ['bottle', 'cup']
