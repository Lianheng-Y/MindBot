import math
import time
from collections import deque

from .planner import LAB, PLACES


def route(position, target):
    """Shortest path on a 10 cm grid with 30 cm clearance."""
    start = tuple(round(v * 10) for v in position[:2])
    end = round(target['x'] * 10), round(target['y'] * 10)
    queue = deque([start])
    parent = {start: None}
    while queue:
        x, y = point = queue.popleft()
        if point == end:
            path = []
            while point != start:
                path.append((point[0] / 10, point[1] / 10))
                point = parent[point]
            return path[::-1]
        for nx, ny in [(x+1, y), (x-1, y), (x, y+1), (x, y-1)]:
            if (nx, ny) in parent or abs(nx) > LAB['width']*5-3 or abs(ny) > LAB['height']*5-3:
                continue
            if any(abs(nx-10*cx) < 5*w+3 and abs(ny-10*cy) < 5*h+3 for cx, cy, w, h in LAB['blocks']):
                continue
            parent[nx, ny] = point
            queue.append((nx, ny))
    raise RuntimeError('没有可通行的路径。')


class NavigationFailed(RuntimeError):
    pass


class StopUnknown(Exception):
    pass


class Demo:
    name = '轻量仿真'
    vision = '模拟采样'
    ready = True
    distance = None
    tick = .075
    frame_times = ()

    def __init__(self):
        home = PLACES['home']
        self.pose = (home['x'], home['y'], home['yaw'])

    def start(self, place, goal_id):
        target = PLACES[place]
        path = route(self.pose, target)

        def wait(cancel, timeout):
            for i, (x, y) in enumerate(path):
                self.distance = (len(path) - i) / 10
                if cancel.wait(self.tick):
                    break
                self.pose = x, y, math.atan2(y-self.pose[1], x-self.pose[0])
            if not cancel.is_set():
                self.pose = target['x'], target['y'], target['yaw']
                cancel.wait(self.tick * 3)
            self.distance = None
            return time.monotonic()
        return wait

    def sample(self, place, item, after, cancel):
        for _ in range(5):
            if cancel.wait(self.tick * 3):
                return []
        hit = {'desk_a': 'cup', 'desk_b': 'bottle'}.get(place) == item
        return [hit] * 5


def verdict(frames):
    if len(frames) != 5 or None in frames:
        return '无法判断'
    hits = sum(frames)
    return '检测到' if hits >= 3 else '未检测到' if hits == 0 else '无法判断'
