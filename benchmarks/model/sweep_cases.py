# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic input functions. No scene data or proprietary geometry required."""

import numpy as np
from math import pi


def arch(k, n, m):
    # Railings on different levels and with varying cross sections and radius.
    t = np.linspace(0.0, pi, n)[None, :]
    i = np.arange(k)[:, None]
    s = 0.07 + np.linspace(0, 2 * pi, m, endpoint=False)
    profile = np.stack((np.cos(s) * (1 + 0.08 * np.cos(4 * s)), np.sin(s) * 0.79), axis=1)
    pts = np.stack(
        (
            (1.4 + 0.001 * i) * np.cos(t),
            i * 0.13 + 0.018 * np.sin(2 * t),
            0.05 + np.sin(t) * (0.87 + 0.22 * np.sin(0.11 * i)),
        ),
        axis=2,
    )
    return dict(
        paths=pts,
        profile=profile,
        radius=(0.012 + 0.006 * i / k) * (0.88 + 0.12 * np.cos(4 * t)),
        up=(0.0, 1.0, 0.0),
        tilt=0.04 * np.sin(i * 0.6 + t * 5),
        caps=True,
    )


def coil(k, n, m):
    # Different pitches and diameters. Rotation changes when the curve becomes vertical.
    t = np.linspace(-0.07, pi * 9.5, n)[None, :]
    i = np.arange(k)[:, None]
    x = np.cos(t + 0.5 * i) * (0.37 + 0.05 * np.sin(i)) + (i % 12)
    y = np.sin(t + 0.5 * i) * (0.39 + 0.04 * np.sin(i)) + np.floor(i / 12)
    z = 0.05 * t + 0.007 * np.cos(i + 2 * t)
    return dict(paths=np.stack((x, y, z), axis=2), sides=m, radius=0.02, tilt=0.35 * np.sin(t))


def orbit(k, n, m):
    t = np.linspace(0.0, pi * 2, n, endpoint=False)[None, :]
    i = np.arange(k)[:, None]
    u = 0.9 + 0.15 * np.cos(3 * t + i)
    x = np.cos(t) * u + (i % 8) * 2.5
    y = np.sin(t) * u + np.floor(i / 8) * 2.5
    z = 0.25 * np.cos(2 * t) + 0.12 * np.sin(5 * t + i / 3.0)
    return dict(
        paths=np.stack((x, y, z), axis=2),
        sides=m,
        radius=0.028 + 0.003 * np.sin(4.0 * t + i),
        closed=True,
        tilt=0.4 * np.sin(3 * t),
    )


def brace(k, n, m):
    # Many independent, tapered straight supports. No common object transform.
    assert n == 2
    i = np.arange(k)
    h = 0.5 + 0.31 * np.sin(i / 13.0)
    a = np.stack(((i % 104), np.floor(i / 104), np.zeros(k)), axis=1)
    b = a + np.stack((0.11 * np.sin(i), 0.19 * np.cos(i / 5.0), h), axis=1)
    return dict(
        paths=np.stack((a, b), axis=1),
        radius=np.stack((h * 0.09, h * 0.02), axis=1),
        sides=m,
        caps=True,
        smooth=False,
        up=(0.9, 0.4, 0.0),
    )


def trefoil(k, n, m):
    t = np.linspace(0, 2 * pi, n, endpoint=False)[None, :]
    i = np.arange(k)[:, None]
    x = np.sin(t) + 2 * np.sin(2 * t) + 8 * (i % 6)
    y = np.cos(t) - 2 * np.cos(2 * t) + 8 * np.floor(i / 6)
    z = -np.sin(3 * t) + 0.1 * np.cos(i + t)
    return dict(
        paths=np.stack((x, y, z), axis=2),
        radius=0.23 + 0.02 * np.cos(8 * t + i),
        sides=m,
        closed=True,
        up=(0.0, 0.0, 1.0),
        tilt=2 * t,
    )


PLAN = {
    "arch": (96, 121, 16),
    "coil": (30, 512, 13),
    "orbit": (42, 288, 16),
    "brace": (4920, 2, 16),
    "trefoil": (3, 1296, 48),
}


def inputs(name):
    return globals()[name](*PLAN[name])
