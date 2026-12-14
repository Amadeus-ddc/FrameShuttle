# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional effort controls. The default makes no edits to sampling or random seeds."""

from __future__ import annotations
import math


def balanced_factor(c):
    return 2 if (c.samples < 8 or (not c.use_denoising and c.samples <= 32)) else 1.25


def balanced_samples(c):
    return math.ceil(c.samples * balanced_factor(c))


def automatic(scene):
    """Balanced quality where the Cycles project has one ordinary sample budget."""
    if scene.render.engine != "CYCLES":
        return "source"
    c = scene.cycles
    if (
        c.time_limit
        or getattr(c, "use_sample_subset", False)
        or getattr(c, "shading_system", False)
        or getattr(c, "use_guiding", False)
        or any(v.use and v.samples for v in scene.view_layers)
    ):
        return "source"
    if balanced_samples(c) > c.bl_rna.properties["samples"].hard_max:
        return "source"
    return "balanced"


def reference_supported(scene):
    return (
        automatic(scene) == "balanced"
        and 8 * scene.cycles.samples <= scene.cycles.bl_rna.properties["samples"].hard_max
    )


def adjusted(scene, quality, seed):
    if quality == "source" and seed is None:
        return {}
    if scene.render.engine != "CYCLES":
        raise ValueError("仅 Cycles 支持额外采样参数。")
    c = scene.cycles
    original = dict(
        samples=c.samples,
        minimum=c.adaptive_min_samples,
        adaptive=c.use_adaptive_sampling,
        threshold=c.adaptive_threshold,
        seed=c.seed,
    )
    if quality != "source":
        if (
            c.time_limit > 0
            or getattr(c, "use_sample_subset", False)
            or any(v.samples > 0 for v in scene.view_layers if v.use)
        ):
            raise ValueError("限时、子集或视图层覆盖的采样预算需要保留。")
        if quality == "balanced":
            # Very short paths through the sample sequence and low-sample
            # unfiltered images need a larger margin. Independent of resolution.
            factor = balanced_factor(c)
        else:
            factor = {"fine": 2, "final": 3, "reference": 8}[quality]
        wanted = math.ceil(c.samples * factor)
        c.samples = wanted
        if c.samples != wanted:
            raise ValueError("新的采样上限超过当前引擎支持范围。")
        if quality == "reference":
            c.use_adaptive_sampling = False
        elif c.use_adaptive_sampling:
            # An unset minimum remains under Cycles control. For low explicit
            # minima allow more samples before making an early stopping decision.
            if c.adaptive_min_samples:
                c.adaptive_min_samples = min(c.samples, max(16, c.adaptive_min_samples * 2))
            if c.adaptive_threshold:
                c.adaptive_threshold = c.adaptive_threshold / math.sqrt(factor)
    if seed is not None:
        c.seed = seed
        if c.seed != seed:
            raise ValueError("种子超出范围。")
    return original
