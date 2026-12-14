# SPDX-License-Identifier: GPL-3.0-or-later
"""Render a new orthographic solid illustration from live triangle arrays. Windows x64.
Inputs are copied or normalized as needed. Do not modify arrays during a draw call.
Use colors=(M,3) for opaque, unlit sRGB face colors instead of directional shading.
"""

from __future__ import annotations
import ctypes as c
from functools import lru_cache
import hashlib
import os
import sys
import struct
import uuid
import re
from pathlib import Path
import numpy as np

_EXPECTED = "@abi_sha@"
_U = c.c_uint32
_D = c.c_double


class _Request(c.Structure):
    _fields_ = [
        (k, _U)
        for k in (
            "bytes",
            "width",
            "height",
            "grid",
            "workers",
            "compression",
            "transparent",
            "custom",
        )
    ] + [("colors", _U * 4), ("margin", _D), ("azimuth", _D), ("elevation", _D), ("key", _D * 3)]


class _Report(c.Structure):
    _fields_ = (
        [("bytes", c.c_uint64)]
        + [(k, _D) for k in ("conversion", "projection", "visibility", "compression", "elapsed")]
        + [("error", c.c_char * 192)]
    )


@lru_cache(maxsize=1)
def _library():
    if sys.platform != "win32" or c.sizeof(c.c_void_p) != 8:
        raise OSError("Windows x64 required")
    p = Path(__file__).resolve().with_name("FacetFirst.dll")
    if (
        p.resolve() != p
        or not p.is_file()
        or p.stat().st_size > 4 * 1024**2
        or hashlib.sha256(p.read_bytes()).hexdigest() != _EXPECTED
    ):
        raise OSError("FacetFirst.dll did not match this distribution")
    if (c.sizeof(_Request), c.sizeof(_Report)) != (96, 240):
        raise OSError("ABI mismatch")
    lib = c.CDLL(str(p), winmode=0x00000800)
    draw = lib.FacetDraw1
    draw.restype = c.c_int
    P = c.c_void_p
    Z = c.c_size_t
    draw.argtypes = (c.POINTER(_Request), P, Z, P, Z, P, Z, P, Z, c.POINTER(_Report))
    return lib, draw


def _number(x, low, high):
    if type(x) not in (int, float) and not isinstance(x, (np.integer, np.floating)):
        raise ValueError("number required")
    y = float(x)
    if not low <= y <= high:
        raise ValueError("number outside range")
    return y


def _int(x, low, high):
    y = _number(x, low, high)
    if y != int(y):
        raise ValueError("integer required")
    return int(y)


def _rgb(v):
    if not isinstance(v, str) or not re.fullmatch("[a-fA-F0-9]{6}", v):
        raise ValueError("expected RRGGBB")
    return int(v, 16)


def _array(x, kind, low, high):
    a = np.asarray(x)
    if a.ndim != 2 or a.shape[1] != 3 or not low <= a.shape[0] <= high or a.dtype.kind not in kind:
        raise ValueError("expected an array of three-component rows")
    return a


def render(
    vertices,
    triangles,
    *,
    size=(1200, 900),
    colors=None,
    azimuth=31.0,
    elevation=26.0,
    margin=0.085,
    key=(-0.48, 0.74, 0.48),
    shadow="102438",
    mid="238783",
    light="ffd88a",
    paper="f6f4eb",
    transparent=False,
    aa=8,
    workers=8,
    compression=1,
    profile=None,
):
    """Return PNG bytes. aa='area' integrates visibility, otherwise use an aa x aa sample grid."""
    w, h = size
    w = _int(w, 16, 8192)
    h = _int(h, 16, 8192)
    if w * h > 16777216:
        raise ValueError("resolution exceeds 16777216 pixels")
    n = 0 if aa == "area" else _int(aa, 1, 256)
    if not isinstance(transparent, bool):
        raise ValueError("transparent must be boolean")
    if profile is not None and not isinstance(profile, dict):
        raise TypeError("provide a dictionary for profiling")
    direction = tuple(_number(x, -1.0e4, 1.0e4) for x in key)
    if len(direction) != 3 or not any(direction):
        raise ValueError("nonzero light direction required")
    values = (_U * 4)(*(_rgb(v) for v in (shadow, mid, light, paper)))
    p = _Request(
        c.sizeof(_Request),
        w,
        h,
        n,
        _int(workers, 1, 16),
        _int(compression, 0, 9),
        int(transparent),
        int(colors is not None),
        values,
        _number(margin, 0, 0.49),
        _number(azimuth, -360, 360),
        _number(elevation, -90, 90),
        (_D * 3)(*direction),
    )
    verts = _array(vertices, "iuf", 3, 3000000)
    ix = _array(triangles, "iu", 1, 1000000)
    if ix.min() < 0 or ix.max() >= len(verts):
        raise ValueError("vertex index out of range")
    vertices = np.require(verts, dtype=np.float32, requirements=["C", "A"])
    if not np.isfinite(vertices).all():
        raise ValueError("coordinates must be finite float32 values")
    faces = np.require(ix, dtype=np.int32, requirements=["C", "A"])
    albedo = None
    if colors is not None:
        source = _array(colors, "iu", len(faces), len(faces))
        if source.min() < 0 or source.max() > 255:
            raise ValueError("face colors need sRGB bytes")
        albedo = np.require(source, dtype=np.uint8, requirements=["C", "A"])
    limit = w * h * 4 + h
    out = np.empty(limit + limit // 32 + 131072, dtype=np.uint8)
    stats = _Report()
    lib, draw = _library()
    status = draw(
        c.byref(p),
        vertices.ctypes.data,
        len(vertices),
        faces.ctypes.data,
        len(faces),
        albedo.ctypes.data if albedo is not None else None,
        albedo.nbytes if albedo is not None else 0,
        out.ctypes.data,
        out.nbytes,
        c.byref(stats),
    )
    if status:
        raise ValueError(stats.error.decode("utf8", "replace") or "draw failed")
    if not 30 <= stats.bytes <= out.size:
        raise RuntimeError("bad PNG size")
    raw = out[: stats.bytes].tobytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", raw[16:24]) != (w, h):
        raise RuntimeError("unexpected PNG dimensions")
    if profile is not None:
        profile.update(
            {
                k + "_ms": getattr(stats, k)
                for k in ("conversion", "projection", "visibility", "compression", "elapsed")
            }
        )
        profile.update(faces=len(faces), vertices=len(vertices), png_bytes=len(raw))
    return raw


def write_png(file, data):
    """Publish new output exclusively. Leave an existing destination unchanged."""
    p = Path(file).absolute()
    if p.suffix.lower() != ".png" or p.resolve() != p or ":" in p.name or not p.parent.is_dir():
        raise ValueError("provide a new local PNG file in a real directory")
    if p.exists():
        raise FileExistsError(str(p))
    if not isinstance(data, bytes) or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG bytes expected")
    temp = p.with_name(".facet-" + uuid.uuid4().hex + ".part")
    stream = temp.open("x+b")
    try:
        with stream:
            if stream.write(data) != len(data):
                raise OSError("PNG short write")
            stream.flush()
            stream.seek(0)
            if stream.read() != data:
                raise OSError("PNG verification failed")
        # On Windows os.rename refuses replacement. On other systems a hard
        # link has equivalent exclusive creation semantics on a local volume.
        if os.name == "nt":
            os.rename(temp, p)
        else:
            os.link(temp, p)
    finally:
        if temp.is_file() and temp.resolve() == temp:
            temp.unlink()
    return p


def mesh_arrays(mesh):
    """Extract local positions and triangle indices from one Blender Mesh."""
    if not 3 <= len(mesh.vertices) <= 3000000:
        raise ValueError("invalid number of vertices")
    mesh.calc_loop_triangles()
    if not 1 <= len(mesh.loop_triangles) <= 1000000:
        raise ValueError("invalid number of triangles")
    points = np.empty((len(mesh.vertices), 3), np.float32)
    tri = np.empty((len(mesh.loop_triangles), 3), np.int32)
    mesh.vertices.foreach_get("co", points.ravel())
    mesh.loop_triangles.foreach_get("vertices", tri.ravel())
    return points, tri


def from_mesh(mesh, **options):
    """Render evaluated Blender Mesh local coordinates. Does not save, edit or change the scene."""
    return render(*mesh_arrays(mesh), **options)


def from_parts(parts, **options):
    """Assemble opaque triangle meshes and render with a common framing and depth buffer.

    Each iterable item is (vertices, triangles, transform) or (..., face_colors).
    Use a 4x4 affine matrix that maps local positions to world column vectors, or None.
    Supply all parts with colors or none. Each color array may have shape (3,) or (M,3).
    A common translation is removed in float64 before converting to float32.
    """
    if "colors" in options:
        raise TypeError("provide colors on the individual parts")
    counts = vertices = 0
    group = []
    indices = []
    paint = []
    for piece in parts:
        v, i, matrix, *extras = piece
        if len(extras) > 1:
            raise ValueError("expected at most four fields")
        v = _array(v, "iuf", 3, 3000000)
        i = _array(i, "iu", 1, 1000000)
        if vertices + len(v) > 3000000 or counts + len(i) > 1000000:
            raise ValueError("assembled mesh too large")
        if i.min() < 0 or i.max() >= len(v):
            raise ValueError("local vertex index out of range")
        p = np.asarray(v, dtype="f8")
        if matrix is not None:
            m = np.asarray(matrix)
            if (
                m.shape != (4, 4)
                or m.dtype.kind not in "iuf"
                or not np.isfinite(m).all()
                or not np.array_equal(m[3], (0, 0, 0, 1))
            ):
                raise ValueError("expected a finite 4x4 affine transform")
            m = np.asarray(m, "f8")
            p = p @ m[:3, :3].T + m[:3, 3]
        if not np.isfinite(p).all():
            raise ValueError("vertices must be finite")
        if extras:
            c = np.asarray(extras[0])
            if c.shape == (3,):
                c = np.broadcast_to(c, (len(i), 3))
            c = _array(c, "iu", len(i), len(i))
            if c.min() < 0 or c.max() > 255:
                raise ValueError("face colors need sRGB bytes")
            paint.append(c.astype(np.uint8))
        if paint and len(paint) != len(group) + 1:
            raise ValueError("provide colors for every part or none")
        group.append(p.copy())
        indices.append(i.astype(np.int32) + vertices)
        vertices += len(v)
        counts += len(i)
    if not group:
        raise ValueError("no parts to render")
    positions = np.concatenate(group)
    del group
    positions -= positions.max(axis=0) * 0.5 + positions.min(axis=0) * 0.5
    return render(
        positions,
        np.concatenate(indices),
        colors=np.concatenate(paint) if paint else None,
        **options,
    )


def from_objects(objects, **options):
    """Render given Blender mesh objects in world coordinates, including evaluated objects.
    Uses object.data as provided. No material graph, modifier evaluation or collection traversal here.
    """

    def parts():
        for obj in objects:
            if obj.type != "MESH":
                raise ValueError("mesh objects required")
            yield (*mesh_arrays(obj.data), np.asarray(obj.matrix_world, dtype="f8"))

    return from_parts(parts(), **options)
