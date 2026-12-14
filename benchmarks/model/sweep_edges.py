# SPDX-License-Identifier: GPL-3.0-or-later
"""Closed-form adjacency for non-intersecting curve grids. No hash table.
One ring edge per vertex followed by one longitudinal edge per side face.
Only for internally generated, unmodified ProfileSweep surfaces.
"""

import numpy as np


def edges(shape, caps, nverts):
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


def verify(surface, edge, loop):
    ends = surface.corners
    other = np.roll(ends, -1)
    start = surface.offsets
    other[start[1:] - 1] = ends[start[:-1]]
    assert len(loop) == len(ends) and len(edge) == len(surface.vertices) + np.prod(
        surface.side_shape
    )
    assert np.all(edge >= 0) and np.all(edge < len(surface.vertices))
    assert np.all(loop >= 0) and np.all(loop < len(edge))
    assert np.all(np.minimum(ends, other) == np.min(edge, axis=1)[loop])
    assert np.all(np.maximum(ends, other) == np.max(edge, axis=1)[loop])
    hits = np.bincount(loop, minlength=len(edge))
    assert hits.min() > 0 and hits.max() <= 2
    assert (
        np.all(hits == 2)
        if surface.capped or len(surface.vertices) == np.prod(surface.side_shape)
        else int((hits == 1).sum()) == 2 * surface.side_shape[0] * surface.side_shape[2]
    )
    keys = np.min(edge, axis=1).astype(np.int64) * len(surface.vertices) + np.max(edge, axis=1)
    assert len(np.unique(keys)) == len(keys)
