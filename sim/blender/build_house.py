"""Build a 3D scene of the closed poultry house and render stills.

Run:  blender.exe -b --python build_house.py -- <out_dir>
House: closed, no end fans, ventilation via high side windows,
one open space split into software sectors, one ESP32 node per sector at bird level.
"""
import bpy, math, random, sys, os
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = argv[0] if argv else os.path.join(os.path.dirname(__file__), "out")
os.makedirs(OUT, exist_ok=True)
random.seed(7)

# ---------------- dimensions (metres) ----------------
L, W = 30.0, 12.0          # house length (x) and width (y): 30 m, 3 sections of 10 m (15 Dec design)
WALL_H = 3.0               # eave height
RIDGE_H = 4.6
SECTORS = 3
WIN_N = 9                  # windows per side wall: 3 per section (no fans: the windows ventilate)
WIN_W, WIN_H, WIN_Z = 2.6, 1.0, 1.7   # big hopper windows: size, sill height (top at 2.7 m)
NODE_Z = 0.3               # ESP32 node at bird level (<=30 cm)

# ---------------- reset ----------------
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

def mat(name, color, rough=0.8, emit=None, alpha=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = 4.0
    if alpha < 1:
        b.inputs["Alpha"].default_value = alpha
        try:
            m.surface_render_method = "BLENDED"
        except AttributeError:
            m.blend_method = "BLEND"
    return m

M = {
    "litter": mat("litter", (0.55, 0.42, 0.25), 1.0),
    "wall": mat("wall", (0.85, 0.84, 0.80)),
    "roof": mat("roof", (0.45, 0.47, 0.50), 0.5),
    "glass": mat("glass", (0.35, 0.65, 0.95), 0.05, alpha=0.55),
    "frame": mat("frame", (0.25, 0.25, 0.27), 0.4),
    "metal": mat("metal", (0.7, 0.7, 0.72), 0.3),
    "heater": mat("heater", (0.15, 0.15, 0.15), 0.6),
    "chick": mat("chick", (1.0, 0.82, 0.25), 0.9),
    "esp": mat("esp", (0.05, 0.35, 0.15), 0.4),
    "led": mat("led", (0.1, 1, 0.3), emit=(0.1, 1, 0.3)),
    "post": mat("post", (0.3, 0.3, 0.3)),
    "line": mat("line", (0.95, 0.75, 0.1), emit=(0.95, 0.75, 0.1)),
    "red": mat("red", (0.9, 0.15, 0.1), 0.5),
    "label": mat("label", (1, 1, 1), emit=(1, 1, 1)),
    "air": mat("air", (0.0, 0.35, 1.0), 0.3, emit=(0.0, 0.25, 1.0)),
}

def box(name, loc, size, m, coll=None):
    bpy.ops.mesh.primitive_cube_add(location=loc)
    o = bpy.context.object
    o.name = name
    o.scale = (size[0] / 2, size[1] / 2, size[2] / 2)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(m)
    return o

def cyl(name, loc, r, h, m, rot=(0, 0, 0), verts=24):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=r, depth=h, location=loc, rotation=rot)
    o = bpy.context.object
    o.name = name
    o.data.materials.append(m)
    return o

def text(body, loc, size, m, rot=(math.radians(90), 0, 0)):
    bpy.ops.object.text_add(location=loc, rotation=rot)
    t = bpy.context.object
    t.data.body = body
    t.data.size = size
    t.data.align_x = "CENTER"
    t.data.extrude = 0.02
    t.data.materials.append(m)
    return t

# ---------------- floor / litter ----------------
box("Floor", (0, 0, -0.05), (L, W, 0.1), M["litter"])
bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, -0.1))
g = bpy.context.object; g.scale = (L * 3, W * 8, 1); g.name = "Ground"
g.data.materials.append(mat("ground", (0.35, 0.42, 0.25)))

# ---------------- walls with window openings ----------------
T = 0.2
def side_wall(y, name):
    # solid wall = lower part + upper strip + piers between windows
    box(f"{name}_low", (0, y, WIN_Z / 2), (L, T, WIN_Z), M["wall"])
    top = WIN_Z + WIN_H
    box(f"{name}_top", (0, y, (top + WALL_H) / 2), (L, T, WALL_H - top), M["wall"])
    spacing = L / WIN_N
    xs = [-L / 2 + spacing * (i + 0.5) for i in range(WIN_N)]
    edges = [-L / 2] + [v for x in xs for v in (x - WIN_W / 2, x + WIN_W / 2)] + [L / 2]
    for i in range(0, len(edges), 2):
        a, b = edges[i], edges[i + 1]
        box(f"{name}_pier{i}", ((a + b) / 2, y, WIN_Z + WIN_H / 2), (b - a, T, WIN_H), M["wall"])
    for i, x in enumerate(xs):
        # tilted-open hopper window (bottom-hinged, opening inward) = ventilation
        bpy.ops.mesh.primitive_cube_add(location=(x, y, WIN_Z))
        p = bpy.context.object
        p.name = f"{name}_win{i}"
        p.scale = (WIN_W / 2 - 0.05, 0.02, WIN_H / 2)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        p.data.materials.append(M["glass"])
        # move geometry so pivot is at bottom edge, then tilt in
        for v in p.data.vertices:
            v.co.z += WIN_H / 2
        p.rotation_euler.x = math.radians(-30 if y < 0 else 30)
        box(f"{name}_sill{i}", (x, y, WIN_Z - 0.03), (WIN_W, T + 0.06, 0.06), M["frame"])
        box(f"{name}_head{i}", (x, y, WIN_Z + WIN_H + 0.03), (WIN_W, T + 0.06, 0.06), M["frame"])
        # fresh-air arrow: enters over the tilted sash, heads up/inward under the roof
        inward = 1 if y < 0 else -1
        ang = math.radians(-75 * inward)  # tilt arrow axis from +z toward the house centre
        start = Vector((x, y + inward * 0.25, WIN_Z + WIN_H - 0.05))
        dirv = Vector((0, inward * math.cos(math.radians(15)), math.sin(math.radians(15))))
        mid = start + dirv * 0.6
        cyl(f"{name}_air{i}", mid, 0.05, 1.2, M["air"], rot=(ang, 0, 0), verts=10)
        bpy.ops.mesh.primitive_cone_add(vertices=12, radius1=0.14, depth=0.3,
                                        location=start + dirv * 1.35, rotation=(ang, 0, 0))
        hd = bpy.context.object; hd.name = f"{name}_airhead{i}"; hd.data.materials.append(M["air"])
    return xs

side_wall(-W / 2, "WallS")
win_xs = side_wall(W / 2, "WallN")

# end walls: CLOSED, no fans. One end has a service door only.
def gable(x, name, door=False):
    box(f"{name}", (x, 0, WALL_H / 2), (T, W, WALL_H), M["wall"])
    # triangular gable
    verts = [(x - T / 2, -W / 2, WALL_H), (x - T / 2, W / 2, WALL_H), (x - T / 2, 0, RIDGE_H),
             (x + T / 2, -W / 2, WALL_H), (x + T / 2, W / 2, WALL_H), (x + T / 2, 0, RIDGE_H)]
    faces = [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (2, 5, 3, 0)]
    me = bpy.data.meshes.new(name + "_gable"); me.from_pydata(verts, [], faces)
    ob = bpy.data.objects.new(name + "_gable", me); scene.collection.objects.link(ob)
    me.materials.append(M["wall"])
    if door:
        box(f"{name}_door", (x + (0.12 if x < 0 else -0.12), 0, 1.1), (0.06, 2.0, 2.2), M["frame"])

gable(-L / 2, "EndWest", door=True)
gable(L / 2, "EndEast")

# ---------------- roof (south half only, so we can look inside) ----------------
slope = math.atan2(RIDGE_H - WALL_H, W / 2)
rl = math.hypot(W / 2, RIDGE_H - WALL_H) + 0.4
r = box("Roof_N", (0, W / 4, (WALL_H + RIDGE_H) / 2 + 0.05), (L + 0.6, rl, 0.06), M["roof"])
r.rotation_euler.x = -slope
# trusses for the open half
NT = int(L / 4) + 1
for i in range(NT):
    x = -L / 2 + 2 + i * (L - 4) / (NT - 1)
    t = box(f"Truss{i}", (x, -W / 4, (WALL_H + RIDGE_H) / 2), (0.08, rl - 0.4, 0.12), M["metal"])
    t.rotation_euler.x = slope

# ---------------- sectors: software zones on one open floor ----------------
sec_len = L / SECTORS
for s in range(SECTORS):
    x0 = -L / 2 + s * sec_len
    cx = x0 + sec_len / 2
    if s > 0:  # dashed virtual boundary on the litter
        for k in range(24):
            y = -W / 2 + 0.25 + k * (W - 0.5) / 23
            box(f"SecLine{s}_{k}", (x0, y, 0.005), (0.08, 0.25, 0.01), M["line"])
    # floating sector label
    text(f"SECTOR {s + 1}", (cx + sec_len * 0.12, -W * 0.05, 0.02), 1.6, M["label"], rot=(0, 0, 0))

    # ESP32 node at bird level, on a short post near sector centre, away from heater
    nx, ny = cx + sec_len * 0.22, -W * 0.18
    cyl(f"NodePost{s}", (nx, ny, NODE_Z / 2), 0.025, NODE_Z, M["post"], verts=12)
    box(f"ESP32_S{s + 1}", (nx, ny, NODE_Z + 0.06), (0.16, 0.10, 0.12), M["esp"])
    box(f"ESP32_LED{s + 1}", (nx, ny - 0.051, NODE_Z + 0.1), (0.02, 0.01, 0.02), M["led"])
    # small wifi glow sphere so nodes read from far away
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.14, location=(nx, ny, NODE_Z + 0.06))
    halo = bpy.context.object; halo.name = f"NodeHalo{s + 1}"
    halo.data.materials.append(mat(f"halo{s}", (0.1, 1, 0.3), emit=(0.1, 1, 0.3), alpha=0.25))
    text(f"ESP32 #{s + 1}", (nx, ny, NODE_Z + 0.55), 0.22, M["led"], rot=(math.radians(80), 0, 0))

    # coal heater (soba) with flue pipe up through roof
    hx, hy = cx, 0                  # in the middle of the section, between the feed and water lines
    cyl(f"Heater{s}", (hx, hy, 0.45), 0.35, 0.9, M["heater"])
    cyl(f"Flue{s}", (hx, hy, (0.9 + RIDGE_H + 0.6) / 2), 0.07, RIDGE_H + 0.6 - 0.9, M["metal"], verts=12)

# ---------------- feeder + drinker lines along the house ----------------
# 3 feed lines with a pan every 0.75 m, and 3 drinker lines, alternating across the width;
# the stoves stand on the centre line (y = 0) with 1.5 m clear on each side.
FEED_Y = (-4.5, -1.5, 3.0)
WATER_Y = (-3.0, 1.5, 4.5)
NPAN = int((L - 3) / 0.75) + 1
for y in FEED_Y:
    cyl("FeedLine", (0, y, 0.55), 0.03, L - 2, M["metal"], rot=(0, math.radians(90), 0), verts=8)
    for i in range(NPAN):
        x = -L / 2 + 1.5 + i * (L - 3) / (NPAN - 1)
        cyl("FeedPan", (x, y, 0.08), 0.17, 0.08, M["red"], verts=16)
        cyl("FeedDrop", (x, y, 0.32), 0.03, 0.46, M["metal"], verts=6)
for y in WATER_Y:
    cyl("WaterLine", (0, y, 0.35), 0.02, L - 2, M["metal"], rot=(0, math.radians(90), 0), verts=8)

# ---------------- birds (instanced low-poly spheres) ----------------
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.06, location=(0, 0, -50))
bird = bpy.context.object; bird.name = "BirdProto"
bird.scale = (1.3, 1, 0.9); bird.data.materials.append(M["chick"])
bcoll = bpy.data.collections.new("Birds"); scene.collection.children.link(bcoll)
for s in range(SECTORS):
    x0 = -L / 2 + s * sec_len
    hx = x0 + sec_len / 2 - sec_len * 0.15
    for i in range(450):
        # cluster loosely around heater ring
        a = random.uniform(0, 2 * math.pi); d = abs(random.gauss(2.8, 1.8)) + 0.6
        x = min(max(hx + math.cos(a) * d * 1.4, x0 + 0.3), x0 + sec_len - 0.3)
        y = min(max(math.sin(a) * d, -W / 2 + 0.3), W / 2 - 0.3)
        inst = bpy.data.objects.new(f"b{s}_{i}", bird.data)
        inst.location = (x, y, 0.06); inst.rotation_euler.z = random.uniform(0, 6.28)
        inst.scale = bird.scale
        bcoll.objects.link(inst)

# ---------------- lighting ----------------
bpy.ops.object.light_add(type="SUN", location=(0, -20, 30))
sun = bpy.context.object; sun.data.energy = 3.5
sun.rotation_euler = (math.radians(50), 0, math.radians(-30))
# airflow hint: light shafts through windows are implied; add interior area lights
for s in range(SECTORS):
    cx = -L / 2 + (s + 0.5) * sec_len
    bpy.ops.object.light_add(type="AREA", location=(cx, 0, WALL_H - 0.2))
    a = bpy.context.object; a.data.energy = 800; a.data.size = 4

world = bpy.data.worlds.new("World"); scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.62, 0.75, 0.9, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.8

# ---------------- render settings ----------------
for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
    try:
        scene.render.engine = eng; break
    except TypeError:
        continue
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
scene.render.image_settings.file_format = "PNG"
try:
    scene.view_settings.view_transform = "AgX"
except TypeError:
    pass

def shoot(name, loc, target, lens=24):
    bpy.ops.object.camera_add(location=loc)
    cam = bpy.context.object; cam.name = "Cam_" + name; cam.data.lens = lens
    d = Vector(target) - Vector(loc)
    cam.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    scene.render.filepath = os.path.join(OUT, name + ".png")
    bpy.ops.render.render(write_still=True)
    return cam

shoot("01_overview", (-8, -42, 30), (0, 0, 0), lens=32)
shoot("02_inside_sector", (-14, -5.2, 1.6), (6, 1.5, 0.6), lens=20)
shoot("03_esp32_node", (-17.6, -3.4, 0.75), (-19.2, -2.16, 0.4), lens=28)
shoot("04_windows", (-4.5, 1.5, 1.7), (-1.5, 6, 2.6), lens=22)

bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "poultry_house.blend"))
print("DONE ->", OUT)




