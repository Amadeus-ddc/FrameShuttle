# SPDX-License-Identifier: GPL-3.0-or-later
"""Balanced, independent generation in a guarded and isolated Blender process.
The first two arms use ModelBatch from the previous release.
"""

from time import perf_counter
import numpy as np
import json
import gc


def build(bpy, batch, options):
    import sys
    from pathlib import Path

    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))
    import LegacyBatch as old
    import ProfileSweep as ps
    import sweep_cases
    import Canopy
    import sweep_reference
    from mesh_study import attributes

    assert bpy.app.background and __debug__
    cases = options.get("models", ["arch", "brace", "orbit", "coil", "trefoil", "vault", "ring"])
    methods = ["scalar", "legacy", "generic", "connected"]
    if (
        not isinstance(cases, list)
        or not cases
        or not set(cases) <= {"arch", "brace", "orbit", "coil", "trefoil", "vault", "ring"}
    ):
        raise ValueError("Unknown shape")
    if not 1 <= int(options.get("rounds", 4)) <= 8:
        raise ValueError("Use one to eight trials per method.")
    mat = [bpy.data.materials.new("Slot " + str(n)) for n in range(2)]
    for name in cases:
        if name == "vault":
            cfg = Canopy.canopy(76, 145, 0.3)
        elif name == "ring":
            cfg = Canopy.instrument(290, 0.3)
        else:
            cfg = sweep_cases.inputs(name)
        ref = sweep_reference.build(**cfg)
        slots = np.arange(len(ref.smooth), dtype=np.int32) % 2
        k, n, m = ref.side_shape
        ss = slots[: k * n * m].reshape(k, n, m)
        ends = slots[k * n * m :].reshape(k, 2) if ref.capped else 0
        base_normals = baseline = None
        for i in range(int(options.get("rounds", 4))):
            for j in [0, 1, 3, 2]:
                mode = methods[(j + i) % 4]
                gc.collect()
                t = perf_counter()
                if mode == "connected":
                    out = ps.make_mesh(
                        batch,
                        "Verify integrated",
                        materials=mat,
                        side_material=ss,
                        end_material=ends,
                        backend="native",
                        workers=4,
                        **cfg,
                    )
                    g = None
                else:
                    g = (
                        sweep_reference.build(**cfg)
                        if mode == "scalar"
                        else ps.sweep(**cfg, backend="native", workers=4)
                    )
                    mod = batch if mode == "generic" else old
                    out = g.mesh(
                        mod, "Verify integrated", materials=mat, side_material=ss, end_material=ends
                    )
                link = perf_counter()
                obj = batch.object("Connected", out)
                bpy.context.view_layer.update()
                done = perf_counter()
                if g is None:
                    g = ps.sweep(**cfg, backend="native", workers=4)
                assert not out.validate(verbose=False, clean_customdata=False)
                _, sig, adj, normals = attributes(g, out)
                assert np.array_equal(g.corners, ref.corners) and np.array_equal(
                    g.offsets, ref.offsets
                )
                assert np.array_equal(g.smooth, ref.smooth)
                xyz = float(np.max(np.abs(ref.vertices - g.vertices)))
                uv = float(np.max(np.abs(ref.uv - g.uv))) if ref.uv is not None else 0.0
                assert xyz <= 1.0e-6 and uv <= 1.0e-6
                if base_normals is None:
                    base_normals = normals
                assert np.allclose(base_normals, normals, atol=1.0e-6, rtol=1.0e-6)
                if mode != "scalar":
                    if baseline is None:
                        baseline = sig
                    assert baseline == sig
                row = dict(
                    name=name,
                    mode=mode,
                    trial=i + 1,
                    vertices=len(out.vertices),
                    faces=len(out.polygons),
                    edges=len(out.edges),
                    model_s=done - t,
                    mesh_and_input_s=link - t,
                    link_s=done - link,
                    full_audit_s=perf_counter() - done,
                    position_error=xyz,
                    uv_error=uv,
                    signature=sig,
                    adjacency=adj,
                    version=bpy.app.version_string,
                    build=bpy.app.build_hash.decode("ascii"),
                )
                print("SURFACE_DONE " + json.dumps(row, separators=(",", ":")), flush=True)
                bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.meshes.remove(out)
                del normals, g
    sc = bpy.context.scene
    sc.camera = batch.object("Camera", bpy.data.cameras.new("Test Camera"))
    sc.camera.location = (0.0, 0.0, 3.0)
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 1
    sc.render.resolution_percentage = 100
    sc.render.resolution_x = 128
    sc.render.resolution_y = 128
    batch.object("Triangle", batch.mesh("Test", [[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]]))
