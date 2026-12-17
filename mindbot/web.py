import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import Field, StringConstraints
from typing import Annotated

from .planner import LAB, MODEL, Strict
from .robot import Demo
from .tasks import Tasks


class Command(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Revision(Strict):
    revision: int = Field(ge=1)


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
        return dict(map=LAB, ready=bot.ready, pose=bot.pose, distance=bot.distance, nav=bot.name,
                    model=tasks.model or '规则规划', vision=bot.vision,
                    task=tasks.get(tasks.current) if tasks.current else None)


@app.post('/tasks')
def create(body: Command):
    return app.state.tasks.create(body.text)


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


app.mount('/', StaticFiles(directory=Path(__file__).with_name('static'), html=True))
