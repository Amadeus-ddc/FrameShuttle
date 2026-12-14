# SPDX-License-Identifier: GPL-3.0-or-later
"""Discover capabilities from the opened scene. No file names, shot tables, IDs or fixed dimensions."""

from __future__ import annotations
import os
import json
import re
from pathlib import Path


def parse_frames(spec, current, first, last, step=1):
    if not spec or spec == "current":
        return [int(current)]
    if spec == "all":
        return list(range(first, last + 1, max(1, step)))
    out = []
    for token in spec.replace("，", ",").split(","):
        m = re.fullmatch(r"(-?\d+)(?:-(-?\d+)(?:x([1-9]\d*))?)?", token.strip())
        if not m:
            raise ValueError("帧号示例 1、1-12、1-12x2 或 all")
        a = int(m[1])
        b = int(m[2]) if m[2] else a
        if not -1048574 <= a <= b <= 1048574:
            raise ValueError("帧号范围非法")
        out.extend(range(a, b + 1, int(m[3] or 1)))
    return list(dict.fromkeys(out))


def trace_trees(trees):
    visited = set()
    for node_tree in trees:
        if not node_tree or node_tree.as_pointer() in visited:
            continue
        visited.add(node_tree.as_pointer())
        for node in node_tree.nodes:
            yield node
            child = getattr(node, "node_tree", None)
            if child and child.as_pointer() not in visited:
                trees.append(child)


def describe(bpy, scene):
    s = scene
    c = s.cycles
    r = s.render
    ip = r.image_settings
    settings = s.view_settings
    engine = r.engine
    comp = getattr(s, "compositing_node_group", None)
    compositor = bool(r.use_compositing and comp and len(comp.nodes))
    movies = bool(r.use_sequencer and s.sequence_editor and len(s.sequence_editor.strips))
    w = max(1, r.resolution_x * r.resolution_percentage // 100)
    h = max(1, r.resolution_y * r.resolution_percentage // 100)
    device = c.device if engine == "CYCLES" else ""
    act = [x for x in s.view_layers if x.use]
    mats = [m.node_tree for m in bpy.data.materials if m.use_nodes]
    if s.world and s.world.use_nodes:
        mats.append(s.world.node_tree)
    nodes = list(trace_trees(mats))
    features = sorted(set(n.bl_idname for n in nodes))
    typ = sorted(set(o.type for o in s.objects if not o.hide_render))
    use_volume = (
        "VOLUME" in typ
        or any("Volume" in i for i in features)
        or any(
            n.bl_idname == "ShaderNodeOutputMaterial" and n.inputs["Volume"].is_linked
            for n in nodes
        )
    )
    count_images = len(
        set(
            n.image.as_pointer()
            for n in nodes
            if n.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") and n.image
        )
    )
    d = dict(
        frame=int(s.frame_current),
        scene=s.name,
        engine=engine,
        device=device,
        dimensions=[w, h],
        size=[int(r.resolution_x), int(r.resolution_y)],
        percent=r.resolution_percentage,
        frames=[s.frame_start, s.frame_end, s.frame_step],
        pixel_aspect=[r.pixel_aspect_x, r.pixel_aspect_y],
        camera=(s.camera.name if s.camera else None),
        camera_type=(s.camera.data.type if s.camera else None),
        compositor=compositor,
        sequencer=movies,
        view_layers=len(act),
        types=typ,
        material_nodes=features,
        materials=len(mats),
        textures=count_images,
        objects=len(s.objects),
        motion_blur=r.use_motion_blur,
        volume=use_volume,
        exposure=settings.exposure,
        gamma=settings.gamma,
        dither=r.dither_intensity,
        view=settings.view_transform,
        look=settings.look,
        display=s.display_settings.display_device,
        format=ip.file_format,
        depth=ip.color_depth,
        channels=ip.color_mode,
        transparent=r.film_transparent,
        samples=c.samples,
        bounces=c.max_bounces,
        sample_clamp=[c.sample_clamp_direct, c.sample_clamp_indirect],
        adaptive=bool(c.use_adaptive_sampling),
        minimum=c.adaptive_min_samples,
        threshold=c.adaptive_threshold,
        seed=c.seed,
        seed_animation=c.use_animated_seed,
        denoise=c.use_denoising,
        denoiser=c.denoiser,
        denoise_channels=c.denoising_input_passes,
        prefilter=c.denoising_prefilter,
        denoise_quality=getattr(c, "denoising_quality", "HIGH"),
        denoise_gpu=c.denoising_use_gpu,
        tile=c.tile_size,
        auto_tile=c.use_auto_tile,
        film_exposure=c.film_exposure,
        world=bool(s.world),
        version=bpy.app.version_string,
        build=bpy.app.build_hash.decode("ascii"),
    )
    reasons = []

    def limit(condition, description):
        if condition:
            reasons.append(description)

    limit(engine != "CYCLES", "非 Cycles")
    limit(
        use_volume and bool(set(typ) - {"CAMERA", "LIGHT", "MESH", "EMPTY", "CURVE"}),
        "原生体积积分",
    )
    limit(bool(set(typ) & {"POINTCLOUD", "CURVES", "GREASEPENCIL", "VOLUME"}), "特殊图元")
    d["particles"] = any(bool(getattr(o, "particle_systems", None)) for o in s.objects)
    d["override_material"] = any(bool(getattr(l, "material_override", None)) for l in act)
    limit(d["particles"], "粒子系统")
    limit(d["display"] != "sRGB" or settings.gamma <= 0, "色彩输出")
    limit(bool(r.use_freestyle), "Freestyle")
    limit(
        getattr(s.render, "use_motion_blur", False)
        and getattr(s.render, "motion_blur_position", "CENTER") != "CENTER",
        "非中心快门",
    )
    limit(not s.camera, "未设置相机")
    limit(bool(s.camera and s.camera.data.type not in ("PERSP", "ORTHO")), "全景或自定义相机")
    limit(
        bool(
            getattr(s.world, "cycles", None)
            and getattr(s.world.cycles, "ao_factor", 0.0)
            and getattr(s.cycles, "use_ao_bounces", False)
        ),
        "环境光遮蔽",
    )
    limit(any(getattr(l, "use_pass_ambient_occlusion", False) for l in act), "环境光遮蔽通道")
    # The Blender preference may be enabled even when there are no images.
    # The snapshot inspector rejects actual sparse image buffers.
    d["texture_cache_option"] = bool(getattr(r, "use_texture_cache", False))
    limit(
        not 2 <= w <= 16384
        or not 2 <= h <= 16384
        or w * h > 33554432
        or not 0 < c.samples <= 65536,
        "独立设备资源上限",
    )
    limit(len(act) != 1, "视图层数量")
    limit(compositor, "需要原合成器")
    limit(movies, "需要原序列编辑器")
    limit(r.use_border, "渲染边界")
    limit(r.use_multiview, "多视图")
    limit(bool(c.shading_system), "OSL")
    limit(bool(getattr(c, "use_guiding", False)), "路径引导")
    limit(c.time_limit > 0, "原工程指定停止时间")
    limit(getattr(c, "use_sample_subset", False), "指定采样子集")
    limit(
        any(
            o.type not in ("LIGHT", "CAMERA", "EMPTY") and getattr(o, "is_shadow_catcher", False)
            for o in s.objects
        ),
        "阴影捕捉",
    )
    limit(
        any(
            getattr(n, "bl_idname", "")
            in ("ShaderNodeBevel", "ShaderNodeAmbientOcclusion", "ShaderNodeScript")
            for n in nodes
        ),
        "材质内部二次求交",
    )
    from first_device import caustic_objects

    d["caustic_objects"] = caustic_objects(bpy.data.objects)
    limit(d["caustic_objects"], "焦散")
    limit(
        settings.use_curve_mapping or getattr(settings, "use_white_balance", False),
        "自定义色彩曲线或白平衡",
    )
    limit(r.use_stamp, "渲染标记")
    limit(ip.color_management != "FOLLOW_SCENE", "文件色彩覆盖")
    ocio = os.environ.get("OCIO")
    bundled = Path(bpy.utils.resource_path("LOCAL")) / "datafiles/colormanagement/config.ocio"
    if not bundled.is_file():
        bundled = (
            Path(bpy.app.binary_path).parent
            / ("%d.%d" % bpy.app.version[:2])
            / "datafiles/colormanagement/config.ocio"
        )
    d["external_ocio"] = bool(ocio) and Path(ocio).resolve() != bundled.resolve()
    limit(d["external_ocio"], "外部 OCIO")
    limit(
        bool(
            ip.file_format != "PNG" or ip.color_depth != "8" or ip.color_mode not in ("RGB", "RGBA")
        ),
        "文件格式或位深",
    )
    limit(bool(c.use_denoising and c.denoiser != "OPENIMAGEDENOISE"), "其他降噪器")
    limit(
        any(getattr(l, "samples", 0) > 0 or getattr(l, "material_override", None) for l in act),
        "视图层覆盖",
    )
    limit(
        any(
            getattr(l, "use_pass_cryptomatte_object", False) or len(l.aovs) or len(l.lightgroups)
            for l in act
        ),
        "附加渲染通道",
    )
    d["native_reasons"] = reasons
    return d


def isolate_outputs(bpy):
    # Keep the final image. Additional File Output destinations may refer to production folders.
    muted = 0
    for n in trace_trees([getattr(s, "compositing_node_group", None) for s in bpy.data.scenes]):
        if n.bl_idname == "CompositorNodeOutputFile" and not n.mute:
            n.mute = True
            muted += 1
            if not n.mute:
                raise RuntimeError("无法隔离合成器附加文件输出。")
    for s in bpy.data.scenes:
        if getattr(s.render, "use_auto_generate_texture_cache", False):
            s.render.use_auto_generate_texture_cache = False
        if getattr(s.render, "use_compositor_frames_cache", False):
            s.render.use_compositor_frames_cache = False
    return muted


def use_gpu(bpy, kind="OPTIX"):
    pref = bpy.context.preferences.addons["cycles"].preferences
    pref.compute_device_type = kind
    pref.refresh_devices()
    active = []
    for d in pref.devices:
        d.use = d.type == kind and not active
        if d.use:
            active.append(d.name)
    if not active:
        raise RuntimeError("没有可用的 " + kind + " 设备")
    return active[0]


def atomic(path, obj):
    tmp = path.with_suffix(path.suffix + ".part")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    tmp.replace(path)
