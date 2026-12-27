"""Stage 3B + 4: Build Hex-37 stacked master .blend, verify clearances, render proofs & bench."""
import json
import math
import sys
import time
from pathlib import Path
import numpy as np
import bpy
import bmesh
from mathutils import Vector, Euler


def ensure_collection(name, parent=None):
    if name in bpy.data.collections:
        col = bpy.data.collections[name]
    else:
        col = bpy.data.collections.new(name)
        (parent or bpy.context.scene.collection).children.link(col)
    return col


def link_exclusively(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


def mesh_world_verts(obj):
    me = obj.data
    nv = len(me.vertices)
    if nv == 0:
        return np.empty((0, 3), dtype=np.float32)
    buf = np.empty(nv * 3, dtype=np.float32)
    me.vertices.foreach_get("co", buf)
    pts = buf.reshape((-1, 3))
    mw = np.array(obj.matrix_world, dtype=np.float32)
    return pts @ mw[:3, :3].T + mw[:3, 3]


def collection_bounds(objs):
    vs = [mesh_world_verts(o) for o in objs if o.type == "MESH"]
    vs = [v for v in vs if len(v) > 0]
    if not vs:
        return None
    V = np.vstack(vs)
    return V.min(axis=0), V.max(axis=0), V


def find_pcb_slab(objs, label):
    """Find the ~90x90x1.6 mm FR-4 board slab object to anchor true top/bottom copper faces."""
    cands = []
    for o in objs:
        if o.type != "MESH":
            continue
        v = mesh_world_verts(o)
        if len(v) == 0:
            continue
        mn, mx = v.min(axis=0), v.max(axis=0)
        sp = mx - mn
        if sp[0] > 0.080 and sp[1] > 0.080 and 0.0010 <= sp[2] <= 0.0025:
            score = sp[0] * sp[1]
            if "pcb" in o.name.lower() or "soldermask" in o.name.lower():
                score *= 2.0
            cands.append((score, o, mn, mx, sp))
    assert cands, f"Could not identify PCB slab inside {label}!"
    cands.sort(key=lambda x: x[0], reverse=True)
    _, best, mn, mx, sp = cands[0]
    print(f"[{label} slab] name={best.name} | span_mm=({sp[0]*1e3:.2f}, {sp[1]*1e3:.2f}, {sp[2]*1e3:.3f}) | z=({mn[2]*1e3:.3f}..{mx[2]*1e3:.3f}) mm")
    return best, mn, mx


def import_board_glb(glb_path: Path, col_name: str, root_name: str):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    bpy.context.view_layer.update()
    created = [o for o in bpy.data.objects if o not in before]
    col = ensure_collection(col_name)
    root = bpy.data.objects.new(root_name, None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.015
    col.objects.link(root)
    for o in created:
        link_exclusively(o, col)
        if o.parent is None:
            o.parent = root
    bpy.context.view_layer.update()
    return root, created, col


def enhance_kicad_materials():
    """Preserve real KiCad colors while giving FR-4 mask subtle clearcoat & metal cans satin sheen."""
    touched = 0
    for mat in bpy.data.materials:
        if not mat.node_tree:
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if not bsdf:
            continue
        bc = tuple(bsdf.inputs["Base Color"].default_value[:3])
        met = float(bsdf.inputs["Metallic"].default_value)
        rough = float(bsdf.inputs["Roughness"].default_value)
        lum = 0.2126 * bc[0] + 0.7152 * bc[1] + 0.0722 * bc[2]
        # Metal parts (MA40S4S aluminum cans, copper/gold pads, shields): tighten roughness for crisp highlights
        if met > 0.55:
            bsdf.inputs["Roughness"].default_value = min(rough, 0.26)
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.1
            touched += 1
        # Dark soldermask / IC epoxy: subtle satin clearcoat catches rim light nicely
        elif lum < 0.18 and met < 0.2:
            bsdf.inputs["Roughness"].default_value = max(0.32, min(rough, 0.48))
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.28
                bsdf.inputs["Coat Roughness"].default_value = 0.22
            touched += 1
        # Matte white silkscreen: prevent blown highlights
        elif lum > 0.75 and met < 0.2:
            bsdf.inputs["Roughness"].default_value = 0.65
            touched += 1
    print(f"[Materials] refined {touched} KiCad PBR shaders (total={len(bpy.data.materials)})")


def make_pbr_mat(name, color, metallic=0.0, roughness=0.35, coat=0.0):
    mat = bpy.data.materials.new(name)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
    return mat


def make_emissive_rgba_mat(name, img_path: Path, strength: float = 3.2):
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    emi = nt.nodes.new("ShaderNodeEmission")
    emi.inputs["Strength"].default_value = strength
    tex = nt.nodes.new("ShaderNodeTexImage")
    img = bpy.data.images.load(str(img_path), check_existing=True)
    img.alpha_mode = "STRAIGHT"
    tex.image = img
    tex.extension = "CLIP"
    tex.interpolation = "Linear"
    nt.links.new(tex.outputs["Color"], emi.inputs["Color"])
    nt.links.new(tex.outputs["Alpha"], mix.inputs["Fac"])
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(emi.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat, tex


def make_fresnel_shell_mat(name, color, base_alpha=0.10, rim_alpha=0.58, strength=2.6, fresnel_blend=0.42):
    mat = bpy.data.materials.new(name)
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    if hasattr(mat, "use_backface_culling"):
        mat.use_backface_culling = False
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mix = nt.nodes.new("ShaderNodeMixShader")
    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    emi = nt.nodes.new("ShaderNodeEmission")
    emi.inputs["Color"].default_value = (*color, 1.0)
    emi.inputs["Strength"].default_value = strength
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = fresnel_blend
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value = 0.0
    ramp.inputs["From Max"].default_value = 1.0
    ramp.inputs["To Min"].default_value = base_alpha
    ramp.inputs["To Max"].default_value = rim_alpha
    nt.links.new(lw.outputs["Facing"], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], mix.inputs["Fac"])
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(emi.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def create_textured_quad(name, p00, p10, p11, p01, mat, col):
    """Create quad with exact UV mapping: p00=(0,0) bottom-left, p11=(1,1) top-right."""
    me = bpy.data.meshes.new(name + "_mesh")
    me.from_pydata([p00, p10, p11, p01], [], [(0, 1, 2, 3)])
    uv_layer = me.uv_layers.new(name="UVMap")
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for li, uv in enumerate(uvs):
        uv_layer.data[li].uv = uv
    me.update()
    obj = bpy.data.objects.new(name, me)
    obj.data.materials.append(mat)
    if hasattr(obj, "visible_shadow"):
        obj.visible_shadow = False
    if hasattr(obj, "visible_diffuse"):
        obj.visible_diffuse = False
    col.objects.link(obj)
    return obj


def add_cylinder(name, loc, radius, height, verts, mat, col, bevel_w=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=verts,
        radius1=radius, radius2=radius, depth=height,
    )
    if bevel_w > 0.0:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=bevel_w, segments=2, affect="EDGES", clamp_overlap=True)
    me = bpy.data.meshes.new(name + "_mesh")
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.data.materials.append(mat)
    col.objects.link(obj)
    return obj


def set_col_visible(col, visible: bool):
    col.hide_render = not visible
    col.hide_viewport = not visible


def aim_camera(cam, loc, target, ortho_scale=None, lens_mm=50.0):
    cam.location = Vector(loc)
    direction = Vector(target) - Vector(loc)
    up_axis = "Y"
    cam.rotation_euler = direction.to_track_quat("-Z", up_axis).to_euler()
    if ortho_scale is not None:
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = ortho_scale
    else:
        cam.data.type = "PERSP"
        cam.data.lens = lens_mm
    cam.data.clip_start = 0.002
    cam.data.clip_end = 10.0


def add_area_light(name, loc, target, energy, size, color, col):
    ldata = bpy.data.lights.new(name, type="AREA")
    ldata.energy = energy
    ldata.shape = "RECTANGLE"
    ldata.size = size[0]
    ldata.size_y = size[1]
    ldata.color = color
    lobj = bpy.data.objects.new(name, ldata)
    lobj.location = Vector(loc)
    lobj.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    col.objects.link(lobj)
    return lobj


def configure_cycles_optix(scene, samples=32):
    try:
        bpy.ops.preferences.addon_enable(module="cycles")
    except Exception:
        pass
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    cprefs = bpy.context.preferences.addons["cycles"].preferences
    active_dev = []
    for dt in ("OPTIX", "CUDA"):
        try:
            cprefs.compute_device_type = dt
            cprefs.get_devices()
            devs = [d for d in cprefs.devices if d.type == dt]
            if devs:
                for d in cprefs.devices:
                    d.use = (d.type == dt)
                    if d.use:
                        active_dev.append(f"{d.type}:{d.name}")
                break
        except Exception as e:
            print(f"[Cycles device probe {dt} failed]: {e}")
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.025
    scene.cycles.use_denoising = True
    scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    try:
        scene.cycles.denoiser = "OPTIX"
    except Exception:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 3
    scene.cycles.transparent_max_bounces = 12
    print(f"[Cycles configured] devices={active_dev} | denoiser={scene.cycles.denoiser} | samples={samples}")


def configure_eevee(scene, samples=32):
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = samples
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = True
    if hasattr(scene.eevee, "use_shadows"):
        scene.eevee.use_shadows = True
    print(f"[EEVEE configured] samples={samples} | raytracing={getattr(scene.eevee, 'use_raytracing', 'n/a')}")


def configure_color(scene):
    for vt in ("AgX", "Filmic", "Standard"):
        try:
            scene.view_settings.view_transform = vt
            break
        except Exception:
            continue
    for lk in ("AgX - Medium High Contrast", "Medium High Contrast", "None"):
        try:
            scene.view_settings.look = lk
            break
        except Exception:
            continue
    scene.view_settings.exposure = 0.0
    print(f"[Color mgmt] transform={scene.view_settings.view_transform} | look={scene.view_settings.look}")


def import_ply_auto_oriented(ply_path: Path, col):
    """Import binary PLY and auto-detect whether Y-up conversion rotated Z-up VTI data."""
    before = set(bpy.data.objects)
    bpy.ops.wm.ply_import(filepath=str(ply_path), forward_axis="Y", up_axis="Z")
    bpy.context.view_layer.update()
    created = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    assert created, f"No mesh imported from {ply_path}"
    obj = created[0]
    link_exclusively(obj, col)
    v = mesh_world_verts(obj)
    mn, mx = v.min(axis=0), v.max(axis=0)
    # Regime B shell must span Z up toward ~0.85..0.90 m!
    if mx[2] < 0.009 or mn[2] < -0.05:
        print(f"[PLY axis check] mx_z={mx[2]:.3f} m < 0.50 m, retrying default importer axes")
        bpy.data.objects.remove(obj, do_unlink=True)
        before = set(bpy.data.objects)
        bpy.ops.wm.ply_import(filepath=str(ply_path))
        bpy.context.view_layer.update()
        created = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        obj = created[0]
        link_exclusively(obj, col)
        v = mesh_world_verts(obj)
        mn, mx = v.min(axis=0), v.max(axis=0)
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj, mn, mx, v


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    sim = Path(args[0])
    assets = sim / "04_blender_assets"
    proofs = assets / "proofs"
    proofs.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((assets / "asset_manifest.json").read_text())

    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.use_file_extension = True

    # World: dark charcoal studio
    world = bpy.data.worlds.new("StudioWorld")
    sc.world = world
    wnt = world.node_tree
    bg = next(n for n in wnt.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.012, 0.018, 0.028, 1.0)
    bg.inputs["Strength"].default_value = 0.7

    # ---- 1. Import both real KiCad 9.0 GLBs ----
    em_root, em_objs, em_col = import_board_glb(assets / manifest["hardware"]["emitter_glb"], "Hardware_Emitter", "EMITTER_ROOT")
    ca_root, ca_objs, ca_col = import_board_glb(assets / manifest["hardware"]["carrier_glb"], "Hardware_Carrier", "CARRIER_ROOT")
    enhance_kicad_materials()

    # Measure PCB slabs & MA40S4S acoustic face in raw imported coords
    _, em_slab_mn, em_slab_mx = find_pcb_slab(em_objs, "Emitter")
    _, ca_slab_mn, ca_slab_mx = find_pcb_slab(ca_objs, "Carrier")
    em_cx, em_cy = 0.5 * (em_slab_mn[0] + em_slab_mx[0]), 0.5 * (em_slab_mn[1] + em_slab_mx[1])
    ca_cx, ca_cy = 0.5 * (ca_slab_mn[0] + ca_slab_mx[0]), 0.5 * (ca_slab_mn[1] + ca_slab_mx[1])

    ma40_objs = [o for o in em_objs if o.type == "MESH" and "ma40s4s" in o.name.lower()]
    assert len(ma40_objs) == 37, f"Expected 37 ma40s4s meshes, found {len(ma40_objs)}"
    ma40_z_top = max(float(mesh_world_verts(o)[:, 2].max()) for o in ma40_objs)
    print(f"[MA40S4S raw check] count={len(ma40_objs)} | raw_z_top={ma40_z_top*1e3:.3f} mm | slab_top={em_slab_mx[2]*1e3:.3f} mm | can_protrusion={(ma40_z_top-em_slab_mx[2])*1e3:.3f} mm")

    # Lock (0,0,0) = exact center of 37-element acoustic emission face!
    stack_gap_m = float(manifest["hardware"]["stack_gap_m"])
    em_root.location = Vector((-em_cx, -em_cy, -ma40_z_top))
    bpy.context.view_layer.update()

    em_pcb_top_z = float(em_slab_mx[2] - ma40_z_top)
    em_pcb_bot_z = float(em_slab_mn[2] - ma40_z_top)
    ca_shift_z = (em_pcb_bot_z - stack_gap_m) - float(ca_slab_mx[2])
    ca_root.location = Vector((-ca_cx, -ca_cy, ca_shift_z))
    bpy.context.view_layer.update()

    ca_pcb_top_z = float(ca_slab_mx[2] + ca_shift_z)
    ca_pcb_bot_z = float(ca_slab_mn[2] + ca_shift_z)

    # ---- 2. Sub-millimeter registration & mechanical clearance audit ----
    gl_xy = []
    for o in ma40_objs:
        v = mesh_world_verts(o)
        gl_xy.append((0.5 * (v[:, 0].min() + v[:, 0].max()), 0.5 * (v[:, 1].min() + v[:, 1].max())))
    gl_xy = np.array(gl_xy)
    ref_xy = np.array([[t["x_m"], t["y_m"]] for t in manifest["hardware"]["transducers_m"]])
    errs_mm = [float(np.min(np.linalg.norm(gl_xy - r, axis=1)) * 1e3) for r in ref_xy]
    print(f"[Registration proof] 37x MA40S4S GLB vs hex37_coords.json: max_err={max(errs_mm):.4f} mm | mean_err={np.mean(errs_mm):.4f} mm")
    assert max(errs_mm) < 0.25, f"Transducer registration failed: max_err={max(errs_mm):.4f} mm"

    em_mn, em_mx, _ = collection_bounds(em_objs)
    ca_mn, ca_mx, _ = collection_bounds(ca_objs)
    c100_objs = [o for o in em_objs if o.type == "MESH" and ("cp_elec" in o.name.lower() or "c100" in o.name.lower())]
    em_bot_lowest = float(em_mn[2])
    ca_top_highest = float(ca_mx[2])
    print(
        f"[Stack Z audit (z=0 = MA40S4S acoustic face)]\n"
        f"  Emitter PCB : {em_pcb_bot_z*1e3:+.3f} .. {em_pcb_top_z*1e3:+.3f} mm (thick={(em_pcb_top_z-em_pcb_bot_z)*1e3:.3f} mm)\n"
        f"  Emitter lowest vertex (C100) : {em_bot_lowest*1e3:+.3f} mm\n"
        f"  Measured inter-board gap     : {(em_pcb_bot_z-ca_pcb_top_z)*1e3:.3f} mm (spec {stack_gap_m*1e3:.3f} mm)\n"
        f"  Carrier PCB : {ca_pcb_bot_z*1e3:+.3f} .. {ca_pcb_top_z*1e3:+.3f} mm (thick={(ca_pcb_top_z-ca_pcb_bot_z)*1e3:.3f} mm)\n"
        f"  Carrier highest vertex       : {ca_top_highest*1e3:+.3f} mm\n"
        f"  Global Z clearance (em_min - ca_max): {(em_bot_lowest-ca_top_highest)*1e3:+.3f} mm\n"
        f"  Carrier lowest vertex        : {ca_mn[2]*1e3:+.3f} mm\n"
        f"  C100 mesh hits               : {[o.name for o in c100_objs]}"
    )

    # Check direct XY projection overlap between Emitter-bottom (C100) and Carrier-top tall components
    if c100_objs:
        c_mn, c_mx, _ = collection_bounds(c100_objs)
        facing_hits = []
        for o in ca_objs:
            if o.type != "MESH":
                continue
            ov = mesh_world_verts(o)
            if len(ov) == 0:
                continue
            omn, omx = ov.min(axis=0), ov.max(axis=0)
            if omx[2] <= ca_pcb_top_z + 0.0002:
                continue
            if omn[0] < c_mx[0] and omx[0] > c_mn[0] and omn[1] < c_mx[1] and omx[1] > c_mn[1]:
                clr_mm = (c_mn[2] - omx[2]) * 1e3
                facing_hits.append((clr_mm, o.name, (omx[2] - ca_pcb_top_z) * 1e3))
        facing_hits.sort()
        print(f"[C100 direct-XY facing clearance] worst 5: {[(round(float(c),2), n, round(float(h),2)) for c, n, h in facing_hits[:5]]}")
        ca_tall = []
        for o in ca_objs:
            if o.type != "MESH":
                continue
            ov = mesh_world_verts(o)
            if len(ov) == 0:
                continue
            h_mm = float((ov[:, 2].max() - ca_pcb_top_z) * 1e3)
            if h_mm > 2.5:
                ca_tall.append((round(h_mm, 2), o.name, round(float(ov[:, 2].max() * 1e3), 2)))
        ca_tall.sort(reverse=True)
        print(f"[Carrier top tallest parts (>2.5 mm)] {ca_tall[:6]}")

    # ---- 3. M2.5 Brass Standoffs, Stainless Screws/Nuts & Dark Bench Plate ----
    hw_col = ensure_collection("Hardware_Standoffs_And_Bench")
    mat_brass = make_pbr_mat("Brass_Standoff_M25", (0.78, 0.57, 0.22), metallic=1.0, roughness=0.22)
    mat_steel = make_pbr_mat("Steel_Socket_M25", (0.72, 0.74, 0.77), metallic=1.0, roughness=0.20)
    mat_bench = make_pbr_mat("Anodized_Optical_Bench", (0.045, 0.052, 0.065), metallic=0.35, roughness=0.42, coat=0.15)
    mat_rubber = make_pbr_mat("Rubber_Isolation_Foot", (0.025, 0.027, 0.032), metallic=0.0, roughness=0.78)

    bench_top_z = float(ca_mn[2]) - 0.0055  # 5.5 mm clearance under lowest carrier-bottom component
    foot_h = ca_pcb_bot_z - bench_top_z
    for h in manifest["hardware"]["mounting_holes_m"]:
        hx, hy, href = h["x_m"], h["y_m"], h["ref"]
        # M2.5 hex brass spacer (4.5 mm across flats -> R = 2.60 mm) spanning exact 14.5 mm gap
        add_cylinder(
            f"Standoff_Hex_{href}",
            (hx, hy, ca_pcb_top_z + 0.5 * stack_gap_m),
            radius=0.0045 / math.sqrt(3.0),
            height=stack_gap_m, verts=6, mat=mat_brass, col=hw_col, bevel_w=0.00018,
        )
        # Low-profile M2.5 stainless nut on top of Emitter PCB
        add_cylinder(
            f"Nut_Top_{href}",
            (hx, hy, em_pcb_top_z + 0.0009),
            radius=0.0024, height=0.0018, verts=6, mat=mat_steel, col=hw_col, bevel_w=0.00015,
        )
        # Lower brass/rubber support foot resting cleanly on bench plate
        add_cylinder(
            f"Foot_{href}",
            (hx, hy, bench_top_z + 0.5 * foot_h),
            radius=0.0032, height=foot_h, verts=24, mat=mat_brass, col=hw_col, bevel_w=0.0002,
        )
        add_cylinder(
            f"Foot_Pad_{href}",
            (hx, hy, bench_top_z + 0.0008),
            radius=0.0044, height=0.0016, verts=24, mat=mat_rubber, col=hw_col,
        )

    # Dark anodized circular test-rig base plate + subtle studio floor extending smoothly
    add_cylinder(
        "Bench_Plinth",
        (0.0, 0.0, bench_top_z - 0.004),
        radius=0.064, height=0.008, verts=96, mat=mat_bench, col=hw_col, bevel_w=0.0008,
    )
    add_cylinder(
        "Studio_Floor",
        (0.0, 0.0, bench_top_z - 0.0085),
        radius=1.80, height=0.001, verts=64,
        mat=make_pbr_mat("Studio_Matte_Floor", (0.015, 0.019, 0.026), metallic=0.1, roughness=0.68),
        col=hw_col,
    )

    # ---- 4. Acoustic Field Overlays ----
    # 4A: Regime A+C k-Wave XZ & XY planes (sample steady steered frame ~336 us -> idx 280)
    ac_col = ensure_collection("Acoustic_Regime_AC")
    rac = manifest["regime_ac"]
    ac_idx = 280
    xz_b = rac["xz_bounds_m"]  # [x0, x1, z0, z1]
    ac_xz_png = assets / rac["xz_dir"] / rac["xz_pattern"].format(idx=ac_idx)
    mat_ac_xz, _ = make_emissive_rgba_mat("Mat_AC_XZ", ac_xz_png, strength=3.4)
    create_textured_quad(
        "Plane_AC_XZ",
        (xz_b[0], 0.0, xz_b[2]), (xz_b[1], 0.0, xz_b[2]),
        (xz_b[1], 0.0, xz_b[3]), (xz_b[0], 0.0, xz_b[3]),
        mat_ac_xz, ac_col,
    )
    xy_b = rac["xy_bounds_m"]  # [x0, x1, y0, y1]
    xy_z = float(rac["xy_z_m"])
    ac_xy_png = assets / rac["xy_dir"] / rac["xy_pattern"].format(idx=ac_idx)
    mat_ac_xy, _ = make_emissive_rgba_mat("Mat_AC_XY", ac_xy_png, strength=2.6)
    create_textured_quad(
        "Plane_AC_XY",
        (xy_b[0], xy_b[2], xy_z), (xy_b[1], xy_b[2], xy_z),
        (xy_b[1], xy_b[3], xy_z), (xy_b[0], xy_b[3], xy_z),
        mat_ac_xy, ac_col,
    )

    # 4B: Regime B +15 deg (steer_0179) 3D nested Fresnel shells + XZ plane
    rb_col = ensure_collection("Acoustic_Regime_B")
    rb = manifest["regime_b"]
    rb_idx = 179
    shell_specs = [
        ("-12.0", (0.08, 0.72, 1.00), 0.05, 0.36, 1.9),
        ("-6.0",  (1.00, 0.45, 0.08), 0.08, 0.52, 2.7),
        ("-3.0",  (1.00, 0.90, 0.42), 0.14, 0.75, 3.8),
    ]
    for lv_key, rgb, ba, ra, st in shell_specs:
        rel = rb["shells"][rb_idx]["files"][lv_key]
        if not rel:
            continue
        obj, smn, smx, sv = import_ply_auto_oriented(assets / rel, rb_col)
        obj.name = f"Shell_RB_{lv_key.replace('-', 'm').replace('.0', '')}dB"
        obj.data.materials.clear()
        obj.data.materials.append(make_fresnel_shell_mat(f"Mat_{obj.name}", rgb, ba, ra, st))
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = False
        if hasattr(obj, "visible_diffuse"):
            obj.visible_diffuse = False
        x_all = float(sv[:, 0].mean())
        hi = sv[sv[:, 2] >= 0.15] if smx[2] > 0.16 else sv[sv[:, 2] >= float(np.percentile(sv[:, 2], 80))]
        x_hi = float(hi[:, 0].mean())
        z_hi = float(hi[:, 2].mean())
        print(f"[RB PLY proof @ steer_0179 (+15 deg) {lv_key}dB] z=({smn[2]:.3f}..{smx[2]:.3f}) m | x_all={x_all:+.3f} m | upper(z~{z_hi:.2f}m)_x_mean={x_hi:+.3f} m")
        if lv_key == "-12.0":
            assert smn[2] >= 0.009 and smx[2] > 0.25 and x_hi > 0.03, f"PLY orientation failed: z=({smn[2]:.3f}..{smx[2]:.3f}), x_hi={x_hi:+.3f}"

    rb_b = rb["xz_bounds_m"]
    rb_xz_png = assets / rb["xz_dir"] / rb["xz_pattern"].format(idx=rb_idx)
    mat_rb_xz, _ = make_emissive_rgba_mat("Mat_RB_XZ", rb_xz_png, strength=1.5)
    create_textured_quad(
        "Plane_RB_XZ",
        (rb_b[0], 0.0, rb_b[2]), (rb_b[1], 0.0, rb_b[2]),
        (rb_b[1], 0.0, rb_b[3]), (rb_b[0], 0.0, rb_b[3]),
        mat_rb_xz, rb_col,
    )

    # ---- 5. Studio 3-Point Lighting + Main Camera ----
    rig_col = ensure_collection("Studio_Rig")
    add_area_light("Key_FrontRight", (0.28, -0.26, 0.24), (0.0, 0.0, -0.015), energy=9.5, size=(0.24, 0.24), color=(0.94, 0.96, 1.00), col=rig_col)
    add_area_light("Rim_BackLeft_Cyan", (-0.26, 0.24, 0.14), (0.0, 0.0, -0.010), energy=6.5, size=(0.22, 0.14), color=(0.62, 0.88, 1.00), col=rig_col)
    add_area_light("Fill_LowSide", (0.16, -0.18, -0.015), (0.0, 0.0, -0.015), energy=2.4, size=(0.14, 0.06), color=(1.00, 0.90, 0.78), col=rig_col)

    cdata = bpy.data.cameras.new("MainCamera")
    cam = bpy.data.objects.new("MainCamera", cdata)
    rig_col.objects.link(cam)
    sc.camera = cam

    configure_color(sc)
    configure_cycles_optix(sc, samples=32)

    # Save master .blend with AC visible & RB hidden as clean default
    set_col_visible(ac_col, True)
    set_col_visible(rb_col, False)
    aim_camera(cam, (0.195, -0.235, 0.145), (0.012, 0.0, 0.055), lens_mm=45.0)
    blend_path = assets / "hex37_stack_master.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    print(f"BLEND_SAVED: {blend_path}")

    # ---- 6. Render 4-View Alignment Proofs + Regime B Shell Proof (960x540 @ 32 spp OptiX) ----
    sc.render.resolution_x = 960
    sc.render.resolution_y = 540
    sc.render.resolution_percentage = 100
    z_stack_mid = 0.5 * (em_pcb_top_z + ca_pcb_bot_z)

    proof_specs = [
        ("proof_01_top.png", False, False, (0.0, 0.0, 0.30), (0.0, 0.0, 0.0), 0.145, 50.0),
        ("proof_02_side_xz.png", True, False, (0.0, -0.35, 0.075), (0.0, 0.0, 0.075), 0.255, 50.0),
        ("proof_03_side_yz.png", False, False, (0.35, 0.0, z_stack_mid), (0.0, 0.0, z_stack_mid), 0.118, 50.0),
        ("proof_04_hero_ac.png", True, False, (0.195, -0.235, 0.145), (0.012, 0.0, 0.055), None, 45.0),
        ("proof_05_hero_rb.png", False, True, (0.48, -0.82, 0.38), (0.06, 0.0, 0.32), None, 38.0),
    ]
    for fname, show_ac, show_rb, cloc, ctgt, oscale, lens in proof_specs:
        set_col_visible(ac_col, show_ac)
        set_col_visible(rb_col, show_rb)
        aim_camera(cam, cloc, ctgt, ortho_scale=oscale, lens_mm=lens)
        sc.render.filepath = str(proofs / fname)
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        print(f"  [PROOF] {fname} rendered in {time.perf_counter()-t0:.2f} s")

    # ---- 7. Stage 4: 1920x1080 Engine Speed/Quality Benchmark on Hero AC Frame ----
    set_col_visible(ac_col, True)
    set_col_visible(rb_col, False)
    aim_camera(cam, (0.195, -0.235, 0.145), (0.012, 0.0, 0.055), lens_mm=45.0)
    sc.render.resolution_x = 1920
    sc.render.resolution_y = 1080

    bench = {}
    for label, fn in [
        ("optix_32spp", lambda: configure_cycles_optix(sc, 32)),
        ("optix_64spp", lambda: configure_cycles_optix(sc, 64)),
        ("eevee_32spp", lambda: configure_eevee(sc, 32)),
    ]:
        fn()
        sc.render.filepath = str(proofs / f"bench_{label}.png")
        t0 = time.perf_counter()
        bpy.ops.render.render(write_still=True)
        dt = time.perf_counter() - t0
        bench[label] = round(dt, 2)
        print(f"  [BENCH 1080p] {label}: {dt:.2f} s/frame (900 frames ≈ {dt*900/60:.1f} min)")

    (assets / "engine_bench.json").write_text(json.dumps(bench, indent=2), encoding="utf-8")
    print("STAGE_3B_4_OK")


if __name__ == "__main__":
    main()
