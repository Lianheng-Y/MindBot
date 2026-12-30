import json
from threading import Event

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from mindbot import planner, web
from mindbot.robot import Demo, StopUnknown, verdict
from mindbot.tasks import Tasks


@pytest.fixture
def tasks():
    robot = Demo()
    robot.tick = 0
    service = Tasks(':memory:', robot)
    yield service
    service.db.close()


def finish(tasks):
    tasks.worker.join(2)
    assert not tasks.worker.is_alive()
    return tasks.get(tasks.current)


@pytest.mark.parametrize('text,targets', [
    ('到会议桌旁边去。', ['meeting']),
    ('先到门口，再去 B 工位，回待命点。', ['door', 'desk_b', 'home']),
    ('去 A 工位看有没有水杯。', ['desk_a', 'cup']),
    ('去A工位看水杯，再回去待命点', ['desk_a', 'cup', 'home']),
    ('先到门口再检查B工位的瓶子，最后回基地等我', ['door', 'desk_b', 'bottle', 'home']),
    ('去工位 b 看瓶子再回基地', ['desk_b', 'bottle', 'home']),
    ('麻烦去一趟A工位看看水杯在不在', ['desk_a', 'cup']),
    ('到A号工位看杯子，再到会议台检查水瓶，最后去大门回基地',
     ['desk_a', 'cup', 'meeting', 'bottle', 'door', 'home']),
])
def test_run(tasks, text, targets):
    task = tasks.create(text)
    assert task['status'] == 'pending'
    assert [s['target'] for s in task['steps']] == targets
    assert all('goal_id' not in s for s in task['steps'])
    tasks.confirm(1, 1)
    result = finish(tasks)
    assert result['status'] == 'succeeded'
    assert len({s['goal_id'] for s in result['steps'] if s['op'] == 'go'}) == len(set(targets)-{'cup', 'bottle'})
    assert tasks.cancel(1) == result


@pytest.mark.parametrize('text', ['去二楼拿一本书回来。', '去门口再去厨房', '去A工位找我的杯子',
    '去会议桌找红色的那一只', '如果有杯子就去门口', '不要去门口', '去门口找水杯',
    '去B工位查看水杯和瓶子', '去门口' * 7, '去会议桌开灯', '去C工位看水杯', '从A工位出发去门口'])
def test_whole_task_rejected(tasks, text):
    task = tasks.create(text)
    assert task['status'] == 'rejected' and not task['steps']


@pytest.mark.parametrize('text,reason', [
    ('去门口看一下，再去A工位看杯子', '门口'),
    ('去A工位看水杯再去门口看看', '门口'),
    ('去A工位等我，然后去门口', '中途等待'),
    ('去A工位等待再看水杯', '中途等待'),
    ('去A工位看水杯，再检查', '拆分'),
    ('先去A工位检查，再看水杯', '拆分'),
])
def test_unsupported_clause_rejects_whole_task(tasks, text, reason):
    task = tasks.create(text)
    assert task['status'] == 'rejected' and reason in task['message']
    assert not task['steps']


@pytest.mark.parametrize('text,expected', [
    ('先到A工位看水杯，再去B工位检查', ['desk_a', 'cup', 'desk_b', 'bottle']),
    ('先到A工位看水杯再去B工位检查然后回基地', ['desk_a', 'cup', 'desk_b', 'bottle', 'home']),
])
def test_missing_item_in_second_clause(tasks, text, expected):
    task = tasks.create(text)
    assert task['status'] == 'clarifying' and not task['steps']
    assert 'B 工位' in task['message'] and task['choices'] == ['cup', 'bottle']
    with pytest.raises(HTTPException):
        tasks.confirm(1, 1)
    done = tasks.answer(1, 1, 'bottle')
    assert done['status'] == 'pending'
    assert [s['target'] for s in done['steps']] == expected


def test_clarify_place_then_item(tasks):
    task = tasks.create('去工位看一下，再去B工位检查瓶子')
    assert task['choices'] == ['desk_a', 'desk_b']
    assert tasks.answer(1, 1, 'desk_a')['choices'] == ['cup', 'bottle']
    done = tasks.answer(1, 2, 'cup')
    assert [s['target'] for s in done['steps']] == ['desk_a', 'cup', 'desk_b', 'bottle']


def test_repeat_clarification(tasks):
    task = tasks.create('帮我看看工位上有没有水杯，然后回去，再去门口')
    assert task['choices'] == ['desk_a', 'desk_b'] and not task['steps']
    with pytest.raises(HTTPException):
        tasks.answer(1, 1, 'door')
    assert tasks.answer(1, 1, 'desk_a')['status'] == 'clarifying'
    done = tasks.answer(1, 2, 'home')
    assert [s['target'] for s in done['steps']] == ['desk_a', 'cup', 'home', 'door']
    with pytest.raises(HTTPException):
        tasks.confirm(1, 1)
    assert tasks.cancel(1)['status'] == 'cancelled'
    tasks.create('去工位再去工位然后回来')
    tasks.answer(2, 1, 'desk_a')
    assert tasks.answer(2, 2, 'desk_b')['status'] == 'rejected'


@pytest.mark.parametrize('extra', [
    {'decision':'plan', 'steps':[{'op':'go', 'place':'门口', 'x':0}]},
    {'decision':'plan', 'steps':[{'op':'inspect', 'item':'book'}]},
    {'decision':'plan', 'steps':[{'op':'go', 'place':'门口'}]*7},
    {'decision':'reject', 'message':'失败', 'steps':[]},
    {'decision':'plan', 'steps':[{'op':'move'}]},
])
def test_strict_schema(extra):
    with pytest.raises(ValidationError):
        planner.SCHEMA.validate_python(extra)


def test_untrusted_model():
    proposal = {'decision':'plan', 'steps':[{'op':'go', 'place':'工位A'}, {'op':'go', 'place':'门口'}]}
    assert planner.validate('去 A 工位再去大门', proposal)['decision'] == 'plan'
    assert planner.validate('去工位再去门口', proposal)['decision'] == 'clarify'
    for text in ['去A工位等我', '先去门口再去A工位', '去A工位检查瓶子再去门口']:
        assert planner.validate(text, proposal)['decision'] == 'reject'


@pytest.mark.parametrize('phase', ['go', 'inspect'])
def test_cancel_and_late_result(tasks, phase):
    entered = Event()
    def block(cancel, timeout):
        entered.set()
        assert cancel.wait(1)
        return 1
    if phase == 'go':
        tasks.robot.start = lambda *args: block
    else:
        tasks.robot.sample = lambda *args: [block(args[-1], None)]*5
    tasks.create('去A工位查看水杯再到门口')
    tasks.confirm(1, 1)
    assert entered.wait(1)
    assert tasks.create('现在执行到哪一步了？') == tasks.get(1)
    with pytest.raises(HTTPException):
        tasks.confirm(1, 1)
    with pytest.raises(HTTPException):
        tasks.create('到会议桌')
    assert tasks.cancel(1)['status'] == 'cancelling'
    task = finish(tasks)
    assert task['status'] == 'cancelled'
    assert task['steps'][-1]['status'] == 'skipped' and 'goal_id' not in task['steps'][-1]
    assert not tasks.db.execute("SELECT * FROM events WHERE type='vision'").fetchall()


def test_late_plan(tasks, monkeypatch):
    entered, release = Event(), Event()
    def model(*args):
        entered.set()
        release.wait(1)
        return {'decision':'plan', 'steps':[{'op':'go','place':'门口'}]}
    monkeypatch.setattr(planner, 'candidate', model)
    tasks.model = 'test'
    tasks.create('去门口')
    assert entered.wait(1)
    tasks.cancel(1)
    release.set()
    tasks.planning_worker.join(1)
    assert tasks.get(1)['status'] == 'cancelled'
    assert tasks.db.execute("SELECT type FROM events ORDER BY rowid DESC").fetchone()[0] == 'late_plan'


def test_timeout(tasks):
    tasks.robot.start = lambda *args: lambda cancel, timeout: timeout()
    tasks.create('到会议桌再去门口')
    tasks.confirm(1, 1)
    result = finish(tasks)
    assert result['status'] == 'failed' and '超时' in result['message']
    assert result['steps'][1]['status'] == 'skipped'


def test_unverified_stop(tasks):
    def lost(*args):
        raise StopUnknown
    tasks.robot.start = lambda *args: lost
    tasks.create('去门口')
    tasks.confirm(1, 1)
    assert finish(tasks)['status'] == 'locked'
    with pytest.raises(HTTPException):
        tasks.create('回基地')


def test_map_change_and_localization(tasks, tmp_path, monkeypatch):
    tasks.create('去门口')
    tasks.robot.ready = False
    with pytest.raises(HTTPException):
        tasks.confirm(1, 1)
    tasks.robot.ready = True
    path = tmp_path / 'map.json'
    monkeypatch.setattr('mindbot.tasks.MAP_FILE', path)
    path.write_text(json.dumps({'map_id':'new'}))
    assert tasks.confirm(1, 1)['status'] == 'failed'


def test_unreadable_map_before_inspection(tasks, tmp_path, monkeypatch):
    path = tmp_path / 'map.json'
    monkeypatch.setattr('mindbot.tasks.MAP_FILE', path)
    tasks.create('去门口')
    assert tasks.confirm(1, 1)['status'] == 'failed'
    path.write_text(json.dumps(planner.LAB))
    tasks.robot.start = lambda *args: lambda *args: path.write_text('{')
    tasks.create('到A工位看水杯')
    tasks.confirm(2, 1)
    result = finish(tasks)
    assert result['status'] == 'failed' and result['steps'][1]['status'] == 'skipped'


@pytest.mark.parametrize('frames,expected', [([False]*5, '未检测到'), ([True]*3+[False]*2, '检测到'),
    ([True]+[False]*4, '无法判断'), ([True]*2+[False]*3, '无法判断'), ([None]*5, '无法判断'), ([], '无法判断')])
def test_vision(frames, expected):
    assert verdict(frames) == expected


def test_camera_retry(tasks):
    tasks.robot.sample = lambda *args: []
    tasks.create('去会议桌找瓶子再回基地')
    tasks.confirm(1, 1)
    result = finish(tasks)
    assert result['status'] == 'failed' and result['steps'][-1]['status'] == 'skipped'
    assert tasks.db.execute("SELECT count(*) FROM events WHERE type='vision'").fetchone()[0] == 2


def test_api_and_persistence(monkeypatch, tmp_path):
    monkeypatch.setenv('MINDBOT_DB', str(tmp_path/'log.sqlite3'))
    monkeypatch.delenv('MINDBOT_NAV', raising=False)
    monkeypatch.setattr(web, 'MODEL', '')
    with TestClient(web.app) as c:
        assert c.get('/').status_code == 200 and c.get('/app.js').status_code == 200
        assert c.post('/tasks', json={'text':' '}).status_code == 422
        assert c.post('/tasks', json={'text':'去工位看一下水杯。'}).json()['status'] == 'clarifying'
        assert c.post('/tasks/1/answer', json={'revision':1, 'choice':'desk_a'}).json()['revision'] == 2
        assert c.post('/tasks/1/confirm', json={'revision':1}).status_code == 409
        assert c.post('/tasks/1/confirm', json={'revision':2}).json()['status'] == 'running'
        c.post('/tasks/1/cancel')
        finish(web.app.state.tasks)
    with TestClient(web.app) as c:
        assert c.get('/lab').json()['task'] == c.get('/tasks/1').json()
        assert c.get('/tasks/1').json()['status'] == 'cancelled'


def test_fresh_frames_after_stop_and_retry():
    pytest.importorskip('rclpy')
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mindbot.nav2 import Nav2

    robot = SimpleNamespace(ready=True, still_since=3, odom_stamp=4, frame_times=(), bridge=Mock(), detect=Mock(return_value=True))
    robot.bridge.imgmsg_to_cv2.return_value.shape = (480, 640)
    robot.bridge.imgmsg_to_cv2.return_value.__getitem__ = Mock()

    def sample(times):
        def advance(interval):
            t = next(times, None)
            if t is None:
                return True
            robot.frame = SimpleNamespace(header=SimpleNamespace(stamp=SimpleNamespace(sec=t, nanosec=0)))
            return False
        Nav2.sample(robot, 'desk_a', 'cup', 5, SimpleNamespace(wait=advance))
        return robot.frame_times

    assert sample(iter([4, 5, 6, 6, 7])) == [6, 7]
    assert sample(iter([7, 8, 9, 10, 11, 12])) == [8, 9, 10, 11, 12]
