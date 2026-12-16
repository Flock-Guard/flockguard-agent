"""Export the house from build_house.py as a glTF binary (.glb) for the 3D viewer.

    "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" -b --python export_glb.py -- <out.glb>

Runs build_house.py only up to its birds section (no static birds: the viewer draws
moving chicks), skips lights, cameras and renders, then exports. Object names are kept
(WallN_win3, Heater0, ESP32_S1 ...) so the viewer can move windows and light heaters.
"""
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out = argv[0] if argv else os.path.join(HERE, "..", "twin", "viewer3d", "house.glb")

src = open(os.path.join(HERE, "build_house.py"), encoding="utf-8-sig").read()
cut = src.index("# ---------------- birds")
code = src[:cut]
sys.argv = [sys.argv[0], "--", os.path.join(HERE, "out")]
exec(compile(code, "build_house.py", "exec"), {"__name__": "build_house"})

# text labels become meshes so they export (sector names on the floor, node tags)
for ob in list(bpy.data.objects):
    if ob.type == "FONT":
        bpy.context.view_layer.objects.active = ob
        for o in bpy.context.selected_objects:
            o.select_set(False)
        ob.select_set(True)
        try:
            bpy.ops.object.convert(target="MESH")
        except RuntimeError:
            bpy.data.objects.remove(ob)

os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
bpy.ops.export_scene.gltf(filepath=os.path.abspath(out), export_format="GLB", export_yup=True, export_apply=True)
print("EXPORTED ->", os.path.abspath(out))
