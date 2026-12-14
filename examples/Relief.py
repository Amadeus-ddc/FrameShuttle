# SPDX-License-Identifier: GPL-3.0-or-later
"""Sample trusted builder. A ceramic relief made from a parameterized array of small, beveled tiles."""

from math import pi, cos, sin


def build(bpy, batch, options):
    import numpy as np
    from mathutils import Vector

    s = bpy.context.scene
    r = s.render
    s.name = "Relief"
    w = int(options.get("columns", 128))
    h = int(options.get("rows", 80))
    mode = options.get("method", "matrix")
    if not (4 <= w <= 400 and 4 <= h <= 400 and mode in ("matrix", "instances", "linked")):
        raise ValueError("array settings")
    r.engine = "CYCLES"
    s.cycles.samples = 32
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_min_samples = 8
    s.cycles.adaptive_threshold = 0.032
    s.cycles.max_bounces = 6
    s.cycles.use_denoising = True
    s.cycles.denoiser = "OPENIMAGEDENOISE"
    s.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    s.cycles.denoising_prefilter = "ACCURATE"
    r.resolution_x = 1500
    r.resolution_y = 960
    r.resolution_percentage = 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.image_settings.compression = 15
    r.film_transparent = False
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    world = bpy.data.worlds.new("Ambient")
    s.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.32, 0.45, 0.60, 1)
    bg.inputs["Strength"].default_value = 0.30

    def material(name, rgb, roughness=0.27, metallic=0.0):
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*rgb, 1.0)
        mat.use_nodes = True
        core = mat.node_tree.nodes.get("Principled BSDF")
        for slot, value in [
            ("Base Color", (*rgb, 1.0)),
            ("Roughness", roughness),
            ("Metallic", metallic),
            ("Coat Weight", 0.25),
        ]:
            core.inputs[slot].default_value = value
        return mat

    def aim(obj, position, center):
        obj.location = position
        obj.rotation_euler = (Vector(center) - Vector(position)).to_track_quat("-Z", "Y").to_euler()

    def area(name, position, energy, size, tint):
        lamp = bpy.data.lights.new(name, "AREA")
        lamp.energy = energy
        lamp.shape = "DISK"
        lamp.size = size
        lamp.color = tint
        aim(batch.object(name, lamp), position, (0, 0, 0.45))

    area("West", (-6.2, -3.0, 9.0), 1720, 4.3, (1.0, 0.86, 0.69))
    area("Skylight", (2.0, 5.0, 5.6), 1300, 4.1, (0.62, 0.81, 1.0))
    area("Strip", (8.0, -1.5, 5.4), 640, 2.6, (1.0, 0.77, 0.49))
    cam = bpy.data.cameras.new("Lens")
    s.camera = batch.object("Lens", cam)
    aim(s.camera, (4.8, -10.2, 10.4), (0.0, 0.0, 0.56))
    cam.lens = 52.0
    mbase = material("Plinth", (0.018, 0.045, 0.061), 0.54)
    board = np.array(
        [[[-32, -32, -0.009], [32, -32, -0.009]], [[-32, 32, -0.009], [32, 32, -0.009]]], dtype="f"
    )
    batch.object("Plinth", batch.grid("Base", board, uv=False, smooth=False, materials=(mbase,)))
    # Hexagonal prism, with a small bevel expressed as two extra rings.
    rings = [(0.536, 0.0), (0.536, 0.986), (0.523, 0.996), (0.500, 1.0)]
    vertices = [
        (rad * cos(a * pi / 3 + pi / 6), rad * sin(a * pi / 3 + pi / 6), z)
        for rad, z in rings
        for a in range(6)
    ]
    faces = [[5, 4, 3, 2, 1, 0]]
    for band in range(3):
        for k in range(6):
            i = band * 6 + k
            j = band * 6 + (k + 1) % 6
            faces.append([i, j, j + 6, i + 6])
    faces.append(list(range(18, 24)))
    idx = np.array([j for poly in faces for j in poly], dtype="i")
    offsets = np.cumsum([0] + list(map(len, faces)), dtype="i")
    colors = [
        ("Midnight", (0.006, 0.046, 0.089), 0.24, 0.16),
        ("Ocean", (0.008, 0.143, 0.186), 0.28, 0.04),
        ("Jade", (0.027, 0.395, 0.414), 0.23, 0.10),
        ("Celadon", (0.238, 0.596, 0.549), 0.28, 0.04),
        ("Porcelain", (0.88, 0.83, 0.66), 0.28, 0.06),
        ("Brass", (0.83, 0.395, 0.085), 0.22, 0.83),
    ]
    yy, xx = np.mgrid[:h, :w].astype("f")
    pitch = 11.8 / w
    x = (xx - (w - 1) / 2 + 0.5 * (yy % 2)) * pitch
    y = (yy - (h - 1) / 2) * pitch * 0.8660254
    a = np.hypot(x + 2.7, y - 0.42)
    b = np.hypot(x - 2.0, y + 1.6)
    terrain = (
        0.54 * np.sin(a * 2.7 - 0.43 * np.cos(2.3 * y))
        + 0.53 * np.cos(b * 2.35 + x * 0.54)
        + 0.27 * np.sin(y * 3.0 + 1.4 * x)
    )
    crest = (terrain + 1.36) / 2.72
    felt = np.clip(crest * 5.3, 0, 4.99).astype("i")
    felt[np.abs(crest - 0.650) < 0.025] = 5
    heights = 0.17 + 1.62 * crest
    zero = np.zeros_like(x)
    horizontal = np.full_like(x, pitch)
    points = np.dstack((x, y, zero))
    size = np.dstack((horizontal, horizontal, heights))
    for j, (name, rgb, rough, metal) in enumerate(colors):
        keep = felt == j
        if not keep.any():
            continue
        item = batch.mesh(
            name, vertices, idx, offsets=offsets, materials=(material(name, rgb, rough, metal),)
        )
        pos = points[keep]
        scale = size[keep]
        if mode == "matrix":
            batch.instances_matrix(name, item, batch.transforms(pos, scale=scale))
        elif mode == "linked":
            batch.linked(name, item, pos, scale=scale)
        else:
            batch.instances(name, item, pos, scale=scale)
    print("RELIEF", w * h, mode, flush=True)
