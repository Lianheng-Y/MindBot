"""Visuals for the Gazebo demo, in metres. Physics stays in the Nav2 model."""
import math


WHITE = '.82 .88 .96'
GRAPHITE = '.035 .055 .09'
BLUE = '.02 .18 .72'
CYAN = '.015 .72 1'
STEEL = '.26 .34 .44'


def rounded_shell(path):
    """Make one smooth unit mesh for all the moulded covers, without external assets."""
    lines = []
    grid = (-2, -1.5, -1, 1, 1.5, 2)
    n = len(grid)
    for axis in range(3):
        for sign in (-1, 1):
            # Project each cube face onto a smaller cube with a rounded rim.
            for u in grid:
                for v in grid:
                    p = [2*sign, u*sign, v]
                    p = p[axis:] + p[:axis]
                    core = [max(-1, min(x, 1)) for x in p]
                    d = [x-y for x, y in zip(p, core)]
                    length = math.hypot(*d)
                    normal = [x/length for x in d]
                    lines.append('v ' + ' '.join(f'{(x+y)/4:.6f}' for x, y in zip(core, normal)))
                    lines.append('vn ' + ' '.join(f'{x:.6f}' for x in normal))
    for start in range(1, 6*n*n, n*n):
        for i in range(n-1):
            for j in range(n-1):
                a = start + i*n + j
                lines.append('f ' + ' '.join(f'{k}//{k}' for k in (a, a+n, a+n+1, a+1)))
    path.write_text('\n'.join(lines) + '\n')


def visual(name, xyz, size, color, rotation='0 0 0', mesh=None):
    dims = ' '.join(map(str, size))
    if mesh:
        shape = f'<mesh><uri>{mesh}</uri><scale>{dims}</scale></mesh>'
    elif len(size) == 2:
        shape = f'<cylinder><radius>{size[0]}</radius><length>{size[1]}</length></cylinder>'
    else:
        shape = f'<box><size>{dims}</size></box>'
    glow = f'<emissive>{color} 1</emissive>' if color == CYAN else ''
    return f'''<visual name="{name}"><pose>{' '.join(map(str, xyz))} {rotation}</pose>
      <geometry>{shape}</geometry><material><ambient>{color} 1</ambient><diffuse>{color} 1</diffuse>
      <specular>.18 .2 .22 1</specular>{glow}</material></visual>'''


def robot_body(mesh):
    rounded_shell(mesh)
    parts = [
        visual('bumper', (-.064, 0, .038), (.276, .265, .054), GRAPHITE, mesh=mesh),
        visual('trim', (-.064, 0, .065), (.271, .26, .016), BLUE, mesh=mesh),
        visual('deck', (-.064, 0, .085), (.268, .258, .04), WHITE, mesh=mesh),
        visual('headlight', (.073, 0, .041), (.005, .085, .009), CYAN, mesh=mesh),
        # Leave the 360 degree scan plane at z=.15 clear between the lidar rings.
        visual('scanner', (-.064, 0, .123), (.068, .04), GRAPHITE),
        visual('collar', (-.064, 0, .168), (.068, .022), GRAPHITE),
        visual('band', (-.064, 0, .182), (.067, .006), CYAN),
        visual('body', (-.045, 0, .32), (.147, .174, .283), WHITE, mesh=mesh),
        visual('panel', (.027, 0, .33), (.009, .088, .122), GRAPHITE, mesh=mesh),
        visual('indicator', (.032, 0, .365), (.003, .04, .006), CYAN),
        visual('neck', (-.023, 0, .477), (.054, .08), STEEL),
        visual('pivot', (.015, 0, .508), (.067, .038), GRAPHITE),
        visual('head', (.034, 0, .596), (.198, .263, .172), WHITE, mesh=mesh),
        visual('visor', (.12, 0, .6), (.045, .235, .127), '.006 .016 .036', mesh=mesh),
        # camera_link + the RGB sensor offset: optical centre (.149, 0, .587).
        visual('bezel', (.143, 0, .59), (.016, .012), STEEL, '0 1.97 0'),
        visual('lens', (.149, 0, .587), (.011, .005), '.008 .04 .10', '0 1.97 0'),
    ]
    for s in (-1, 1):
        parts.extend([
            visual(f'eye{s}', (.143, s*.061, .609), (.006, .018, .048), CYAN, mesh=mesh),
            visual(f'ear{s}', (.018, s*.13, .595), (.044, .014), BLUE, '1.571 0 0'),
            visual(f'cap{s}', (.018, s*.138, .595), (.032, .006), WHITE, '1.571 0 0'),
            visual(f'side{s}', (-.06, s*.086, .322), (.028, .006, .177), BLUE, mesh=mesh),
        ])
    return '\n'.join(parts)


def wheel(side):
    # Attach the tyre and hub to the existing rotating wheel link.
    return '\n'.join([
        visual('tyre', (0, side*.144, .023), (.033, .018), '.016 .022 .032', '1.571 0 0'),
        visual('rim', (0, side*.153, .023), (.022, .004), STEEL, '1.571 0 0'),
        visual('hub', (0, side*.155, .023), (.011, .004), BLUE, '1.571 0 0'),
    ])


def floor(width, height, home):
    x, y = home['x'], home['y']
    parts = [visual('floor', (0, 0, 0), (width, height, .002), '.67 .72 .77'),
             visual('parking_pad', (x, y, .001), (.64, .56, .002), STEEL)]
    for s in (-1, 1):
        parts.append(visual(f'guide{s}', (x, y+s*.234, .002), (.56, .018, .002), WHITE))
    return '<model name="lab_floor"><static>true</static><link name="floor">' + '\n'.join(parts) + '</link></model>'


def furniture(kind, dx, dy, z):
    if kind in ('desk', 'table', 'shelf'):
        parts = [visual('cabinet', (0, 0, -.016), (dx, dy, z-.032), STEEL),
                 visual('worktop', (0, 0, .114), (dx, dy, .032), '.79 .55 .32')]
        for j in (-1, 1):
            parts.append(visual(f'drawer{j}', (j*dx/4, -dy/2, -.015), (dx/2-.018, .006, .202), WHITE))
            parts.append(visual(f'pull{j}', (j*dx/4, -dy/2-.006, .03), (.15, .012, .018), GRAPHITE))
        if kind == 'shelf':
            for side in (-1, 1):
                parts.append(visual(f'side{side}', (side*(dx/2-.02), 0, .5), (.04, dy, 1), STEEL))
            parts.append(visual('upper', (0, 0, .9), (dx, dy, .04), WHITE))
        if kind == 'desk':
            parts.extend([
                visual('stand', (.43, .135, .21), (.05, .05, .16), STEEL),
                visual('display', (.43, .135, .386), (.46, .034, .278), GRAPHITE),
                visual('screen', (.43, .116, .39), (.428, .005, .234), '.06 .28 .54'),
                visual('keyboard', (.43, -.077, .14), (.35, .13, .02), GRAPHITE),
            ])
    elif kind == 'cabinet':
        parts = [visual('storage', (0, 0, 0), (dx, dy, z), STEEL),
                 visual('top', (0, 0, .58), (dx, dy, .045), WHITE)]
        for j in (-1, 0, 1):
            parts.append(visual(f'locker{j}', (j*dx/3, -dy/2, 0), (dx/3-.018, .008, 1.09), WHITE))
            parts.append(visual(f'handle{j}', (j*dx/3+.21, -dy/2-.01, .04), (.025, .02, .19), GRAPHITE))
    else:
        parts = [visual('wall', (0, 0, 0), (dx, dy, z), '.67 .75 .84'),
                 visual('stripe', (0, 0, .32), (dx+.003, dy+.003, .085), BLUE),
                 visual('rail', (0, 0, .59), (dx+.008, dy+.008, .025), STEEL)]
    return '\n'.join(parts)
