"""Build Gazebo and Nav2 inputs from the same metric lab layout."""
import math
import os
import subprocess
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_path

from mindbot.planner import LAB, PLACES, SCENE
from mindbot.scene import floor, furniture, robot_body, wheel

out = Path('.local', SCENE).resolve()
out.mkdir(parents=True, exist_ok=True)
tb3 = get_package_share_path('nav2_minimal_tb3_sim')
nav = get_package_share_path('nav2_bringup')
w, h = LAB['width'], LAB['height']
home = PLACES['home']
blocks = LAB['furniture'] + [('wall', 0, y, w, .1) for y in (-h/2, h/2)] + [('wall', x, 0, .1, h) for x in (-w/2, w/2)]

# Pad the map beyond the walls so the entire laser footprint is represented.
width, height = (w + 2) * 20, (h + 2) * 20
pixels = bytearray([254]) * width * height
models = [floor(w, h, home)]
for i, (kind, x, y, dx, dy) in enumerate(blocks):
    left, top = round(width/2 + 20*x - 10*dx), round(height/2 - 20*y - 10*dy)
    for row in range(top, top + round(20*dy)):
        start = row * width + left
        pixels[start:start + round(20*dx)] = bytes(round(20*dx))
    z = .26 if kind in ('desk', 'table', 'shelf') else 1.2
    box = f'<geometry><box><size>{dx} {dy} {z}</size></box></geometry>'
    models.append(f'''<model name="block_{i}"><static>true</static><pose>{x} {y} {z/2} 0 0 0</pose>
      <link name="body"><collision name="solid">{box}</collision>
      {furniture(kind, dx, dy, z)}</link></model>''')
(out/'lab.pgm').write_bytes(f'P5\n{width} {height}\n255\n'.encode() + pixels)
(out/'map.yaml').write_text(yaml.safe_dump(dict(image='lab.pgm', resolution=.05, negate=0,
    origin=[-width/40, -height/40, 0.0], occupied_thresh=.65, free_thresh=.196)))

shapes = {
    'cup': [(0, .33, .06, .14, '0.94 0.94 0.94'), (0, .401, .051, .002, '0.15 0.09 0.05'),
            (-.067, .33, .037, .015, '0.94 0.94 0.94')],
    'bottle': [(0, .36, .048, .20, '0.12 0.55 0.31'), (0, .49, .023, .06, '0.12 0.55 0.31'),
               (0, .53, .025, .025, '0.9 0.2 0.1')],
}
for place, item in LAB['objects'].items():
    p = PLACES[place]
    x, y = p['x'] + .74*math.cos(p['yaw']), p['y'] + .74*math.sin(p['yaw'])
    for i, (offset, z, radius, length, color) in enumerate(shapes[item]):
        roll = 1.57 if offset else 0
        models.append(f'''<model name="{place}_{i}"><static>true</static><pose>{x+offset} {y} {z} {roll} 0 0</pose>
          <link name="body"><visual name="surface"><geometry><cylinder><radius>{radius}</radius>
          <length>{length}</length></cylinder></geometry><material><diffuse>{color} 1</diffuse></material>
          </visual></link></model>''')
world = (tb3/'worlds/tb3_empty_world.sdf.xacro').read_text()
world = world.replace('<cast_shadows>0', '<cast_shadows>1').replace('<shadows>0</shadows>',
    '<grid>false</grid><shadows>true</shadows><ambient>.56 .59 .64 1</ambient>')
gui = f'''<gui><plugin filename="MinimalScene" name="3D View">
    <gz-gui><title>3D View</title><property type="bool" key="showTitleBar">false</property>
    <property type="string" key="state">docked</property></gz-gui>
    <engine>ogre2</engine><scene>scene</scene><camera_pose>0 {-h*.6375} {h*1.25} 0 1.074 1.5708</camera_pose>
    </plugin></gui>'''
(out/'lab.xacro').write_text(world.replace('</world>', gui + '\n'.join(models) + '</world>'))
robot = (tb3/'urdf/gz_waffle.sdf.xacro').read_text()
for name, cover in [('base_visual', robot_body(out/'shell.obj')), ('lidar_sensor_visual', ''),
                    ('wheel_left_visual', wheel(1)), ('wheel_right_visual', wheel(-1))]:
    start = robot.index(f'<visual name="{name}">')
    end = robot.index('</visual>', start) + len('</visual>')
    robot = robot[:start] + cover + robot[end:]
start = robot.index('<sensor name="intel_realsense')
end = robot.index('</sensor>', start) + len('</sensor>')
(out/'robot.xacro').write_text(robot[:start] + '''<sensor name="rgb" type="camera">
    <pose>0.08 0.047 0.48 0 0.40 0</pose><topic>/camera/image_raw</topic><update_rate>10</update_rate>
    <camera><horizontal_fov>1.40</horizontal_fov><image><width>640</width><height>480</height></image>
    <clip><near>0.05</near><far>10</far></clip></camera><always_on>true</always_on></sensor>''' + robot[end:])
params = yaml.safe_load((nav/'params/nav2_params.yaml').read_text())
params['amcl']['ros__parameters'].update(set_initial_pose=True,
    initial_pose={'x': float(home['x']), 'y': home['y'], 'yaw': float(home['yaw'])})
(out/'params.yaml').write_text(yaml.safe_dump(params))
os.environ.setdefault('ROS_DOMAIN_ID', '76')
os.environ.setdefault('GZ_PARTITION', 'mindbot_lab')
bridge = subprocess.Popen(['ros2', 'run', 'ros_gz_bridge', 'parameter_bridge',
                           '/camera/image_raw@sensor_msgs/msg/Image[gz.msgs.Image'])
try:
    launch = subprocess.Popen(['ros2', 'launch', 'nav2_bringup', 'tb3_simulation_launch.py',
                    'use_rviz:=False', 'headless:=True', f'map:={out}/map.yaml', f'world:={out}/lab.xacro',
                    f'params_file:={out}/params.yaml', f'robot_sdf:={out}/robot.xacro',
                    f"x_pose:={home['x']}", f"y_pose:={home['y']}"])
    try:
        raise SystemExit(launch.wait())
    except KeyboardInterrupt:
        # The terminal sends SIGINT to the whole group. Let ROS reap its nodes.
        launch.wait()
finally:
    bridge.terminate()
    bridge.wait()
