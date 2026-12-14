# SPDX-License-Identifier: GPL-3.0-or-later
"""Resource decisions for a new project. This API accepts dimensions, feature flags
and budgets only. No object names, project files, frame numbers, hashes or images.
"""

# From the standard Cycles ViewLayer pass switches. Leave unknown passes alone.
OPTIONAL_PASSES = tuple(
    "use_pass_" + token
    for token in (
        "z mist normal vector position uv object_index material_index "
        "diffuse_direct diffuse_indirect diffuse_color glossy_direct glossy_indirect glossy_color "
        "ambient_occlusion transmission_direct transmission_indirect transmission_color "
        "emit environment shadow"
    ).split()
)


def decide(
    *,
    width,
    height,
    volume,
    free_mib,
    memory_gib,
    views,
    frames,
    oidn,
    auto_tile,
    tile,
    tiles="auto",
    no_persistent=False,
    main_only=False,
    png_compression=None,
):
    if min(width, height, views, frames, tile) < 1:
        raise ValueError("无效的资源计划输入。")
    if tiles not in ("auto", "source", "whole"):
        raise ValueError("未知分块模式。")
    reserve = max(4400, 1800 + width * height * 512 // 1048576)
    enough = free_mib > reserve and memory_gib >= 6.0
    # Full-frame scheduling changes some stochastic volume paths. Preserve
    # the original partitions unless the caller explicitly asks to merge.
    can_merge = tiles == "whole" or (tiles == "auto" and not volume)
    merge = enough and views == 1 and can_merge and auto_tile and max(width, height) > tile
    drop = bool(main_only and views == 1 and frames == 1)
    return dict(
        use_gpu_oidn=bool(enough and oidn),
        tile=max(width, height) if merge else tile,
        persist=bool(frames > 1 and enough and not no_persistent),
        volume=bool(volume),
        tiles=tiles,
        headroom=bool(enough),
        memory_target_mib=reserve,
        only_combined=drop,
        compression=15 if png_compression is not None and png_compression > 60 else None,
    )


def combined_target(s, *, drop_passes=True):
    r = s.render
    # Z can affect visibility even for a single flattened image.
    # The low-memory EXR path keeps the original passes. Its eligibility
    # should not be tied to whether dropping any of them would be safe.
    if drop_passes and getattr(r, "use_motion_blur", False):
        return False
    if any(
        getattr(o, "type", "") in ("GPENCIL", "GREASEPENCIL") for o in getattr(s, "objects", ())
    ):
        return False
    if r.image_settings.file_format not in (
        "PNG",
        "TIFF",
        "JPEG",
        "WEBP",
        "BMP",
        "TARGA",
        "TARGA_RAW",
    ):
        return False
    comp = getattr(s, "compositing_node_group", None)
    if r.use_compositing and comp and len(comp.nodes):
        return False
    if r.use_sequencer and s.sequence_editor and len(s.sequence_editor.strips):
        return False
    if r.use_multiview or r.use_freestyle or r.use_stamp or r.use_render_cache:
        return False
    layers = [v for v in s.view_layers if v.use]
    if len(layers) != 1:
        return False
    layer = layers[0]
    if (
        not layer.use_pass_combined
        or layer.material_override
        or len(layer.aovs)
        or len(layer.lightgroups)
    ):
        return False
    if any(
        getattr(layer, "use_pass_cryptomatte_" + k, False) for k in ("object", "material", "asset")
    ):
        return False
    return True


def apply(s, job, frame_count):
    r = s.render
    c = s.cycles
    gpu = job["gpu"]
    ip = r.image_settings
    w = max(1, r.resolution_x * r.resolution_percentage // 100)
    h = max(1, r.resolution_y * r.resolution_percentage // 100)
    config = decide(
        width=w,
        height=h,
        volume=job["has_volume"],
        free_mib=gpu.get("free", gpu["total"] - gpu["used"]),
        memory_gib=job["memory_gib"],
        views=len(s.view_layers),
        frames=frame_count,
        oidn=c.use_denoising and c.denoiser == "OPENIMAGEDENOISE",
        auto_tile=c.use_auto_tile,
        tile=c.tile_size,
        tiles=job.get("tiles", "auto"),
        no_persistent=job.get("no_persistent_data", False),
        main_only=combined_target(s),
        png_compression=ip.compression if ip.file_format == "PNG" else None,
    )
    if config["use_gpu_oidn"]:
        c.denoising_use_gpu = True
    if config["tile"] != c.tile_size:
        c.tile_size = config["tile"]
    r.use_persistent_data = config["persist"]
    dropped = []
    if config["only_combined"]:
        layer = s.view_layers[0]
        for prop in OPTIONAL_PASSES:
            if getattr(layer, prop, False) and not layer.is_property_readonly(prop):
                setattr(layer, prop, False)
                dropped.append(prop)
    if config["compression"] is not None:
        ip.compression = config["compression"]
    config.update(
        gpu_denoiser=c.denoising_use_gpu,
        tile=c.tile_size,
        dropped_passes=dropped,
        compression=ip.compression if ip.file_format == "PNG" else None,
    )
    return config
