# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent scalar geometry baseline for arrays, materials and UV seam checks.
Build one NumPy export at end. No Blender operators, dependency graph or imports in the inner loop.
"""

import math
import numpy as np
from ProfileSweep import Surface


def add(a, b):
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def sub(a, b):
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def mul(a, c):
    return a[0] * c, a[1] * c, a[2] * c


def unit(a):
    return mul(a, 1.0 / math.sqrt(dot(a, a)))


def advance(t, tn, u):
    # Independent Rodrigues construction, no quaternion prefix operations.
    axis = cross(t, tn)
    v = cross(axis, u)
    out = add(add(u, v), mul(cross(axis, v), 1.0 / (1.0 + dot(t, tn))))
    return unit(sub(out, mul(tn, dot(out, tn))))


def polyline(points, closed, hint, tilt):
    n = len(points)
    dirs = []
    arc = [0.0]
    for j in range(n if closed else n - 1):
        d = sub(points[(j + 1) % n], points[j])
        dirs.append(unit(d))
        arc.append(arc[-1] + math.sqrt(dot(d, d)))
    if closed:
        tangent = [unit(add(dirs[j - 1], dirs[j])) for j in range(n)]
    else:
        tangent = (
            [dirs[0]] + [unit(add(dirs[j - 1], dirs[j])) for j in range(1, n - 1)] + [dirs[-1]]
        )
    t0 = tangent[0]
    if hint is None:
        index = min(range(3), key=lambda j: abs(t0[j]))
        hint = [1.0 if i == index else 0.0 for i in range(3)]
    start = unit(sub(hint, mul(t0, dot(hint, t0))))
    frame = [start]
    for j in range(n - 1):
        frame.append(advance(tangent[j], tangent[j + 1], frame[-1]))
    twist = 0.0
    if closed:
        finish = advance(tangent[-1], t0, frame[-1])
        twist = math.atan2(dot(t0, cross(finish, start)), dot(finish, start))
    frac = [v / arc[-1] for v in arc]
    side = []
    up = []
    for j in range(n):
        angle = tilt[j] + twist * frac[j]
        q = unit(
            add(mul(frame[j], math.cos(angle)), mul(cross(tangent[j], frame[j]), math.sin(angle)))
        )
        side.append(q)
        up.append(cross(tangent[j], q))
    return side, up, frac


def build(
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
):
    x = np.asarray(paths, dtype=np.float64)
    if x.ndim == 2:
        x = x[None, :, :]
    k, n, _ = x.shape
    points = x.tolist()
    values = np.broadcast_to(np.asarray(radius, dtype=np.float64), (k, n)).tolist()
    spins = np.broadcast_to(np.asarray(tilt, dtype=np.float64), (k, n)).tolist()
    hints = [None] * k if up is None else np.broadcast_to(up, (k, 3)).tolist()
    if profile is None:
        theta = [i * (math.tau / sides) for i in range(sides)]
        profile = [(math.cos(a), math.sin(a)) for a in theta]
    else:
        profile = np.asarray(profile, dtype=np.float64).tolist()
    m = len(profile)
    spans = n if closed else n - 1
    total = k * n * m
    verts = np.empty((total, 3), np.float32)
    l = k * spans * m * 4 + (2 * k * m if caps else 0)
    corners = np.empty(l, np.int32)
    tex = np.empty((l, 2), np.float32) if uv else None
    offsets = np.empty(k * spans * m + (2 * k if caps else 0) + 1, np.int32)
    smooths = np.full(len(offsets) - 1, bool(smooth), np.bool_)
    s = [0.0]
    for j in range(m):
        s.append(s[-1] + math.dist(profile[j], profile[(j + 1) % m]))
    s = [v / s[-1] for v in s]
    if caps:
        lo = np.min(profile, axis=0)
        plane = ((np.asarray(profile) - lo) / np.ptp(profile, axis=0)).tolist()
    f = 0
    for i, line in enumerate(points):
        u, v, fraction = polyline(line, closed, hints[i], spins[i])
        for j, center in enumerate(line):
            a = mul(u[j], values[i][j])
            b = mul(v[j], values[i][j])
            idx = (i * n + j) * m
            for h, (px, py) in enumerate(profile):
                verts[idx + h] = add(center, add(mul(a, px), mul(b, py)))
            if j >= spans:
                continue
            nxt = (i * n + (j + 1) % n) * m
            for h in range(m):
                edge = (h + 1) % m
                offsets[f] = f * 4
                corners[4 * f : 4 * f + 4] = (idx + h, idx + edge, nxt + edge, nxt + h)
                if uv:
                    tex[4 * f : 4 * f + 4] = (
                        (s[h], fraction[j]),
                        (s[h + 1], fraction[j]),
                        (s[h + 1], fraction[j + 1]),
                        (s[h], fraction[j + 1]),
                    )
                f += 1
    cursor = 4 * f
    if caps:
        for i in range(k):
            for j in [0, 1]:
                offsets[f] = cursor
                smooths[f] = False
                idx = (i * n + j * (n - 1)) * m
                for h in range(m):
                    w = h if j else m - h - 1
                    corners[cursor] = idx + w
                    if uv:
                        tex[cursor] = (plane[w][0] if j else 1.0 - plane[w][0], plane[w][1])
                    cursor += 1
                f += 1
    offsets[-1] = cursor
    return Surface(verts, corners, offsets, tex, smooths, (k, spans, m), bool(caps))
