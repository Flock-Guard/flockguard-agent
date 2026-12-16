"""Printable parts for the FlockGuard mock-up (hardware/mockup), as STL files in millimetres.

    blender -b --python hardware/mockup/stl/make_stl.py            # writes the .stl files next to this script
    blender -b --python hardware/mockup/stl/make_stl.py -- --preview   # also renders preview.png

Every part is built from simple solids with exact booleans, checked to be watertight (manifold),
and placed flat on the print bed (z = 0). Change the sizes below and run again.
The stove is NOT printed: the 10 W lamp inside it is hotter than PLA can take; use a metal tin can.
"""
import math
import os
import sys

import bmesh
import bpy

OUT = os.path.dirname(os.path.abspath(__file__))
PREVIEW = "--preview" in sys.argv

# ---------------- sizes (mm) ----------------
BEAM = 10.0          # ridge beam section (10 x 10 wooden strip)
FIT = 0.6            # clearance for parts that slide on something
TUBE_OD = 6.0        # silicone water tube
ROLLER_OD = 12.0     # curtain roller tube
M3 = 3.3             # M3 clearance hole
M25 = 2.7            # M2.5 clearance hole


# ---------------- helpers ----------------
def _new(name, obj):
    obj.name = name
    return obj


def cube(name, sx, sy, sz, x=0, y=0, z=0):
    """Box with its min corner at (x, y, z)."""
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x + sx / 2, y + sy / 2, z + sz / 2))
    o = bpy.context.active_object
    o.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(scale=True)
    return _new(name, o)


def cyl(name, r, h, x=0, y=0, z=0, axis="Z", v=64, r2=None):
    """Cylinder (or cone if r2) starting at (x, y, z) along +axis."""
    if r2 is None:
        bpy.ops.mesh.primitive_cylinder_add(vertices=v, radius=r, depth=h)
    else:
        bpy.ops.mesh.primitive_cone_add(vertices=v, radius1=r, radius2=r2, depth=h)
    o = bpy.context.active_object
    if axis == "Z":
        o.location = (x, y, z + h / 2)
    elif axis == "X":
        o.rotation_euler = (0, math.pi / 2, 0)
        o.location = (x + h / 2, y, z)
    else:  # Y
        o.rotation_euler = (math.pi / 2, 0, 0)
        o.location = (x, y + h / 2, z)
    bpy.ops.object.transform_apply(location=True, rotation=True)
    return _new(name, o)


def sphere(name, r, x=0, y=0, z=0, sx=1, sy=1, sz=1):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=r, location=(x, y, z))
    o = bpy.context.active_object
    o.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(location=True, scale=True)
    return _new(name, o)


def boolean(target, tool, op):
    m = target.modifiers.new("b", "BOOLEAN")
    m.operation = op
    m.object = tool
    m.solver = "EXACT"
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=m.name)
    bpy.data.objects.remove(tool, do_unlink=True)
    return target


def union(target, *tools):
    for t in tools:
        boolean(target, t, "UNION")
    return target


def cut(target, *tools):
    for t in tools:
        boolean(target, t, "DIFFERENCE")
    return target


def clean(o):
    """Merge close vertices and recalc normals so slicers get a clean solid."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(o.data)
    bm.free()
    return o


def report(o):
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bad = sum(1 for e in bm.edges if not e.is_manifold)
    dims = o.dimensions
    bm.free()
    return bad, (round(dims.x, 1), round(dims.y, 1), round(dims.z, 1))


def on_back(o):
    """Turn a part so its flat back (the y = 0 face) lies on the print bed."""
    o.rotation_euler = (math.pi / 2, 0, 0)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.ops.object.transform_apply(rotation=True)
    return o


def to_bed(o):
    """Centre the part on x/y and put its lowest point at z = 0."""
    vs = [o.matrix_world @ v.co for v in o.data.vertices]
    minx, maxx = min(v.x for v in vs), max(v.x for v in vs)
    miny, maxy = min(v.y for v in vs), max(v.y for v in vs)
    minz = min(v.z for v in vs)
    for v in o.data.vertices:
        v.co.x -= (minx + maxx) / 2
        v.co.y -= (miny + maxy) / 2
        v.co.z -= minz
    return o


def beam_clip(name, y0=0.0, z0=0.0):
    """A block with a square hole that slides onto the 10 x 10 ridge beam (beam along X)."""
    w = BEAM + FIT
    blk = cube(name, 14, w + 4, w + 4, -7, y0, z0)
    return cut(blk, cube(name + "_h", 16, w, w, -8, y0 + 2, z0 + 2))


# ---------------- parts ----------------
PARTS = []   # (object, filename, count, note)


def part(fn):
    PARTS.append(fn)
    return fn


@part
def chick():
    body = sphere("chick", 9, 0, 0, 8.5, 1.15, 0.9, 0.95)
    head = sphere("h", 5.6, 7.5, 0, 17.5)
    beak = cyl("bk", 1.7, 4.5, 12.5, 0, 17.5, axis="X", v=24, r2=0.2)
    tail = cyl("tl", 3.0, 5, -14, 0, 11, axis="X", v=24, r2=0.6)
    union(body, head, beak, tail)
    cut(body, cube("flat", 60, 60, 20, -30, -30, -20 + 0.8))   # flat base for printing
    body.location.z -= 0.8
    bpy.ops.object.transform_apply(location=True)
    return body, "chick.stl", 18, "PLA, 0.12 mm layers, no supports (small overhang under the beak is fine)"


@part
def bell_drinker():
    pan = cyl("bell_drinker", 23, 7, v=96)
    cut(pan, cyl("t", 20, 7, z=2, v=96))                       # water trough
    bell = cyl("b", 19, 24, z=2, r2=5, v=96)
    barb = cyl("bb", TUBE_OD / 2 + 0.3, 9, z=26, v=48)
    ring = cyl("br", TUBE_OD / 2 + 1.0, 1.6, z=31, v=48, r2=TUBE_OD / 2 + 0.3)
    union(pan, bell, barb, ring)
    cut(pan, cyl("ch", 1.6, 33, z=3, v=32),                      # water channel down the middle
        cyl("out1", 1.3, 22, -11, 0, 3.6, axis="X", v=24),       # two exits into the trough
        cyl("out2", 1.3, 22, 0, -11, 3.6, axis="Y", v=24))
    return pan, "bell_drinker.stl", 2, "PETG (water), 4 walls, 30 % infill; the silicone tube pushes onto the top barb"


@part
def tube_feeder():
    pan = cyl("tube_feeder", 21, 6, v=96)
    cut(pan, cyl("t", 18, 6, z=2, v=96))
    tube = cyl("tb", 10, 44, z=2, v=64)
    cut(tube, cyl("ti", 8.2, 44, z=2, v=64))
    for a in (0.0, math.pi / 2):                                 # 4 windows at the bottom so feed reaches the pan
        _rot_cut(tube, a)
    bar = cube("bar", 20, 3, 3, -10, -1.5, 43)
    cut(bar, cyl("hole", 1.2, 4, 0, -2, 44.5, axis="Y", v=24))
    union(pan, tube, bar)
    return pan, "tube_feeder.stl", 4, "PLA, no supports; hang it from a ridge hook with a string through the top bar"


def _rot_cut(target, angle):
    w = cube("win", 6, 24, 5, -3, -12, 2)
    w.rotation_euler.z = angle
    bpy.ops.object.select_all(action="DESELECT")
    w.select_set(True)
    bpy.context.view_layer.objects.active = w
    bpy.ops.object.transform_apply(rotation=True)
    cut(target, w)
    return True


@part
def sensor_tower():
    base = cube("sensor_tower", 44, 44, 3, -22, -22, 0)
    for sx in (-17, 17):
        for sy in (-17, 17):
            cut(base, cyl("s", M3 / 2, 4, sx, sy, -0.5, v=24))
    post = cube("p", 10, 10, 92, -5, -5, 3)
    # SCD41 plate on the front (−Y), centre at 50 mm: slotted M2.5 holes fit most breakout boards
    plate = cube("pl", 30, 2.5, 24, -15, -7.5, 38)
    for sx in (-10, 10):
        cut(plate, cube("sl", M25, 4, 7, sx - M25 / 2, -8, 46.5))
    # MQ-137 ring on the side (+X) at 70 mm: the Ø20 sensor can slides in
    ring = cyl("r", 13, 8, 18, 0, 66, v=96)
    cut(ring, cyl("ri", 10.3, 8, 18, 0, 66, v=96))
    arm = cube("a", 6, 6, 8, 5, -3, 66)
    union(base, post, plate, ring, arm)
    return base, "sensor_tower.stl", 2, "PLA, supports only under the MQ ring arm; SCD41 at 50 mm, MQ-137 at 70 mm (bird height)"


@part
def mister_cup():
    wall = cube("mister_cup", 60, 3, 52, -30, 0, 0)
    for sx in (-20, 20):
        cut(wall, cyl("s", M3 / 2, 4, sx, -0.5, 44, axis="Y", v=24))
    shelf = cube("sh", 60, 47, 3, -30, 0, 0)
    cup = cyl("c", 22, 42, 0, 26, 0, v=96)
    cut(cup, cyl("ci", 20, 42, 0, 26, 3, v=96),              # water
        cyl("disc", 10.4, 2, 0, 26, 2, v=64),                # seat for a Ø20 ultrasonic disc
        cube("cable", 4, 6, 4, -2, 44, 39))                  # notch over the rim for the disc cable
    union(wall, shelf, cup)
    return wall, "mister_cup.stl", 2, "PETG (water), 4 walls, print upright; screw to the back wall from inside"


@part
def fan_hanger_40():
    plate = cube("fan_hanger_40", 44, 3, 44, -22, 0, 0)
    stem = cube("st", 6, 6, 53, -3, 0.2, 42)                   # ends inside the clip's 2 mm floor (no shared faces)
    clip = beam_clip("cl", 0, 94)
    union(plate, stem, clip)
    cut(plate, cyl("air", 19, 5, 0, -1, 22, axis="Y", v=96))   # holes last, on the finished solid
    for sx in (-16, 16):                                       # 40 mm fan: M3 holes 32 mm apart
        for sz in (6, 38):
            cut(plate, cyl("m", M3 / 2, 5, sx, -1, sz, axis="Y", v=32))
    on_back(plate)
    return plate, "fan_hanger_40.stl", 2, "PLA, print lying on its back (flat face down); slide onto the ridge beam before fitting the beam"


@part
def ridge_hook():
    clip = beam_clip("ridge_hook", 0, 10)
    tab = cube("t", 6, 4, 12, -3, 0, 0)
    cut(tab, cyl("h", 1.6, 6, 0, -1, 4, axis="Y", v=24))
    union(clip, tab)
    on_back(clip)
    return clip, "ridge_hook.stl", 6, "PLA; strings for the 4 feeders and 2 spares"


@part
def pipe_clip():
    feet = cube("pipe_clip", 22, 8, 1.6, -11, -4, 0)
    arch = cyl("a", TUBE_OD / 2 + 2.2, 8, 0, -4, 0, axis="Y", v=64)
    cut(arch, cyl("ai", TUBE_OD / 2 + 0.3, 10, 0, -5, 0, axis="Y", v=64),
        cube("lower", 20, 12, 10, -10, -6, -10))
    union(feet, arch)
    return feet, "pipe_clip.stl", 8, "PLA; glue to the floor over the Ø6 water tube"


# ---- curtain mechanism (outside the walls, needed for the roll-up curtains) ----
@part
def roller_bracket():
    plate = cube("roller_bracket", 24, 3, 30, -12, 0, 0)
    for sz in (6, 24):
        cut(plate, cyl("s", M3 / 2, 4, 0, -0.5, sz, axis="Y", v=24))
    boss = cyl("b", 10, 14, 0, 0, 15, axis="Y", v=64)
    cut(boss, cyl("bi", ROLLER_OD / 2 + 0.4, 16, 0, -1, 15, axis="Y", v=64))
    union(plate, boss)
    on_back(plate)
    return plate, "roller_bracket.stl", 4, "PLA; holds the free end of each Ø12 roller tube"


@part
def roller_coupling():
    disc = cyl("roller_coupling", 11.5, 3, v=96)
    cut(disc, cyl("c", 3.5, 4, z=-0.5, v=48))                  # access to the horn screw
    for k in range(4):                                         # holes to screw/glue onto a round servo horn
        a = k * math.pi / 2 + math.pi / 4
        cut(disc, cyl("h%d" % k, 0.8, 4, 7 * math.cos(a), 7 * math.sin(a), -0.5, v=16))
    sock = cyl("s", ROLLER_OD / 2 + 2.4, 12, z=3, v=64)
    cut(sock, cyl("si", ROLLER_OD / 2 + 0.25, 12, z=3, v=64))
    union(disc, sock)
    return disc, "roller_coupling.stl", 4, "PETG, 100 % infill; joins the FS90R round horn to the roller tube (glue the tube in)"


@part
def servo_mount():
    plate = cube("servo_mount", 42, 3, 30, -21, 0, 0)
    cut(plate, cube("w", 23.4, 4, 12.8, -11.7, -0.5, 8.6))     # FS90R / SG90 body window
    for sx in (-13.75, 13.75):
        cut(plate, cyl("e", 1.0, 4, sx, -0.5, 15, axis="Y", v=24))   # ear screws, 27.5 mm apart
    flange = cube("f", 42, 14, 3, -21, 0, 0)
    for sx in (-15, 15):
        cut(flange, cyl("s", M3 / 2, 4, sx, 8, -0.5, v=24))
    union(plate, flange)
    on_back(plate)
    return plate, "servo_mount.stl", 4, "PLA; screws to the wall at the roller end, the servo sits in the window"


@part
def limit_switch_mount():
    base = cube("limit_switch_mount", 26, 14, 3, -13, 0, 0)
    for sx in (-9, 9):
        cut(base, cyl("s", M3 / 2, 4, sx, 4, -0.5, v=24))
    post = cube("p", 22, 3, 14, -11, 11, 0)
    for sx in (-4.75, 4.75):
        cut(post, cyl("h", 1.15, 4, sx, 10.5, 8, axis="Y", v=24))   # micro switch holes 9.5 mm apart
    union(base, post)
    return base, "limit_switch_mount.stl", 4, "PLA; at the sill of each window, the curtain's weight bar presses the switch"


# ---------------- build, check, export ----------------
def main():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    rows = []
    built = []
    for fn in PARTS:
        o, fname, count, note = fn()
        to_bed(clean(o))
        bad, dims = report(o)
        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        bpy.ops.wm.stl_export(filepath=os.path.join(OUT, fname), export_selected_objects=True,
                              global_scale=1.0, use_scene_unit=False, apply_modifiers=True, ascii_format=False)
        rows.append((fname, count, dims, bad, note))
        built.append(o)
        print(f"PART {fname:24s} x{count:<3d} {dims[0]:6.1f} x {dims[1]:6.1f} x {dims[2]:6.1f} mm  non-manifold edges: {bad}")
    if PREVIEW:
        render_preview(built)
    return rows


def render_preview(objs):
    x = 0.0
    for i, o in enumerate(objs):
        o.location = (x + o.dimensions.x / 2, (i % 2) * 70, 0)
        x += o.dimensions.x + 18
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "SINGLE"
    scene.display.shading.single_color = (0.85, 0.55, 0.25)
    scene.render.resolution_x, scene.render.resolution_y = 1800, 700
    scene.render.film_transparent = False
    world = bpy.data.worlds.new("w") if not scene.world else scene.world
    scene.world = world
    bpy.ops.object.camera_add(location=(x / 2, -260, 210), rotation=(math.radians(55), 0, 0))
    cam = bpy.context.active_object
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = x * 1.02
    scene.camera = cam
    scene.render.filepath = os.path.join(OUT, "preview.png")
    bpy.ops.render.render(write_still=True)


main()
