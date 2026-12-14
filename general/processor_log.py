# SPDX-License-Identifier: GPL-3.0-or-later
"""Record routing decisions independently of the CLI label.
Board utilization is sampled across the adapter. It cannot attribute power to one process.
"""


def configuration(engine, scene_device, compute, enabled, override=False, osl=False):
    if engine != "CYCLES":
        choice = engine
    elif scene_device == "CPU":
        choice = "CPU"
    elif override:
        choice = "CUDA"
    elif enabled != "source":
        choice = "OPTIX"
    elif compute == "NONE":
        choice = "CPU_DEFAULT"
    else:
        choice = "PROJECT"
    return dict(
        selection=choice,
        engine=engine,
        scene_device=scene_device,
        compute=compute,
        shading=("OSL" if osl else "SVM") if engine == "CYCLES" else None,
        configured_device=enabled,
        override=bool(override),
    )


def current(bpy, scene, enabled, policy):
    engine = scene.render.engine
    if engine != "CYCLES":
        return configuration(engine, None, None, enabled)
    addon = bpy.context.preferences.addons.get("cycles")
    compute = getattr(getattr(addon, "preferences", None), "compute_device_type", None)
    c = scene.cycles
    return configuration(
        engine,
        c.device,
        compute,
        enabled,
        (policy or {}).get("precompiled", False),
        bool(getattr(c, "shading_system", False)),
    )


def decision(info, worker):
    frames = worker.get("frames", [])
    if worker["backend"] in ("inspect", "compile") or not frames:
        return "NO_RENDER"
    if worker["backend"] == "independent":
        return "INDEPENDENT"
    if worker["backend"] == "split":
        return "OPTIX_SPLIT"
    selections = set()
    for frame in frames:
        choice = (frame.get("processor") or {}).get("selection")
        if not choice:
            choice = "UNVERIFIED"
        selections.add(choice)
    return ",".join(sorted(selections))


def comparable(route):
    return route in (
        "OPTIX",
        "CUDA",
        "INDEPENDENT",
        "OPTIX_SPLIT",
        "BLENDER_EEVEE",
        "BLENDER_EEVEE_NEXT",
    )


def usage(stages):
    values = list(stages.values())
    if not values:
        return dict(status="no_stage")
    taken = sum(row.get("sampled_s", 0.0) for row in values)
    length = sum(row["seconds"] for row in values)
    peaks = [v.get("peak_utilization") for v in values]
    good = all(v is not None for v in peaks)
    high = max(peaks) if good else None
    status = "missing" if not good else "activity_sampled" if high > 0 else "no_activity_sampled"
    return dict(
        status=status,
        peak_utilization=high,
        sampled_s=taken,
        process_s=length,
        coverage=taken / length if length > 0 else None,
    )


def eligibility(selection, activity):
    # Guard against counting idle board energy as the cost of a CPU task.
    return (
        comparable(selection)
        and activity.get("status") == "activity_sampled"
        and (activity.get("coverage") or 0) >= 0.8
    )
