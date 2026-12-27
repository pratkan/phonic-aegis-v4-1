"""Stage 3A: Probe live Blender 5.3.1 API, RTX 3050 Cycles/EEVEE, GLB bounds/axes & PLY import."""
import json
import sys
from pathlib import Path
import numpy as np
import bpy


def clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def enum_ids(rna_obj, prop_name):
    try:
        return [it.identifier for it in rna_obj.bl_rna.properties[prop_name].enum_items]
    except Exception as e:
        return [f"ERR: {e}"]


def inspect_mesh_collection(objs):
    meshes = [o for o in objs if o.type == "MESH"]
    all_v = []
    n_tris = 0
    mats = set()
    for o in meshes:
        me = o.data
        nv = len(me.vertices)
        if nv == 0:
            continue
        buf = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", buf)
        pts = buf.reshape((-1, 3))
        mw = np.array(o.matrix_world, dtype=np.float32)
        pts_w = pts @ mw[:3, :3].T + mw[:3, 3]
        all_v.append(pts_w)
        n_tris += sum(max(0, len(p.vertices) - 2) for p in me.polygons)
        for slot in o.material_slots:
            if slot.material:
                mats.add(slot.material.name)
    if not all_v:
        return {"n_objs": len(objs), "n_meshes": 0}
    V = np.vstack(all_v)
    mn = V.min(axis=0)
    mx = V.max(axis=0)
    span = mx - mn
    # Rough Z-distribution histogram to identify PCB slab face vs component protrusions
    z_pcts = np.percentile(V[:, 2], [0, 2, 10, 25, 50, 75, 90, 98, 100])
    counts, edges = np.histogram(V[:, 2], bins=16)
    top_bins = sorted(zip(counts.tolist(), edges[:-1].tolist(), edges[1:].tolist()), reverse=True)[:4]
    return {
        "n_objs": len(objs),
        "n_meshes": len(meshes),
        "n_verts": int(V.shape[0]),
        "n_tris_approx": int(n_tris),
        "min_xyz": [round(float(x), 5) for x in mn],
        "max_xyz": [round(float(x), 5) for x in mx],
        "span_xyz": [round(float(x), 5) for x in span],
        "center_xyz": [round(float(x), 5) for x in (mn + mx) * 0.5],
        "z_percentiles_0_2_10_25_50_75_90_98_100": [round(float(x), 5) for x in z_pcts],
        "z_densest_bins": [
            {"count": c, "z0": round(e0, 5), "z1": round(e1, 5)} for c, e0, e1 in top_bins
        ],
        "sample_materials": sorted(mats)[:15],
        "n_materials": len(mats),
        "sample_obj_names": [o.name for o in meshes[:10]],
        "largest_span_objs": sorted(
            [
                {
                    "name": o.name,
                    "dims": [round(float(d), 5) for d in o.dimensions],
                    "loc": [round(float(v), 5) for v in o.matrix_world.translation],
                }
                for o in meshes
            ],
            key=lambda d: max(d["dims"]),
            reverse=True,
        )[:6],
    }


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1:] if "--" in argv else []
    sim = Path(args[0])
    out_json = sim / "04_blender_assets" / "blender_probe.json"

    report = {
        "blender_version_string": bpy.app.version_string,
        "blender_version": list(bpy.app.version),
        "python_version": sys.version.split()[0],
    }

    # 1. Render engines, view transforms, materials, BSDF sockets, operators
    clear_scene()
    sc = bpy.context.scene
    report["render_engines"] = enum_ids(sc.render, "engine")
    report["view_transforms"] = enum_ids(sc.view_settings, "view_transform")
    report["looks"] = enum_ids(sc.view_settings, "look")[:20]
    report["file_formats"] = enum_ids(sc.render.image_settings, "file_format")
    report["has_scene_use_nodes"] = hasattr(sc, "use_nodes")
    report["has_compositing_node_group"] = hasattr(sc, "compositing_node_group")
    report["eevee_attrs"] = [
        a for a in dir(sc.eevee)
        if any(k in a.lower() for k in ("ray", "sample", "shadow", "taa", "vol", "bloom", "gi", "gloss"))
    ]
    mat = bpy.data.materials.new("_probe_mat")
    report["mat_attrs"] = [a for a in dir(mat) if any(k in a.lower() for k in ("blend", "surface_render", "backface", "transparent"))]
    report["mat_has_use_nodes"] = hasattr(mat, "use_nodes")
    if hasattr(mat, "use_nodes"):
        try:
            mat.use_nodes = True
        except Exception as e:
            report["mat_use_nodes_note"] = str(e)
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if mat.node_tree else None
    report["bsdf_inputs"] = [s.name for s in bsdf.inputs] if bsdf else []

    # Image sequence API check
    img_node = mat.node_tree.nodes.new("ShaderNodeTexImage") if mat.node_tree else None
    report["img_node_has_image_user"] = hasattr(img_node, "image_user") if img_node else False

    # Import operators
    report["ply_ops"] = {
        "wm.ply_import": hasattr(bpy.ops.wm, "ply_import"),
        "import_mesh.ply": hasattr(bpy.ops.import_mesh, "ply") if hasattr(bpy.ops, "import_mesh") else False,
    }
    if report["ply_ops"]["wm.ply_import"]:
        report["ply_import_props"] = list(bpy.ops.wm.ply_import.get_rna_type().properties.keys())
    report["gltf_ops"] = {
        "import_scene.gltf": hasattr(bpy.ops.import_scene, "gltf") if hasattr(bpy.ops, "import_scene") else False,
    }
    if report["gltf_ops"]["import_scene.gltf"]:
        report["gltf_import_props"] = list(bpy.ops.import_scene.gltf.get_rna_type().properties.keys())

    # 2. Cycles GPU device detection (OPTIX / CUDA)
    gpu_info = {}
    try:
        cprefs = bpy.context.preferences.addons["cycles"].preferences
        gpu_info["compute_device_types"] = enum_ids(cprefs, "compute_device_type")
        for dt in ("OPTIX", "CUDA"):
            try:
                cprefs.compute_device_type = dt
                cprefs.get_devices() if hasattr(cprefs, "get_devices") else None
                cprefs.refresh_devices() if hasattr(cprefs, "refresh_devices") else None
                gpu_info[dt] = [
                    {"name": d.name, "type": d.type, "use": bool(d.use)} for d in cprefs.devices
                ]
            except Exception as e:
                gpu_info[dt] = f"ERR: {e}"
    except Exception as e:
        gpu_info["error"] = str(e)
    report["cycles_gpu"] = gpu_info

    # 3. Inspect hex37_emitter.glb
    clear_scene()
    emitter_path = sim / "01_cad_export" / "hex37_emitter.glb"
    bpy.ops.import_scene.gltf(filepath=str(emitter_path))
    bpy.context.view_layer.update()
    report["emitter_glb"] = inspect_mesh_collection(list(bpy.context.scene.objects))

    # 4. Inspect hex37_carrier.glb
    clear_scene()
    carrier_path = sim / "01_cad_export" / "hex37_carrier.glb"
    bpy.ops.import_scene.gltf(filepath=str(carrier_path))
    bpy.context.view_layer.update()
    report["carrier_glb"] = inspect_mesh_collection(list(bpy.context.scene.objects))

    # 5. Inspect sample .ply shell (steer_0090_m06db.ply)
    clear_scene()
    ply_path = sim / "04_blender_assets" / "regime_b_shells_ply" / "steer_0090_m06db.ply"
    if ply_path.exists() and report["ply_ops"]["wm.ply_import"]:
        bpy.ops.wm.ply_import(filepath=str(ply_path))
        bpy.context.view_layer.update()
        report["sample_ply_default"] = inspect_mesh_collection(list(bpy.context.scene.objects))
        clear_scene()
        try:
            bpy.ops.wm.ply_import(filepath=str(ply_path), forward_axis="Y", up_axis="Z")
            bpy.context.view_layer.update()
            report["sample_ply_yup_zup"] = inspect_mesh_collection(list(bpy.context.scene.objects))
        except Exception as e:
            report["sample_ply_yup_zup"] = f"ERR: {e}"

    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"PROBE_OK: {out_json}")


if __name__ == "__main__":
    main()
