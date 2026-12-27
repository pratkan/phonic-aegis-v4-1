"""Stage 5A: Resumable RTX 3050 Cycles OptiX multi-shot renderer for Hex-37 digital twin."""
import argparse
import json
import math
import sys
import time
from pathlib import Path
import bpy
from mathutils import Vector

SHELL_SPECS = [
    ("-12.0", (0.08, 0.72, 1.00), 0.05, 0.36, 1.9),
    ("-6.0",  (1.00, 0.45, 0.08), 0.08, 0.52, 2.7),
    ("-3.0",  (1.00, 0.90, 0.42), 0.14, 0.75, 3.8),
]


def set_col_visible(col, visible: bool):
    col.hide_render = not visible
    col.hide_viewport = not visible


def aim_camera(cam, loc, target, lens_mm=45.0):
    cam.data.type = "PERSP"
    cam.data.lens = lens_mm
    cam.location = Vector(loc)
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = 0.002
    cam.data.clip_end = 10.0


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def lerp_vec(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def configure_optix(scene, samples=32, adaptive_thresh=0.030, persistent=False):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    cprefs = bpy.context.preferences.addons["cycles"].preferences
    for dt in ("OPTIX", "CUDA"):
        try:
            cprefs.compute_device_type = dt
            cprefs.get_devices()
            if any(d.type == dt for d in cprefs.devices):
                for d in cprefs.devices:
                    d.use = (d.type == dt)
                break
        except Exception:
            pass
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = adaptive_thresh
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
    scene.render.use_persistent_data = persistent


def find_tex_node(mat_name: str):
    mat = bpy.data.materials.get(mat_name)
    assert mat and mat.node_tree, f"Material missing: {mat_name}"
    node = next((n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE"), None)
    assert node is not None, f"TEX_IMAGE node missing in {mat_name}"
    return node


def swap_image(tex_node, png_path: Path):
    old_img = tex_node.image
    img = bpy.data.images.load(str(png_path), check_existing=False)
    img.alpha_mode = "STRAIGHT"
    tex_node.image = img
    if old_img and old_img != img and old_img.users == 0:
        bpy.data.images.remove(old_img)


def make_fresnel_shell_mat(name, color, base_alpha, rim_alpha, strength, fresnel_blend=0.42):
    old = bpy.data.materials.get(name)
    if old:
        return old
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


def replace_rb_shells(rb_col, shell_mats, entry, assets: Path):
    for o in list(rb_col.objects):
        if o.type == "MESH" and o.name.startswith("Shell_RB_"):
            me = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)
    for lv_key, _, _, _, _ in SHELL_SPECS:
        rel = entry["files"].get(lv_key)
        if not rel:
            continue
        before = set(bpy.data.objects)
        bpy.ops.wm.ply_import(filepath=str(assets / rel), forward_axis="Y", up_axis="Z")
        created = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        if not created:
            continue
        obj = created[0]
        for c in list(obj.users_collection):
            c.objects.unlink(obj)
        rb_col.objects.link(obj)
        tag = f"m{int(abs(float(lv_key))):02d}dB"
        obj.name = f"Shell_RB_{tag}"
        for poly in obj.data.polygons:
            poly.use_smooth = True
        obj.data.materials.clear()
        obj.data.materials.append(shell_mats[lv_key])
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = False
        if hasattr(obj, "visible_diffuse"):
            obj.visible_diffuse = False


def render_if_needed(scene, out_path: Path, force=False):
    if not force and out_path.exists() and out_path.stat().st_size > 15000:
        return 0.0, True
    scene.render.filepath = str(out_path)
    t0 = time.perf_counter()
    bpy.ops.render.render(write_still=True)
    return time.perf_counter() - t0, False


def main():
    argv = sys.argv
    args_raw = argv[argv.index("--") + 1:] if "--" in argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("sim")
    ap.add_argument("--mode", choices=["check", "full"], default="check")
    ap.add_argument("--samples", type=int, default=32)
    ap.add_argument("--ac-stride", type=int, default=2)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only-shot", choices=["all", "1", "2", "3"], default="all")
    opts = ap.parse_args(args_raw)

    sim = Path(opts.sim)
    assets = sim / "04_blender_assets"
    frames_root = assets / "frames"
    manifest = json.loads((assets / "asset_manifest.json").read_text())

    bpy.ops.wm.open_mainfile(filepath=str(assets / "hex37_stack_master.blend"))
    sc = bpy.context.scene
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.use_file_extension = True
    sc.render.resolution_percentage = 100

    cam = sc.camera
    em_root = bpy.data.objects["EMITTER_ROOT"]
    base_em_loc = em_root.location.copy()
    nuts = [o for o in bpy.data.objects if o.name.startswith("Nut_Top_")]
    base_nut_locs = {o.name: o.location.copy() for o in nuts}

    ac_col = bpy.data.collections["Acoustic_Regime_AC"]
    rb_col = bpy.data.collections["Acoustic_Regime_B"]
    tex_ac_xz = find_tex_node("Mat_AC_XZ")
    tex_ac_xy = find_tex_node("Mat_AC_XY")
    tex_rb_xz = find_tex_node("Mat_RB_XZ")
    shell_mats = {
        lv: make_fresnel_shell_mat(f"Mat_Live_RB_m{int(abs(float(lv))):02d}dB", rgb, ba, ra, st)
        for lv, rgb, ba, ra, st in SHELL_SPECS
    }

    rac = manifest["regime_ac"]
    rb = manifest["regime_b"]
    ac_indices = list(range(0, rac["n_frames"], opts.ac_stride))
    if ac_indices[-1] != rac["n_frames"] - 1:
        ac_indices.append(rac["n_frames"] - 1)
    (frames_root / "shot2_k_indices.json").write_text(json.dumps(ac_indices), encoding="utf-8")

    # ---- CHECK MODE: 6 key frames @ 960x540 to verify framing & motion before full run ----
    if opts.mode == "check":
        chk_dir = frames_root / "check"
        chk_dir.mkdir(parents=True, exist_ok=True)
        sc.render.resolution_x, sc.render.resolution_y = 960, 540
        configure_optix(sc, samples=opts.samples, persistent=False)

        # Shot 1: exploded & mated
        set_col_visible(ac_col, False)
        set_col_visible(rb_col, False)
        for tag, dz, loc, tgt in [
            ("chk_s1_exploded.png", 0.026, (0.145, -0.155, 0.032), (0.0, 0.0, -0.008)),
            ("chk_s1_mated.png",    0.000, (0.130, -0.145, 0.052), (0.0, 0.0, -0.013)),
        ]:
            em_root.location = base_em_loc + Vector((0.0, 0.0, dz))
            for n in nuts:
                n.location = base_nut_locs[n.name] + Vector((0.0, 0.0, dz))
            aim_camera(cam, loc, tgt, lens_mm=48.0)
            dt, _ = render_if_needed(sc, chk_dir / tag, force=True)
            print(f"[CHECK] {tag}: {dt:.2f} s", flush=True)

        # Shot 2: AC turn-on / steady / post-kill
        em_root.location = base_em_loc.copy()
        for n in nuts:
            n.location = base_nut_locs[n.name].copy()
        set_col_visible(ac_col, True)
        set_col_visible(rb_col, False)
        aim_camera(cam, (0.185, -0.225, 0.140), (0.012, 0.0, 0.055), lens_mm=45.0)
        for tag, k in [
            ("chk_s2_steady.png", 280),
            ("chk_s2_kill.png",   460),
        ]:
            swap_image(tex_ac_xz, assets / rac["xz_dir"] / rac["xz_pattern"].format(idx=k))
            swap_image(tex_ac_xy, assets / rac["xy_dir"] / rac["xy_pattern"].format(idx=k))
            dt, _ = render_if_needed(sc, chk_dir / tag, force=True)
            print(f"[CHECK] {tag} (k={k}, t={rac['t_us'][k]:.1f} us): {dt:.2f} s", flush=True)

        # Shot 3: RB -15 deg & +15 deg
        set_col_visible(ac_col, False)
        set_col_visible(rb_col, True)
        aim_camera(cam, (0.48, -0.82, 0.38), (0.02, 0.0, 0.30), lens_mm=38.0)
        for tag, ri in [
            ("chk_s3_m15.png", 0),
            ("chk_s3_p15.png", 179),
        ]:
            replace_rb_shells(rb_col, shell_mats, rb["shells"][ri], assets)
            swap_image(tex_rb_xz, assets / rb["xz_dir"] / rb["xz_pattern"].format(idx=ri))
            dt, _ = render_if_needed(sc, chk_dir / tag, force=True)
            print(f"[CHECK] {tag} ({rb['angles_deg'][ri]:+.2f} deg): {dt:.2f} s", flush=True)
        print("CHECK_OK")
        return

    # ---- FULL MODE: 1920x1080 Cycles OptiX ----
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    t_all = time.perf_counter()

    # Shot 1: Hardware Exploded-to-Mated Reveal (120 frames)
    if opts.only_shot in ("all", "1"):
        s1_dir = frames_root / "shot1_hw_reveal"
        s1_dir.mkdir(parents=True, exist_ok=True)
        set_col_visible(ac_col, False)
        set_col_visible(rb_col, False)
        configure_optix(sc, samples=opts.samples, persistent=False)
        n1 = 120
        for fi in range(n1):
            p_close = ease_out_cubic(min(1.0, fi / 78.0))
            dz = 0.026 * (1.0 - p_close)
            em_root.location = base_em_loc + Vector((0.0, 0.0, dz))
            for n in nuts:
                n.location = base_nut_locs[n.name] + Vector((0.0, 0.0, dz))
            t_cam = ease_out_cubic(fi / float(n1 - 1))
            cloc = lerp_vec((0.155, -0.150, 0.024), (0.125, -0.145, 0.058), t_cam)
            ctgt = lerp_vec((0.0, 0.0, -0.006), (0.0, 0.0, -0.013), t_cam)
            aim_camera(cam, cloc, ctgt, lens_mm=48.0)
            dt, skipped = render_if_needed(sc, s1_dir / f"s1_{fi:04d}.png", force=opts.force)
            if (fi + 1) % 20 == 0 or fi == 0 or fi == n1 - 1:
                print(f"  [SHOT 1] {fi+1}/{n1} {'(cached)' if skipped else f'{dt:.2f} s'} | elapsed {(time.perf_counter()-t_all)/60:.1f} min", flush=True)

    # Reset mated stack
    em_root.location = base_em_loc.copy()
    for n in nuts:
        n.location = base_nut_locs[n.name].copy()

    # Shot 2: Regime A+C k-Wave Slow-Mo (persistent_data=True for fast static-PCB GPU loops!)
    if opts.only_shot in ("all", "2"):
        s2_dir = frames_root / "shot2_ac_kwave"
        s2_dir.mkdir(parents=True, exist_ok=True)
        set_col_visible(ac_col, True)
        set_col_visible(rb_col, False)
        configure_optix(sc, samples=opts.samples, persistent=True)
        n2 = len(ac_indices)
        for fi, k in enumerate(ac_indices):
            t_cam = ease_out_cubic(fi / float(max(1, n2 - 1)))
            cloc = lerp_vec((0.198, -0.242, 0.148), (0.172, -0.210, 0.132), t_cam)
            aim_camera(cam, cloc, (0.012, 0.0, 0.056), lens_mm=45.0)
            swap_image(tex_ac_xz, assets / rac["xz_dir"] / rac["xz_pattern"].format(idx=k))
            swap_image(tex_ac_xy, assets / rac["xy_dir"] / rac["xy_pattern"].format(idx=k))
            dt, skipped = render_if_needed(sc, s2_dir / f"s2_{fi:04d}.png", force=opts.force)
            if (fi + 1) % 30 == 0 or fi == 0 or fi == n2 - 1:
                print(f"  [SHOT 2] {fi+1}/{n2} (k={k}) {'(cached)' if skipped else f'{dt:.2f} s'} | elapsed {(time.perf_counter()-t_all)/60:.1f} min", flush=True)

    # Shot 3: Regime B 3D Steering Sweep (-15 -> +15 deg, locked tripod camera for clean ping-pong)
    if opts.only_shot in ("all", "3"):
        s3_dir = frames_root / "shot3_rb_sweep"
        s3_dir.mkdir(parents=True, exist_ok=True)
        set_col_visible(ac_col, False)
        set_col_visible(rb_col, True)
        configure_optix(sc, samples=opts.samples, persistent=False)
        aim_camera(cam, (0.48, -0.82, 0.38), (0.02, 0.0, 0.30), lens_mm=38.0)
        n3 = rb["n_angles"]
        for ri in range(n3):
            out_png = s3_dir / f"s3_{ri:04d}.png"
            if not opts.force and out_png.exists() and out_png.stat().st_size > 15000:
                continue
            replace_rb_shells(rb_col, shell_mats, rb["shells"][ri], assets)
            swap_image(tex_rb_xz, assets / rb["xz_dir"] / rb["xz_pattern"].format(idx=ri))
            dt, _ = render_if_needed(sc, out_png, force=True)
            if (ri + 1) % 30 == 0 or ri == 0 or ri == n3 - 1:
                print(f"  [SHOT 3] {ri+1}/{n3} ({rb['angles_deg'][ri]:+.2f} deg) {dt:.2f} s | elapsed {(time.perf_counter()-t_all)/60:.1f} min", flush=True)

    print(f"STAGE_5A_OK in {(time.perf_counter()-t_all)/60:.2f} min")


if __name__ == "__main__":
    main()
