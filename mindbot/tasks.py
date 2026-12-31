import json
import re
import sqlite3
import threading
import time
from uuid import uuid4

from fastapi import HTTPException

from . import llm, planner
from .planner import LAB, MAP_FILE, NAMES, compact
from .robot import Demo, NavigationFailed, verdict

TASK_LIMIT = 600
TERMINAL = {'succeeded', 'failed', 'rejected', 'cancelled'}
QUERY = re.compile(r'(现在|当前)?(任务)?(执行到哪一步了?|进度|状态|怎么样了|完成了吗)[？?。]?')


def encode(data):
    return json.dumps(data, ensure_ascii=False)


def map_current():
    try:
        return json.loads(MAP_FILE.read_text()) == LAB
    except (OSError, ValueError):
        return False


class Tasks:
    def __init__(self, path, robot, model=''):
        self.provider = llm.provider(model)
        self.robot, self.model = robot, model if self.provider != 'rules' else ''
        self.last_success = None
        self.closed = False
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, text, map_id, revision,
                status, created_at, plan_json, detail);
            CREATE TABLE IF NOT EXISTS steps(task_id, seq, op, target, goal_id, started_at,
                ended_at, status, result, PRIMARY KEY(task_id,seq));
            CREATE TABLE IF NOT EXISTS evidence(task_id, seq, attempt, jpeg BLOB,
                PRIMARY KEY(task_id,seq,attempt));
            CREATE TABLE IF NOT EXISTS events(task_id, seq, time, type, detail);
        ''')
        row = self.db.execute('SELECT id FROM tasks ORDER BY id DESC LIMIT 1').fetchone()
        self.current = row['id'] if row else None
        if row:
            task = self.get(self.current)
            if task['status'] not in TERMINAL:
                if task['status'] in ('running', 'cancelling', 'locked') and task['nav'] != Demo.name:
                    self.save(task, 'locked', '服务重启，无法核实上次导航是否停止，请现场核查。')
                else:
                    self.save(task, 'failed', '服务重启，旧计划失效。')
            if task['map_id'] != LAB['map_id'] and task['status'] in TERMINAL:
                self.current = None

    def get(self, task_id):
        with self.lock:
            row = self.db.execute('SELECT detail FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row:
                raise HTTPException(404, '没有任务记录。')
            return json.loads(row['detail'])

    def event(self, task, kind, detail):
        self.db.execute('INSERT INTO events VALUES(?,?,?,?,?)',
                        (task['id'], task.get('seq'), time.time(), kind, encode(detail)))

    def save(self, task, status, message):
        task.update(status=status, message=message)
        if status == 'succeeded':
            self.last_success = task['id']
        if status in TERMINAL:
            task['ended_at'] = time.time()
            for step in task['steps']:
                if step['status'] == 'pending':
                    step['status'] = 'skipped'
                elif step['status'] == 'running':
                    step.update(status=status, ended_at=time.time(), result=message)
        with self.db:
            self.db.execute('UPDATE tasks SET text=?,revision=?,status=?,plan_json=?,detail=? WHERE id=?',
                            (task['text'], task['revision'], status, encode(task['plan']), encode(task), task['id']))
            for step in task['steps']:
                self.db.execute('INSERT OR REPLACE INTO steps VALUES(?,?,?,?,?,?,?,?,?)',
                    (task['id'], step['seq'], step['op'], step['target'], step.get('goal_id'),
                     step.get('started_at'), step.get('ended_at'), step['status'], step.get('result')))
            self.event(task, status, {'message': message, 'revision': task['revision']})
        return task

    def create(self, text, previous_id=None):
        with self.lock:
            if QUERY.fullmatch(compact(text)):
                return self.get(self.current)
            if self.current and self.get(self.current)['status'] not in TERMINAL:
                raise HTTPException(409, '请先完成或取消当前任务。')
            now = time.time()
            self.current = self.db.execute('INSERT INTO tasks(text,map_id,created_at) VALUES(?,?,?)',
                                           (text, LAB['map_id'], now)).lastrowid
            task = dict(id=self.current, text=text, resolved=compact(text), revision=1, created_at=now,
                        plan=[], steps=[], map_id=LAB['map_id'], nav=self.robot.name, vision=self.robot.vision,
                        provider=self.provider, model=self.model or '规则', prompt=planner.PROMPT_VERSION,
                        previous_id=previous_id, answers=0)
            return self.plan(task)

    def plan(self, task):
        self.save(task, 'planning', '正在解析指令…')
        text = task['resolved']
        result = planner.rules(text)
        ref = planner.reference(text)
        if (ref and result['decision'] == 'clarify' and not planner.targets(text[:ref.start()])
                and self.last_success and task['previous_id'] == self.last_success):
            previous = self.get(self.last_success)
            place = next(s['target'] for s in reversed(previous['steps'])
                         if s['op'] == 'go' and s['status'] == 'succeeded')
            task['resolved'] = text = text[:ref.start()] + compact(NAMES[place]) + text[ref.end():]
            self.event(task, 'context', dict(previous_id=self.last_success, place=place))
            result = planner.rules(text)
        if self.model and result['decision'] == 'plan' and 'kind' not in result:
            self.planning_worker = threading.Thread(target=self.infer, args=(task['id'], text), daemon=True)
            self.planning_worker.start()
            return task
        return self.review(task, result)

    def infer(self, task_id, text):
        started = time.monotonic()
        try:
            proposal = planner.candidate(text, self.model)
            result = planner.validate(text, proposal)
        except Exception:
            result = None
        with self.lock:
            if self.closed:
                return
            task = self.get(task_id)
            if task['status'] != 'planning':
                with self.db:
                    self.event(task, 'late_plan', '已丢弃过期的规划结果')
                return
            elapsed = time.monotonic() - started
            task.update(model_ms=round(elapsed*1000), tokens=llm.usage.get())
            if elapsed > 15 or not result:
                self.save(task, 'failed', '模型超时或输出无效，请检查模型服务和配置。')
                return
            self.event(task, 'candidate', {'proposal': proposal, 'seconds': elapsed, 'tokens': task['tokens']})
            self.review(task, result)

    def review(self, task, result):
        if result['decision'] == 'reject':
            return self.save(task, 'rejected', result['message'])
        if result['decision'] == 'clarify':
            if task['answers'] >= 2:
                return self.save(task, 'rejected', '两次追问后仍存在歧义，请重新描述任务。')
            task.update(choices=result['choices'], span=result['span'])
            return self.save(task, 'clarifying', result['message'])
        task.update(kind=result.get('kind', 'sequence'), return_home=result.get('return_home', False))
        task['plan'] = result['steps']
        task['steps'] = [dict(seq=i, op=s['op'], target=s.get('place') or s.get('item'), status='pending')
                         for i, s in enumerate(task['plan'], 1)]
        return self.save(task, 'pending', '请核对地点、物品和顺序，确认后开始执行。')

    def check(self, task_id, revision, status):
        task = self.get(task_id)
        if task['revision'] != revision or task['status'] != status:
            raise HTTPException(409, '任务状态或版本已更新，请查看最新计划。')
        return task

    def answer(self, task_id, revision, choice):
        with self.lock:
            task = self.check(task_id, revision, 'clarifying')
            if choice not in task['choices']:
                raise HTTPException(422, '请选择本轮候选地点。')
            start, end = task.pop('span')
            task.pop('choices')
            text = task['resolved']
            task['resolved'] = text[:start] + compact(NAMES[choice]) + text[end:]
            task['revision'] += 1
            task['answers'] += 1
            self.event(task, 'answer', choice)
            return self.plan(task)

    def revise(self, task_id, revision, text):
        with self.lock:
            task = self.check(task_id, revision, 'pending')
            self.event(task, 'revise', dict(before=task['text'], after=text))
            self.db.execute('DELETE FROM steps WHERE task_id=?', (task_id,))
            for key in ('kind', 'return_home', 'model_ms', 'tokens'):
                task.pop(key, None)
            task.update(text=text, resolved=compact(text), revision=revision+1, answers=0, plan=[], steps=[])
            return self.plan(task)

    def confirm(self, task_id, revision):
        with self.lock:
            task = self.check(task_id, revision, 'pending')
            if task['map_id'] != LAB['map_id'] or not map_current():
                return self.save(task, 'failed', '地图已更新或无法读取，请检查地图并重启服务后重新规划。')
            if not self.robot.ready:
                raise HTTPException(409, '定位或导航服务尚未就绪。')
            self.cancelled = threading.Event()
            task['started_at'] = time.time()
            self.save(task, 'running', '已确认，准备执行。')
            self.worker = threading.Thread(target=self.execute, args=(task_id,), daemon=True)
            self.worker.start()
            return task

    def cancel(self, task_id, timeout=False):
        with self.lock:
            task = self.get(task_id)
            if task['status'] in TERMINAL | {'locked', 'cancelling'}:
                return task
            if task['status'] != 'running':
                return self.save(task, 'cancelled', '已取消，未执行任何动作。')
            task['timeout'] = timeout
            self.cancelled.set()
            return self.save(task, 'cancelling', '正在停止，等待终态和停稳反馈…')

    def inspect(self, task, place, item, stopped):
        for attempt in (1, 2):
            frames = self.robot.sample(place, item, stopped, self.cancelled)
            with self.lock:
                if self.cancelled.is_set():
                    return ''
                result = verdict(frames)
                hits = frames.count(True)
                with self.db:
                    jpeg = getattr(self.robot, 'snapshot', None)
                    if jpeg:
                        self.db.execute('INSERT INTO evidence VALUES(?,?,?,?)',
                                        (task['id'], task['seq'], attempt, jpeg))
                    self.event(task, 'vision', dict(snapshot=bool(jpeg), confidence=getattr(self.robot, 'confidence', None),
                                                   place=place, item=item, attempt=attempt, hits=hits,
                                                   frames=len(frames), result=result, stopped=stopped,
                                                   frame_times=self.robot.frame_times))
                if result != '无法判断':
                    task['steps'][task['seq']-1]['verdict'] = result
                    return f'{NAMES[place]} 当前视角{result}{NAMES[item]}（{hits}/5 帧）'
        raise RuntimeError('两次采样仍无法判断，请检查相机或遮挡。')

    def execute(self, task_id):
        timer = threading.Timer(TASK_LIMIT, self.cancel, args=(task_id, True))
        timer.start()
        try:
            self.run_steps(task_id)
        finally:
            timer.cancel()

    def run_steps(self, task_id):
        while True:
            with self.lock:
                task = self.get(task_id)
                if self.cancelled.is_set():
                    self.finish_cancel(task)
                    return
                seq = next(s['seq'] for s in task['steps'] if s['status'] == 'pending')
                step = task['steps'][seq-1]
                task['seq'] = seq
                go, target = step['op'] == 'go', step['target']
                if not map_current():
                    self.save(task, 'failed', '地图已更新或无法读取，停止派发。')
                    return
                if go and not self.robot.ready:
                    self.save(task, 'failed', '定位或导航服务不可用。')
                    return
                step.update(status='running', started_at=time.time())
                if go:
                    step['goal_id'] = str(uuid4())
                self.save(task, 'running', ('正在前往' if go else '正在查看') + NAMES[target])
                try:
                    if go:
                        wait = self.robot.start(target, step['goal_id'])
                except Exception as exc:
                    self.save(task, 'failed', f'导航无法启动，{exc}')
                    return
            try:
                if go:
                    stopped = wait(self.cancelled, lambda: self.cancel(task_id, timeout=True))
                    step['stopped'] = stopped
                    message = '已到达' + NAMES[target]
                else:
                    previous = task['steps'][seq-2]
                    message = self.inspect(task, previous['target'], target, previous['stopped'])
            except Exception as exc:
                with self.lock:
                    if go and not isinstance(exc, NavigationFailed):
                        self.save(task, 'locked', '无法确认导航已停止，已锁定派发，请现场核查。')
                    elif self.cancelled.is_set():
                        self.finish_cancel(self.get(task_id))
                    else:
                        self.save(task, 'failed', str(exc))
                return
            with self.lock:
                if self.cancelled.is_set():
                    self.finish_cancel(self.get(task_id))
                    return
                step.update(status='succeeded', ended_at=time.time(), result=message)
                if task['kind'] == 'search' and step.get('verdict') == '检测到':
                    for later in task['steps'][seq:]:
                        if later['target'] != 'home':
                            later.update(status='skipped', reason='已找到目标')
                if not any(s['status'] == 'pending' for s in task['steps']):
                    done = [s for s in task['steps'] if s['status'] == 'succeeded']
                    views = [s['result'] for s in done if s['op'] == 'inspect']
                    if task['kind'] == 'sequence':
                        report = '，'.join(s['result'] for s in done)
                    else:
                        report = f'已查看 {len(views)} 处：' + '；'.join(views)
                        if task['return_home']:
                            report += '；已返回待命点'
                    self.save(task, 'succeeded', report + '。')
                    return
                self.save(task, 'running', message)

    def finish_cancel(self, task):
        if task['timeout']:
            self.save(task, 'failed', '任务或导航超时，已停止。')
        else:
            self.save(task, 'cancelled', '任务已取消，机器人已停止。')
