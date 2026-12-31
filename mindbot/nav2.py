import math
import threading
import time
from uuid import UUID

import cv2
import numpy as np
import rclpy
from action_msgs.msg import GoalStatus
from cv_bridge import CvBridge
from lifecycle_msgs.msg import State
from lifecycle_msgs.srv import GetState
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient
from rclpy.parameter import Parameter
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image
from tf2_ros import Buffer, TransformException, TransformListener
from unique_identifier_msgs.msg import UUID as GoalID

from .planner import PLACES
from .robot import NavigationFailed, StopUnknown


def stamp(msg):
    t = msg.header.stamp
    return t.sec + t.nanosec / 1e9


class Nav2:
    name = 'Gazebo · Nav2'
    vision = 'YOLOX'
    pose = distance = frame = still_since = None
    odom_time = odom_stamp = 0
    frame_times = ()

    def __init__(self, weights):
        self.net = cv2.dnn.readNetFromONNX(weights)
        self.bridge = CvBridge()
        rclpy.init(args=[], signal_handler_options=rclpy.signals.SignalHandlerOptions.NO)
        self.node = rclpy.create_node('mindbot', parameter_overrides=[Parameter('use_sim_time', value=True)])
        self.tf = Buffer(node=self.node)
        self.listener = TransformListener(self.tf, self.node)
        self.client = ActionClient(self.node, NavigateToPose, 'navigate_to_pose')
        self.lifecycle = self.node.create_client(GetState, 'bt_navigator/get_state')
        self.active_at = 0
        self.state_request = None
        self.node.create_timer(.5, self.check_navigator)
        self.node.create_subscription(Odometry, 'odom', self.odom, qos_profile_sensor_data)
        self.node.create_subscription(Image, 'camera/image_raw', lambda msg: setattr(self, 'frame', msg),
                                      qos_profile_sensor_data)
        self.thread = threading.Thread(target=rclpy.spin, args=(self.node,), daemon=True)
        self.thread.start()

    def close(self):
        rclpy.shutdown()
        self.thread.join()
        self.node.destroy_node()

    def check_navigator(self):
        # The action server is discoverable before the navigator accepts goals.
        if self.state_request and not self.state_request.done():
            self.state_request.cancel()
        if self.lifecycle.service_is_ready():
            self.state_request = self.lifecycle.call_async(GetState.Request())
            self.state_request.add_done_callback(self.navigator_state)

    def navigator_state(self, future):
        if not future.cancelled() and not future.exception():
            active = future.result().current_state.id == State.PRIMARY_STATE_ACTIVE
            self.active_at = time.monotonic() if active else 0

    def odom(self, msg):
        v = msg.twist.twist
        t = stamp(msg)
        if math.hypot(v.linear.x, v.linear.y) < .015 and abs(v.angular.z) < .03:
            if self.still_since is None or not 0 < t-self.odom_stamp < .3:
                self.still_since = t
        else:
            self.still_since = None
        self.odom_time, self.odom_stamp = time.monotonic(), t

    @property
    def ready(self):
        try:
            pose = self.tf.lookup_transform('map', 'base_link', rclpy.time.Time())
        except TransformException:
            return False
        p, q = pose.transform.translation, pose.transform.rotation
        self.pose = p.x, p.y, 2*math.atan2(q.z, q.w)
        now = self.node.get_clock().now().nanoseconds / 1e9
        return (time.monotonic()-self.active_at < 3 and time.monotonic()-self.odom_time < 1 and abs(now-stamp(pose)) < 1.5
                and abs(now-self.odom_stamp) < 1 and self.client.server_is_ready())

    def start(self, place, goal_id):
        p = PLACES[place]
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = 'map'
        goal.pose.header.stamp = self.node.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(p['x'])
        goal.pose.pose.position.y = float(p['y'])
        goal.pose.pose.orientation.z = math.sin(p['yaw']/2)
        goal.pose.pose.orientation.w = math.cos(p['yaw']/2)
        uid = GoalID(uuid=list(UUID(goal_id).bytes))
        self.active = uid

        def feedback(msg):
            if msg.goal_id == self.active:
                self.distance = msg.feedback.distance_remaining

        sent = self.client.send_goal_async(goal, feedback, goal_uuid=uid)

        def wait(cancel, timeout):
            deadline = time.monotonic() + 90
            grace = result = None
            while result is None or not result.done():
                if time.monotonic() > deadline and not cancel.is_set():
                    timeout()
                if cancel.is_set():
                    grace = grace or time.monotonic() + 10
                    if time.monotonic() > grace:
                        raise StopUnknown
                if sent.done() and result is None:
                    handle = sent.result()
                    if not handle.accepted:
                        self.active = self.distance = None
                        raise NavigationFailed('Nav2 拒绝了目标。')
                    result = handle.get_result_async()
                if result is not None and cancel.is_set() and self.active is not None:
                    handle.cancel_goal_async()
                    self.active = self.distance = None
                time.sleep(.03)
            self.active = self.distance = None
            status = result.result().status
            if status not in (GoalStatus.STATUS_SUCCEEDED, GoalStatus.STATUS_CANCELED, GoalStatus.STATUS_ABORTED):
                raise StopUnknown
            last = self.odom_stamp
            until = time.monotonic() + 5
            while time.monotonic() < until:
                since = self.still_since
                if since is not None and self.odom_stamp - max(since, last) >= .35 and self.ready:
                    if status != GoalStatus.STATUS_SUCCEEDED and not cancel.is_set():
                        raise NavigationFailed(f'导航失败，Nav2 状态 {status}。')
                    return self.odom_stamp
                time.sleep(.04)
            raise StopUnknown
        return wait

    def camera(self):
        msg = self.frame
        if msg is None or abs(self.node.get_clock().now().nanoseconds / 1e9 - stamp(msg)) > 1:
            return None
        return cv2.imencode('.jpg', self.bridge.imgmsg_to_cv2(msg, 'bgr8'))[1].tobytes()

    def sample(self, place, item, after, cancel):
        self.snapshot = self.confidence = None
        deadline = time.monotonic() + 5
        frames = []
        after = max(after, self.odom_stamp, *self.frame_times)
        self.frame_times = []
        while len(frames) < 5 and time.monotonic() < deadline and not cancel.wait(.02):
            msg = self.frame
            if msg is None or stamp(msg) <= after:
                continue
            if self.still_since is None or not self.ready:
                break
            self.frame_times.append(stamp(msg))
            after = stamp(msg) + .18
            image = self.bridge.imgmsg_to_cv2(msg, 'bgr8')
            h, w = image.shape[:2]
            frames.append(self.detect(image[h//8:7*h//8, w//8:7*w//8].copy(), item))
        return frames

    def detect(self, image, item):
        if cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).std() < 6:
            return None
        # YOLOX, COCO zero-based indices. Retain one representative crop per attempt.
        square = cv2.copyMakeBorder(image, 0, image.shape[1]-image.shape[0], 0, 0,
                                   cv2.BORDER_CONSTANT, value=(114, 114, 114))
        self.net.setInput(cv2.dnn.blobFromImage(square, size=(640, 640), swapRB=True))
        output = self.net.forward()[0]
        idx = {'bottle': 39, 'cup': 41}[item]
        scores = np.where(output[:, 5:].argmax(axis=1) == idx, output[:, 4] * output[:, 5+idx], 0)
        best = int(scores.argmax())
        score = float(scores[best])
        if self.confidence is None or score > self.confidence:
            self.confidence = score
            if score >= .5:
                # Decode the single highest-scoring YOLOX anchor on the padded 640px image.
                x, y, w, h = output[best, :4]
                for stride in (8, 16, 32):
                    n = 640 // stride
                    if best < n*n:
                        break
                    best -= n*n
                scale = image.shape[1] / n
                x, y = (x + best % n)*scale, (y + best // n)*scale
                w, h = math.exp(w)*scale/2, math.exp(h)*scale/2
                cv2.rectangle(image, (int(x-w), int(y-h)), (int(x+w), int(y+h)), (80, 230, 80), 2)
                cv2.putText(image, f'{item} {score:.0%}', (8, 26), cv2.FONT_HERSHEY_SIMPLEX,
                            .7, (80, 230, 80), 2)
            self.snapshot = cv2.imencode('.jpg', image)[1].tobytes()
        return score >= .5
