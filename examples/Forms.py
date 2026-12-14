# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate an original binary STL example with NumPy. Refuse an existing output."""

from math import sin, cos, pi
from pathlib import Path
import argparse
import numpy as np


def stitch(grid, wrap_rows=False, wrap_cols=False):
    h, w, _ = grid.shape
    cells = np.arange(h * w, dtype="i4").reshape(h, w)
    y, x = h - 1 + int(wrap_rows), w - 1 + int(wrap_cols)
    a = cells[:y, :x]
    b = np.roll(cells, -1, axis=1)[:y, :x]
    c = np.roll(cells, (-1, -1), axis=(0, 1))[:y, :x]
    d = np.roll(cells, -1, axis=0)[:y, :x]
    return grid.reshape(-1, 3).astype("f4"), np.stack((a, b, c, a, c, d), axis=-1).reshape(-1, 3)


def knot(n=280, sides=12, twist=2):
    """Closed torus knot with a smoothly rotating elliptic cross-section."""
    t = np.arange(n) * 2 * pi / n
    q = np.stack((np.cos(2 * t), np.sin(2 * t), np.zeros_like(t)), axis=-1)
    p = q * (2 + 0.87 * np.cos(3 * t))[:, None]
    p[:, 2] = 1.06 * np.sin(3 * t)

    def unit(a):
        return a / np.linalg.norm(a, axis=1, keepdims=True)

    tangent = unit(np.roll(p, -1, axis=0) - np.roll(p, 1, axis=0))
    u = unit(np.cross(q, tangent))
    w = np.cross(tangent, u)
    a = np.cos(t * twist + 0.22)[:, None]
    b = np.sin(t * twist + 0.22)[:, None]
    u, w = 0.32 * (a * u + b * w), 0.55 * (a * w - b * u)
    theta = np.arange(sides) * 2 * pi / sides
    return stitch(
        p[:, None, :]
        + u[:, None, :] * np.cos(theta)[None, :, None]
        + w[:, None, :] * np.sin(theta)[None, :, None],
        True,
        True,
    )


def ridges(n=86):
    """A triangulated height field with an irregular spine and a low pedestal."""
    x, y = np.meshgrid(np.linspace(-1, 1, n), np.linspace(-1, 1, n))
    z = 0.16 + 0.14 * np.cos(8 * y - 1.7 * np.cos(4 * x)) + 0.33 * np.exp(-4 * x**2 - 4 * y**2)
    z += 0.14 * np.sin(6 * x + 7 * y) + 0.05 * np.sin(19 * x - 5 * y)
    z *= np.maximum(0, 1 - x**4) * np.maximum(0, 1 - y**4)
    top = np.stack((x, y, z), axis=-1)
    top_vertices, top_faces = stitch(top)
    ids = np.arange(n * n, dtype="i4").reshape(n, n)
    order = np.r_[ids[0, :-1], ids[:-1, -1], ids[-1, :0:-1], ids[:0:-1, 0]]
    edge = top_vertices[order]
    bottom = edge.copy()
    bottom[:, 2] = -0.25
    count = len(edge)
    low = np.arange(count, dtype="i4") + n * n
    v = np.concatenate((top_vertices, bottom, [[0, 0, -0.25]])).astype("f4")
    walls = np.stack(
        (
            order,
            low,
            np.roll(low, -1),
            order,
            np.roll(low, -1),
            np.roll(order, -1),
            low,
            np.full_like(low, len(v) - 1),
            np.roll(low, -1),
        ),
        axis=-1,
    ).reshape(-1, 3)
    return v, np.concatenate((top_faces, walls)).astype("i4")


def spiral(n=87):
    """A winding stepped pavilion built from individual wedge sections."""
    vertices = []
    faces = []

    def sector(theta0, theta1, inner, outer, low, high):
        start = len(vertices)
        for z in (low, high):
            for a, r in ((theta0, inner), (theta0, outer), (theta1, outer), (theta1, inner)):
                vertices.append((r * cos(a), r * sin(a), z))
        for q in [
            (0, 3, 2, 1),
            (4, 5, 6, 7),
            (0, 1, 5, 4),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 0, 4, 7),
        ]:
            a, b, c, d = [start + i for i in q]
            faces.extend([(a, b, c), (a, c, d)])

    for i in range(n):
        u = i / n
        t = u * 2 * pi * 1.58 - 0.6
        end = t + 1.58 * 2 * pi / n
        level = 0.25 + 3.92 * u
        r = 1.48 + 0.75 * u
        sector(t, end - 0.002, r, r + 0.96, level - 0.145, level)
        sector(t, end - 0.018, r - 0.14, r, 0.0 if i < n // 2 else level - 0.69, level + 0.26)
        sector(
            t,
            end - 0.036,
            r + 0.95,
            r + 1.03,
            level,
            level + 0.41 + 0.26 * (0.5 + cos(3 * t) * 0.5),
        )
    for i in range(37):
        t = i * 2 * pi / 37
        sector(t, t + 2 * pi / 37 - 0.024, 0.76, 1.02, 0.0, 1.75 + 0.53 * cos(t - 0.85))
    return np.asarray(vertices, "f4"), np.asarray(faces, "i4")


SHAPES = {"knot": knot, "ridges": ridges, "spiral": spiral}


def export(path, xyz, faces):
    p = Path(path)
    if p.suffix.lower() != ".stl" or p.exists():
        raise ValueError("new STL required")
    data = np.zeros(len(faces), dtype=[("n", "<3f"), ("p", "<f4", (3, 3)), ("id", "<u2")])
    data["p"] = xyz[faces]
    a, b, c = data["p"].transpose((1, 0, 2))
    norm = np.cross(b - a, c - a)
    data["n"] = norm / np.linalg.norm(norm, axis=1, keepdims=True)
    with p.open("xb") as stream:
        stream.write(b"Parametric shape".ljust(80, b"\0"))
        stream.write(len(faces).to_bytes(4, "little"))
        stream.write(data.tobytes())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("form", choices=SHAPES)
    p.add_argument("--export", type=Path, required=True)
    args = p.parse_args()
    points, triangles = SHAPES[args.form]()
    export(args.export, points, triangles)
    print(args.export, len(points), "vertices", len(triangles), "triangles")
