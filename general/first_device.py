# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognize caustic settings on object data."""


def flag(owner, prop):
    return bool(getattr(getattr(owner, "cycles", None), prop, False) or getattr(owner, prop, False))


def caustic_objects(objects):
    # Modern Blender stores both switches on Object.cycles. Include collection
    # instances and modifiers by using the datablock inventory at the caller.
    return any(flag(o, "is_caustics_caster") or flag(o, "is_caustics_receiver") for o in objects)
