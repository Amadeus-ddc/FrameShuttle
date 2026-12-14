# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender-side timing study. Read back all mesh buffers and validate every result."""

from time import perf_counter
import numpy as np
import hashlib


def attributes(g, b):
    import sweep_edges

    def read(seq, name, n, typ):
        values = np.empty(len(seq) * n, typ)
        seq.foreach_get(name, values)
        return values.reshape(-1, n) if n > 1 else values

    xyz = read(b.vertices, "co", 3, "f")
    faces = read(b.polygons, "loop_start", 1, "i")
    vert = read(b.loops, "vertex_index", 1, "i")
    loops = read(b.loops, "edge_index", 1, "i")
    edge = read(b.edges, "vertices", 2, "i")
    ids = read(b.polygons, "material_index", 1, "i")
    shade = read(b.polygons, "use_smooth", 1, "?")
    normals = read(b.polygons, "normal", 3, "f")
    tex = read(b.uv_layers.active.uv, "vector", 2, "f") if g.uv is not None else np.empty(0, "f")
    taken = perf_counter()
    assert np.array_equal(xyz, g.vertices) and np.all(np.isfinite(normals))
    assert np.array_equal(vert, g.corners) and np.array_equal(shade, g.smooth)
    assert np.array_equal(ids, np.arange(len(ids), dtype=np.int32) % 2)
    assert np.array_equal(faces, g.offsets[:-1])
    if g.uv is not None:
        assert np.array_equal(tex, g.uv)
    sweep_edges.verify(g, edge, loops)

    def sig(arrays):
        h = hashlib.sha256()
        for a in arrays:
            h.update(memoryview(a).cast("B"))
        return h.hexdigest()

    return taken, sig([xyz, faces, vert, ids, shade, normals, tex]), sig([edge, loops]), normals
