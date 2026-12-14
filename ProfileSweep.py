# SPDX-License-Identifier: GPL-3.0-or-later
"""Sweep a closed cross section along 3D polylines, using just NumPy.

Input axes are path, sample, coordinate. A single path may omit the first axis.
The cross section must be a simple, nondegenerate, counterclockwise polygon
without a duplicate endpoint. The path is not automatically resampled. Check
bend radii and local intersections when using wide profiles or sharp corners.
"""

from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib
import sys
import operator
import numpy as np


def _check(ok, text):
    if not ok:
        raise ValueError(text)


def _norm(x):
    return np.sqrt(np.sum(x * x, axis=-1, keepdims=True))


def _unit(x):
    length = _norm(x)
    _check(
        np.all(np.isfinite(length)) and np.all(length > 1.0e-12), "degenerate vector or reversal"
    )
    return x / length


def _dot(a, b):
    return np.sum(a * b, axis=-1, keepdims=True)


def _rotation(a, b):
    """Quaternion of the shorter rotation taking unit a into unit b."""
    return _unit(np.concatenate((1.0 + _dot(a, b), np.cross(a, b)), axis=-1))


def _product(q, p):
    """Hamilton product. Rotate by p, then q."""
    a, u = q[..., :1], q[..., 1:]
    b, v = p[..., :1], p[..., 1:]
    return np.concatenate((a * b - _dot(u, v), a * v + b * u + np.cross(u, v)), axis=-1)


def _rotate(q, p):
    v = q[..., 1:]
    t = 2.0 * np.cross(v, p)
    return p + q[..., :1] * t + np.cross(v, t)


def _path_products(q):
    """Inclusive, work-efficient parallel prefix product along axis 1.
    Pair adjacent rotations, then fill the intervening partial products.
    """
    acc = q.copy()
    n = q.shape[1]
    gap = 1
    while gap < n:
        dst = acc[:, 2 * gap - 1 :: 2 * gap]
        if dst.shape[1]:
            dst[:] = _product(dst, acc[:, gap - 1 :: 2 * gap][:, : dst.shape[1]])
        gap *= 2
    gap //= 2
    while gap:
        dst = acc[:, 3 * gap - 1 :: 2 * gap]
        if dst.shape[1]:
            dst[:] = _product(dst, acc[:, 2 * gap - 1 :: 2 * gap][:, : dst.shape[1]])
        gap //= 2
    return _unit(acc)


def _span(values, shape, label):
    a = np.asarray(values, dtype=np.float64)
    try:
        data = np.broadcast_to(a, shape)
    except ValueError as e:
        raise ValueError("incompatible " + label + " dimensions") from e
    _check(np.isfinite(data).all(), "non-finite " + label)
    return data


def round_profile(sides=16):
    """Unit regular polygon in the normal plane."""
    sides = operator.index(sides)
    _check(3 <= sides <= (1 << 20), "choose a profile with 3 to 1048576 vertices")
    t = np.arange(sides) * (2 * np.pi / sides)
    return np.column_stack((np.cos(t), np.sin(t)))


def _centers(paths, closed):
    x = np.asarray(paths, dtype=np.float64)
    if x.ndim == 2:
        x = x[None, :, :]
    _check(
        x.ndim == 3
        and x.shape[-1] == 3
        and x.shape[0] > 0
        and x.shape[1] >= (3 if closed else 2)
        and np.isfinite(x).all(),
        "expected one or more finite N x 3 paths",
    )
    return x


def frames(paths, *, closed=False, up=None, tilt=0.0):
    """Return T,U,V and normalized cumulative path distances.
    T is the unit tangent, U and V are transported section axes with U x V = T.
    Closed curves include one extra distance for the wrap edge. The first point
    appears only once in the returned axes and in the final mesh.
    """
    x = _centers(paths, closed)
    k, n, _ = x.shape
    steps = np.roll(x, -1, axis=1) - x if closed else np.diff(x, axis=1)
    direction = _unit(steps)
    if closed:
        t = _unit(direction + np.roll(direction, 1, axis=1))
    else:
        mid = _unit(direction[:, :-1] + direction[:, 1:])
        t = np.concatenate((direction[:, :1], mid, direction[:, -1:]), axis=1)
    dist = np.empty((k, steps.shape[1] + 1), dtype=np.float64)
    dist[:, 0] = 0.0
    np.cumsum(_norm(steps)[:, :, 0], axis=1, out=dist[:, 1:])
    dist /= dist[:, -1:]
    initial = t[:, 0]
    if up is None:
        hint = np.eye(3)[np.abs(initial).argmin(axis=1)]
    else:
        hint = _span(up, (k, 3), "up")
    u0 = _unit(hint - initial * _dot(hint, initial))
    q = _rotation(t[:, :-1], t[:, 1:])
    u = np.concatenate((u0[:, None, :], _rotate(_path_products(q), u0[:, None, :])), axis=1)
    u = _unit(u - t * _dot(u, t))
    angle = _span(tilt, (k, n), "tilt")
    if closed:
        # Distribute residual roll over the entire perimeter, including the
        # last segment. Avoid a single twist at the texture seam.
        uend = _rotate(_rotation(t[:, -1], initial), u[:, -1])
        roll = np.arctan2(_dot(initial, np.cross(uend, u0)), _dot(uend, u0))
        angle = angle + roll * dist[:, :-1]
    u = _unit(u * np.cos(angle)[..., None] + np.cross(t, u) * np.sin(angle)[..., None])
    return t, u, np.cross(t, u), dist


def _section(profile):
    p = np.asarray(profile, dtype=np.float64)
    _check(
        p.ndim == 2 and p.shape[1] == 2 and len(p) >= 3 and np.isfinite(p).all(),
        "expected M x 2 profile",
    )
    neighbor = np.roll(p, -1, axis=0)
    lengths = _norm(neighbor - p).ravel()
    _check(np.all(lengths > 1.0e-12), "duplicate adjacent section points")
    # Translate near the origin before computing signed area.
    a = p - p[0]
    b = np.roll(a, -1, axis=0)
    signed = np.sum(a[:, 0] * b[:, 1] - b[:, 0] * a[:, 1])
    _check(
        np.isfinite(signed) and signed > 0, "profile must be counterclockwise with positive area"
    )
    return p, lengths


@dataclass
class Surface:
    vertices: np.ndarray
    corners: np.ndarray
    offsets: np.ndarray
    uv: np.ndarray | None
    smooth: np.ndarray
    side_shape: tuple
    capped: bool
    backend: str = "numpy"

    def mesh(self, batch, name, *, materials=(), side_material=0, end_material=0):
        """Create the editable Blender mesh with the supplied ModelBatch module.
        side_material broadcasts over (paths, spans, sides), end_material over
        (paths, 2). Side faces come first, end faces follow in start/end pairs.
        """
        mats, slots = self._slots(materials, side_material, end_material)
        return batch.mesh(
            name,
            self.vertices,
            self.corners,
            offsets=self.offsets,
            uv=self.uv,
            smooth=self.smooth,
            materials=mats,
            material_ids=slots,
        )

    def _slots(self, materials, side_material, end_material):
        def ids(v, shape):
            a = np.asarray(v)
            _check(
                a.dtype.kind in "iu" and a.size and a.min() >= 0 and a.max() < len(mats),
                "invalid material index",
            )
            return np.broadcast_to(a, shape).astype(np.int32).ravel()

        mats = tuple(materials)
        slots = None
        if mats:
            slots = ids(side_material, self.side_shape)
            if self.capped:
                slots = np.concatenate((slots, ids(end_material, (self.side_shape[0], 2))))
        return mats, slots


@lru_cache(maxsize=1)
def _library():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        return None
    import ctypes as c

    if hasattr(sys, "getwindowsversion") and sys.getwindowsversion().major < 10:
        return None
    p = Path(__file__).resolve().parent / "general/bin/profile.dll"
    if not p.exists():
        return None
    if p.resolve() != p or not p.is_file() or p.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("unexpected profile library")
    # A build receipt catches later corruption. It is not a publisher signature.
    receipt = p.with_suffix(".dll.sha256")
    if receipt.resolve() != receipt or receipt.stat().st_size > 67:
        raise ValueError("Invalid local build receipt")
    if hashlib.sha256(p.read_bytes()).hexdigest() != receipt.read_text("ascii").strip():
        raise ValueError("profile library digest mismatch")
    dll = c.CDLL(str(p), winmode=0x00000800)
    f = dll.profile_sweep
    f.restype = c.c_int
    f.argtypes = [c.c_int] * 5 + [c.c_void_p] * 12 + [c.c_int] * 3
    return f


def _native(f, x, p, perimeter, size, closed, caps, up, tilt, smooth, uv, workers, faces, loops):
    def array(a):
        return np.require(a, dtype=np.float64, requirements=("C", "A"))

    k, n, _ = x.shape
    m = len(p)
    spin = array(_span(tilt, (k, n), "tilt"))
    axis = None if up is None else array(_span(up, (k, 3), "up"))
    coords = end = None
    if uv:
        coords = np.concatenate(([0.0], np.cumsum(perimeter)))
        coords /= coords[-1]
        if caps:
            end = array((p - p.min(axis=0)) / np.ptp(p, axis=0))
    vertices = np.empty((k * n * m, 3), dtype=np.float32)
    corners = np.empty(loops, dtype=np.int32)
    offsets = np.empty(faces + 1, dtype=np.int32)
    flags = np.empty(faces, dtype=np.bool_)
    tex = np.empty((loops, 2), dtype=np.float32) if uv else None
    params = (
        array(x),
        array(p),
        array(size),
        spin,
        axis,
        coords,
        end,
        vertices,
        corners,
        offsets,
        tex,
        flags,
    )
    addresses = [a.ctypes.data if a is not None else None for a in params]
    options = int(bool(closed)) + 2 * int(bool(caps)) + 4 * int(bool(smooth))
    status = f(k, n, m, options, workers, *addresses, len(vertices), loops, faces)
    if status == 3:
        raise ValueError("invalid frame, degenerate vector, overflow or not enough memory")
    if status:
        raise ValueError("invalid dimensions or buffers")
    return Surface(
        vertices, corners, offsets, tex, flags, (k, n if closed else n - 1, m), bool(caps), "native"
    )


def sweep(
    paths,
    radius=1.0,
    *,
    sides=16,
    profile=None,
    closed=False,
    caps=False,
    up=None,
    tilt=0.0,
    smooth=True,
    uv=True,
    backend="auto",
    workers=4,
):
    """Generate one connected grid per path and optional flat caps.
    radius and tilt broadcast to (paths, samples). Use a K x 1 array to
    assign one value to each path. Tilt is in radians. UVs are per corner.
    Input 3D samples must be distinct from their neighbors. Use no duplicated
    end samples, including on closed paths. On supported Windows hosts, auto
    uses a hash-checked native library if it is present. Set backend='numpy'
    to request the portable implementation. Workers count includes the caller.
    """
    x = _centers(paths, closed)
    _check(not (caps and closed), "a closed path has no open ends")
    p, perimeter = _section(round_profile(sides) if profile is None else profile)
    k, n, _ = x.shape
    m = len(p)
    spans = n if closed else n - 1
    side_count = k * spans * m
    faces = side_count + (2 * k if caps else 0)
    loops = 4 * side_count + (2 * k * m if caps else 0)
    _check(max(loops, k * n * m) < 2**31, "surface exceeds mesh index range")
    size = _span(radius, (k, n), "radius")
    _check(np.all(size > 0), "radius must be positive")
    _check(backend in ("numpy", "native", "auto"), "unknown backend")
    workers = operator.index(workers)
    _check(1 <= workers <= 16, "workers must be 1 to 16")
    if backend != "numpy":
        f = _library()
        if f is not None:
            return _native(
                f, x, p, perimeter, size, closed, caps, up, tilt, smooth, uv, workers, faces, loops
            )
        if backend == "native":
            raise RuntimeError("optional native library unavailable")
    _, u, v, dist = frames(x, closed=closed, up=up, tilt=tilt)
    u *= size[..., None]
    v *= size[..., None]
    verts = np.empty((k, n, m, 3), dtype=np.float32)
    for i in range(3):
        verts[..., i] = x[:, :, None, i] + u[:, :, None, i] * p[:, 0] + v[:, :, None, i] * p[:, 1]
    _check(np.isfinite(verts).all(), "coordinate overflow")
    vi = np.arange(k * n * m, dtype=np.int32).reshape(k, n, m)
    nexti = np.roll(vi, -1, axis=1) if closed else vi[:, 1:, :]
    corners = np.empty(loops, dtype=np.int32)
    side = corners[: 4 * side_count].reshape(k, spans, m, 4)
    side[..., 0] = vi[:, :spans]
    side[..., 1] = np.roll(vi[:, :spans], -1, axis=2)
    side[..., 2] = np.roll(nexti, -1, axis=2)
    side[..., 3] = nexti
    offsets = np.empty(faces + 1, dtype=np.int32)
    offsets[: side_count + 1] = np.arange(side_count + 1, dtype=np.int32) * 4
    flags = np.full(faces, bool(smooth), dtype=np.bool_)
    if caps:
        end = corners[4 * side_count :].reshape(k, 2, m)
        end[:, 0] = vi[:, 0, ::-1]
        end[:, 1] = vi[:, -1]
        offsets[side_count:] = 4 * side_count + np.arange(2 * k + 1, dtype=np.int32) * m
        flags[side_count:] = False
    tex = None
    if uv:
        coords = np.concatenate(([0.0], np.cumsum(perimeter)))
        coords /= coords[-1]
        tex = np.empty((loops, 2), dtype=np.float32)
        area = tex[: 4 * side_count].reshape(k, spans, m, 4, 2)
        area[..., 0, 0] = area[..., 3, 0] = coords[:-1]
        area[..., 1, 0] = area[..., 2, 0] = coords[1:]
        area[..., 0, 1] = area[..., 1, 1] = dist[:, :-1, None]
        area[..., 2, 1] = area[..., 3, 1] = dist[:, 1:, None]
        if caps:
            unit = (p - p.min(axis=0)) / np.ptp(p, axis=0)
            endtex = tex[4 * side_count :].reshape(k, 2, m, 2)
            endtex[:, 0] = unit[::-1]
            endtex[:, 0, :, 0] = 1.0 - endtex[:, 0, :, 0]
            endtex[:, 1] = unit
    return Surface(verts.reshape(-1, 3), corners, offsets, tex, flags, (k, spans, m), bool(caps))


def _edges(shape, caps, nverts):
    k, spans, m = map(int, shape)
    n = nverts // (m * k)
    closed = n == spans
    if (
        n not in (spans, spans + 1)
        or nverts != k * n * m
        or (closed and caps)
        or min(k, spans) < 1
        or m < 3
    ):
        raise ValueError("inconsistent section topology")
    size = k * spans * m
    count = size + nverts
    length = size * 4 + (2 * k * m if caps else 0)
    if max(length, count) >= 2**31:
        raise ValueError("edge index overflow")
    row = np.arange(nverts, dtype=np.int32).reshape(k, n, m)
    forward = np.roll(row, -1, axis=1) if closed else row[:, 1:]
    edge = np.empty((count, 2), dtype=np.int32)
    edge[:nverts, 0] = row.ravel()
    edge[:nverts, 1] = np.roll(row, -1, axis=2).ravel()
    edge[nverts:, 0] = row[:, :spans].ravel()
    edge[nverts:, 1] = forward.ravel()
    loop = np.empty(length, dtype=np.int32)
    side = loop[: 4 * size].reshape(k, spans, m, 4)
    along = np.arange(nverts, count, dtype=np.int32).reshape(k, spans, m)
    side[..., 0] = row[:, :spans]
    side[..., 1] = np.roll(along, -1, axis=2)
    side[..., 2] = forward
    side[..., 3] = along
    if caps:
        end = loop[4 * size :].reshape(k, 2, m)
        end[:, 0] = np.roll(row[:, 0, ::-1], -1, axis=1)
        end[:, 1] = row[:, -1]
    return edge, loop


def make_mesh(
    batch, name, paths, radius=1.0, *, materials=(), side_material=0, end_material=0, **options
):
    """Build one editable mesh, including its edges, from unmodified procedural arrays.
    The regular sweep(...).mesh(...) form supports editing buffers before publication.
    Source and validation requirements are the same as sweep().
    """
    surface = sweep(paths, radius, **options)
    if not hasattr(batch, "_mesh"):
        return surface.mesh(
            batch, name, materials=materials, side_material=side_material, end_material=end_material
        )
    mats, slots = surface._slots(materials, side_material, end_material)
    topology = _edges(surface.side_shape, surface.capped, len(surface.vertices))
    return batch._mesh(
        name,
        surface.vertices,
        surface.corners,
        offsets=surface.offsets,
        uv=surface.uv,
        smooth=surface.smooth,
        materials=mats,
        material_ids=slots,
        _adjacency=topology,
    )
