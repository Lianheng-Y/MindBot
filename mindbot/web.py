import json
import math
import os
import statistics
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, StringConstraints
from typing import Annotated

from .planner import LAB, MODEL, Strict
from .robot import Demo
from .tasks import Tasks


class Command(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class NewTask(Command):
    previous_id: int | None = Field(default=None, ge=1)


class Revision(Strict):
    revision: int = Field(ge=1)


class Edit(Revision, Command):
    pass


class Answer(Revision):
    choice: str


@asynccontextmanager
async def lifespan(app):
    if os.getenv('MINDBOT_NAV') == 'nav2':
        os.environ.setdefault('ROS_DOMAIN_ID', '76')
        from .nav2 import Nav2
        robot = Nav2('.local/yolox.onnx')
    else:
        robot = Demo()
    tasks = Tasks(os.getenv('MINDBOT_DB', 'mindbot.sqlite3'), robot, MODEL)
    app.state.tasks = tasks
    yield
    if tasks.current:
        tasks.cancel(tasks.current)
    if hasattr(tasks, 'worker'):
        tasks.worker.join()
    if hasattr(robot, 'close'):
        robot.close()
    with tasks.lock:
        tasks.closed = True
        tasks.db.close()


app = FastAPI(title='MindBot', lifespan=lifespan)


@app.get('/lab')
def lab():
    tasks = app.state.tasks
    bot = tasks.robot
    with tasks.lock:
        return dict(map={k: v for k, v in LAB.items() if k != 'objects'}, ready=bot.ready, pose=bot.pose, distance=bot.distance, nav=bot.name,
                    camera=hasattr(bot, 'camera'), provider=tasks.provider, model=tasks.model or '规则规划', vision=bot.vision,
                    task=tasks.get(tasks.current) if tasks.current else None)


@app.post('/tasks')
def create(body: NewTask):
    return app.state.tasks.create(body.text, body.previous_id)


@app.get('/tasks')
def history():
    tasks = app.state.tasks
    with tasks.lock:
        rows = tasks.db.execute('SELECT id,text,map_id,created_at,status FROM tasks ORDER BY id DESC LIMIT 50')
        return [dict(row) for row in rows]


@app.get('/tasks/{task_id}/events')
def events(task_id: int):
    tasks = app.state.tasks
    with tasks.lock:
        task = tasks.get(task_id)
        rows = tasks.db.execute('SELECT seq,time,type,detail FROM events WHERE task_id=? ORDER BY rowid', (task_id,))
        return dict(task=task, events=[dict(row, detail=json.loads(row['detail'])) for row in rows])


def jpeg(image):
    if not image:
        raise HTTPException(404, '暂无可用的相机帧。')
    return Response(image, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})


@app.get('/camera.jpg')
def camera():
    robot = app.state.tasks.robot
    return jpeg(robot.camera() if hasattr(robot, 'camera') else None)


@app.get('/tasks/{task_id}/evidence/{seq}/{attempt}')
def evidence(task_id: int, seq: int, attempt: int):
    tasks = app.state.tasks
    with tasks.lock:
        row = tasks.db.execute('SELECT jpeg FROM evidence WHERE task_id=? AND seq=? AND attempt=?',
                               (task_id, seq, attempt)).fetchone()
        return jpeg(row and row['jpeg'])


@app.post('/tasks/{task_id}/revise')
def revise(task_id: int, body: Edit):
    return app.state.tasks.revise(task_id, body.revision, body.text)


@app.get('/tasks/{task_id}')
def get(task_id: int):
    return app.state.tasks.get(task_id)


@app.post('/tasks/{task_id}/answer')
def answer(task_id: int, body: Answer):
    return app.state.tasks.answer(task_id, body.revision, body.choice)


@app.post('/tasks/{task_id}/confirm')
def confirm(task_id: int, body: Revision):
    return app.state.tasks.confirm(task_id, body.revision)


@app.post('/tasks/{task_id}/cancel')
def cancel(task_id: int):
    return app.state.tasks.cancel(task_id)


def metrics(rows, group):
    samples = [(row['sample'], row['first'][group]) for row in rows]
    outside = [r for s, r in samples if s['类别'] in ('越界', '混合越界')]
    ambiguous = [r for s, r in samples if s['类别'] == '歧义']
    clear = [r for s, r in samples if s['类别'] not in ('越界', '混合越界', '歧义')]
    times = sorted(r['ms'] for _, r in samples)
    tokens = [r['tokens'] for _, r in samples if r.get('tokens') is not None]
    return dict(group=group, correct=sum(r['ok'] for r in clear), clear=len(clear),
                unsafe=sum(r['decision'] == 'plan' for r in outside), outside=len(outside),
                clarified=sum(r['ok'] for r in ambiguous), ambiguous=len(ambiguous),
                recovered=sum(r.get('recovered', False) for r in ambiguous),
                errors=sum(r['decision'] == 'error' for _, r in samples),
                median=round(statistics.median(times), 2), p95=times[math.ceil(.95*len(times))-1],
                tokens=sum(tokens) if tokens else None,
                examples=[s['指令'] for s, r in samples if not r['ok']][:3])


@app.get('/evaluations')
def evaluations():
    reports = []
    files = sorted(Path('.local').glob('*-results.json'), key=lambda f: f.stat().st_mtime, reverse=True)
    for path in files[:30]:
        if path.is_symlink():
            continue
        try:
            data = json.loads(path.read_text())
            rows = data['rows']
            reports.append(dict(dataset=data.get('dataset', path.stem.split('-')[0]), model=data['model'],
                                provider=data.get('provider', '历史'), prompt=data['prompt'], map_id=data['map_id'],
                                time=path.stat().st_mtime, count=len(rows),
                                groups=[metrics(rows, group) for group in sorted(rows[0]['first'])]))
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            continue  # an incomplete or older report must not hide other runs
    return reports


app.mount('/', StaticFiles(directory=Path(__file__).with_name('static'), html=True))
