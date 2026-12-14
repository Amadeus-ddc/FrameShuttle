# SPDX-License-Identifier: GPL-3.0-or-later
"""A new parametric gallery with a curved timber canopy and a bronze orrery.
Use BuildRender.py, which supplies the local ProfileSweep and ModelBatch modules.
The procedural paths are generated from dimensions, no external geometry or textures.
"""

from math import pi, cos, sin
import numpy as np


def canopy(count, steps, phase):
    along = np.linspace(-8.0, 15.0, count)[:, None]
    phi = np.linspace(0.0, pi, steps)[None, :]
    lift = np.sin(phi)
    center = 0.62 * np.sin(0.395 * along + phase)
    span = 5.10 + 0.23 * np.cos(0.28 * along + phase)
    x = span * np.cos(phi) + center * lift**2
    z = (
        0.10
        + (6.7 + 0.55 * np.cos(0.36 * along - 0.6)) * lift
        + 0.28 * np.sin(3 * phi + 0.30 * along) * lift
    )
    y = along + 0.74 * np.sin(phi * 2.0 + along * 0.36 + phase) * lift**2
    # The rounded section is defined using a physical chord radius in meters.
    half = min(0.115, 6.2 / count)
    thick = 0.227
    r = 0.021
    profile = []
    for i, (xx, yy) in enumerate([(1, 1), (-1, 1), (-1, -1), (1, -1)]):
        for t in np.linspace(i * pi / 2.0, (i + 1) * pi / 2.0, 5):
            profile.append((xx * (half - r) + r * cos(t), yy * (thick - r) + r * sin(t)))
    return dict(
        paths=np.stack((x, y, z), axis=2),
        radius=1.0 + 0.05 * np.sin(phi * 3.0 + along * 0.09),
        profile=profile,
        tilt=0.17 * np.sin(0.31 * along + phase) * lift,
        up=(0.0, 1.0, 0.0),
        caps=True,
    )


def instrument(steps, phase, yaw=0.128):
    t = np.linspace(0.0, 2 * pi, steps, endpoint=False)
    circles = []
    for index in range(7):
        radius = 1.91 - index * 0.163
        drift = (index - 3) * 0.052
        x = radius * np.cos(t)
        z = radius * np.sin(t)
        angle = (index - 3) * 0.193
        twist = (index - 2) * yaw
        xx = x * cos(angle) + z * sin(angle)
        zz = z * cos(angle) - x * sin(angle)
        circles.append(
            np.stack(
                (
                    xx * cos(twist),
                    9.7 + xx * sin(twist) + drift + 0.09 * np.cos(2.0 * t + phase),
                    2.56 + zz,
                ),
                axis=1,
            )
        )
    rad = np.array([0.08, 0.025, 0.023, 0.017, 0.032, 0.019, 0.05])[:, None]
    return dict(paths=np.stack(circles), closed=True, radius=rad, sides=16, up=(0.0, 1.0, 0.0))


def build(bpy, batch, options):
    import ProfileSweep as sweep
    from mathutils import Vector
    from time import perf_counter
    import json

    allowed = {
        "width",
        "height",
        "samples",
        "ribs",
        "steps",
        "phase",
        "angle",
        "backend",
        "workers",
        "bevel",
        "seed",
    }
    if set(options) - allowed:
        raise ValueError("Unknown options " + repr(sorted(set(options) - allowed)))

    def integer(k, d, lo, hi):
        q = options.get(k, d)
        if type(q) != int or not lo <= q <= hi:
            raise ValueError(k)
        return q

    def scalar(k, d, lo, hi):
        q = float(options.get(k, d))
        if not lo <= q <= hi:
            raise ValueError(k)
        return q

    count = integer("ribs", 76, 18, 180)
    steps = integer("steps", 145, 19, 400)
    phase = scalar("phase", 0.3, -pi, pi)
    sideview = scalar("angle", 0.66, -1.35, 1.35)
    backend = options.get("backend", "auto")
    workers = integer("workers", 4, 1, 16)
    bevel = options.get("bevel", True)
    if type(bevel) != bool:
        raise ValueError("bevel")
    s = bpy.context.scene
    s.name = "The tidal gallery"
    r = s.render
    r.engine = "CYCLES"
    r.resolution_x = integer("width", 1600, 32, 8192)
    r.resolution_y = integer("height", 1000, 32, 8192)
    r.resolution_percentage = 100
    ip = r.image_settings
    ip.file_format = "PNG"
    ip.color_mode = "RGB"
    ip.color_depth = "8"
    ip.compression = 15
    c = s.cycles
    c.device = "GPU"
    c.samples = integer("samples", 48, 1, 2048)
    c.seed = integer("seed", 2311, 0, 1000000)
    c.max_bounces = 7
    c.diffuse_bounces = 3
    c.glossy_bounces = 4
    c.use_adaptive_sampling = False
    c.use_denoising = True
    c.denoiser = "OPENIMAGEDENOISE"
    c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    c.denoising_prefilter = "ACCURATE"
    c.denoising_use_gpu = False
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = 0.05
    s.world = bpy.data.worlds.new("Blue hour")
    s.world.use_nodes = True
    sky = s.world.node_tree
    light_node = next(n for n in sky.nodes if n.bl_idname == "ShaderNodeBackground")
    tc = sky.nodes.new("ShaderNodeTexCoord")
    xyz = sky.nodes.new("ShaderNodeSeparateXYZ")
    grad = sky.nodes.new("ShaderNodeValToRGB")
    grad.color_ramp.interpolation = "EASE"
    a, b = grad.color_ramp.elements
    a.position = 0.018
    a.color = (1.47, 1.115, 0.77, 1.0)
    b.position = 0.298
    b.color = (0.063, 0.194, 0.442, 1.0)
    grad.color_ramp.elements.new(0.126).color = (0.425, 0.732, 1.06, 1.0)
    sky.links.new(tc.outputs["Generated"], xyz.inputs[0])
    sky.links.new(xyz.outputs["Z"], grad.inputs[0])
    sky.links.new(grad.outputs[0], light_node.inputs["Color"])
    light_node.inputs["Strength"].default_value = 0.57

    def place(name, data, where=None, look=None):
        a = batch.object(name, data)
        if where is not None:
            a.location = where
        if look is not None:
            a.rotation_euler = (Vector(look) - a.location).to_track_quat("-Z", "Y").to_euler()
        return a

    def material(name, col, rough=0.41, metal=0.0, glow=0.0, grain=False, round_edge=False):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        tree = m.node_tree
        shader = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
        for k, v in [("Base Color", (*col, 1.0)), ("Roughness", rough), ("Metallic", metal)]:
            shader.inputs[k].default_value = v
        if glow:
            shader.inputs["Emission Color"].default_value = (*col, 1.0)
            shader.inputs["Emission Strength"].default_value = glow
        if grain:
            coords = tree.nodes.new("ShaderNodeTexCoord")
            mapping = tree.nodes.new("ShaderNodeVectorMath")
            mapping.operation = "MULTIPLY"
            mapping.inputs[1].default_value = (42.0, 3.0, 1.0)
            tex = tree.nodes.new("ShaderNodeTexNoise")
            tex.inputs["Scale"].default_value = 2.1
            tex.inputs["Detail"].default_value = 3.0
            tex.inputs["Roughness"].default_value = 0.45
            ramp = tree.nodes.new("ShaderNodeValToRGB")
            for knot, pos, k in zip(ramp.color_ramp.elements, (0.24, 0.78), (0.65, 1.28)):
                knot.position = pos
                knot.color = (*(t * k for t in col), 1.0)
            tree.links.new(coords.outputs["UV"], mapping.inputs[0])
            tree.links.new(mapping.outputs[0], tex.inputs["Vector"])
            tree.links.new(tex.outputs["Fac"], ramp.inputs[0])
            tree.links.new(ramp.outputs[0], shader.inputs["Base Color"])
        if round_edge and bevel:
            node = tree.nodes.new("ShaderNodeBevel")
            node.samples = 3
            node.inputs["Radius"].default_value = 0.009
            tree.links.new(node.outputs["Normal"], shader.inputs["Normal"])
        return m

    ash = material("Golden cedar", (0.48, 0.206, 0.07), 0.345, grain=True)
    oak = material("Pale ash", (0.62, 0.36, 0.17), 0.39, grain=True)
    brass = material("Bronze", (0.86, 0.446, 0.113), 0.235, 0.93)
    dark = material("Anodized edge", (0.019, 0.036, 0.046), 0.3, 0.61)
    marble = material("Stone paving", (0.368, 0.352, 0.316), 0.3, 0.01, round_edge=True)
    inlay = material("Warm stone", (0.455, 0.402, 0.345), 0.3, 0.04, round_edge=True)
    pool = material("Reflecting pools", (0.014, 0.089, 0.113), 0.133, 0.62)
    water = pool.node_tree
    coords = water.nodes.new("ShaderNodeTexCoord")
    stretch = water.nodes.new("ShaderNodeVectorMath")
    stretch.operation = "MULTIPLY"
    stretch.inputs[1].default_value = (0.47, 2.18, 0.1)
    noise = water.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 3.1
    noise.inputs["Detail"].default_value = 4.0
    bump = water.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 0.012
    bump.inputs["Strength"].default_value = 0.36
    water.links.new(coords.outputs["Object"], stretch.inputs[0])
    water.links.new(stretch.outputs[0], noise.inputs["Vector"])
    water.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    water.links.new(
        bump.outputs["Normal"],
        next(n for n in water.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled").inputs["Normal"],
    )
    umber = material("Earth", (0.18, 0.132, 0.08), 0.67)
    lamp = material("Warm diffuser", (1.0, 0.513, 0.183), 0.4, 0.02, 3.3)
    figures = material("Mineral blue", (0.013, 0.09, 0.101), 0.14, 0.62)

    def box_group(name, boxes, materials):
        unit = np.array(
            [
                [-1, -1, -1],
                [1, -1, -1],
                [1, 1, -1],
                [-1, 1, -1],
                [-1, -1, 1],
                [1, -1, 1],
                [1, 1, 1],
                [-1, 1, 1],
            ],
            np.float32,
        )
        pattern = np.array(
            [[3, 2, 1, 0], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]],
            np.int32,
        )
        b = np.asarray(boxes, np.float64)
        vertices = b[:, None, :3] + 0.5 * unit * b[:, None, 3:6]
        faces = pattern[None, :, :] + np.arange(len(boxes), dtype=np.int32)[:, None, None] * 8
        mesh = batch.mesh(
            name,
            vertices.reshape(-1, 3),
            faces.reshape(-1, 4),
            materials=materials,
            material_ids=np.repeat(b[:, 6].astype(np.int32), 6),
        )
        return place(name, mesh)

    def publish(label, config, materials, labels, cap=0):
        t = perf_counter()
        out = sweep.sweep(**config, backend=backend, workers=workers)
        split = perf_counter()
        data = out.mesh(batch, label, materials=materials, side_material=labels, end_material=cap)
        item = place(label, data)
        print(
            "SWEEP "
            + json.dumps(
                dict(
                    name=label,
                    backend=out.backend,
                    vertices=len(data.vertices),
                    edges=len(data.edges),
                    faces=len(data.polygons),
                    coordinates_s=split - t,
                    mesh_s=perf_counter() - split,
                )
            ),
            flush=True,
        )
        return item

    lanes = canopy(count, steps, phase)
    labels = np.zeros((count, 1, len(lanes["profile"])), dtype=np.int32)
    labels[::4] = 1
    labels[1::5] = 1
    labels[6::17] = 2
    labels[:, :, 4] = 2
    labels[:, :, 14] = 2
    publish("Vault", lanes, (ash, oak, brass, dark), labels, 3)
    publish(
        "Orbits",
        instrument(max(144, steps * 2), phase, 0.31),
        (brass, lamp),
        np.array([0, 1, 0, 0, 1, 0, 0])[:, None, None],
    )
    stone = [(0, 2.0, -0.61, 34, 55, 0.65, 0), (0, 2.0, -0.23, 3.25, 37.0, 0.32, 0)]
    for sign in (-1, 1):
        stone += [
            (sign * 5.3, 2.0, -0.09, 1.52, 30.0, 0.42, 0),
            (sign * 3.092, 2.0, -0.112, 3.015, 32.0, 0.052, 1),
            (sign * 1.63, 2.0, 0.002, 0.069, 35.0, 0.105, 2),
            (sign * 1.584, 2.0, 0.049, 0.023, 35.0, 0.013, 3),
            (sign * 4.52, 2.0, 0.004, 0.052, 30.0, 0.23, 3),
            (sign * 4.72, 2.0, 0.165, 0.048, 29.0, 0.12, 2),
        ]
        for col in range(35):
            y = -14.5 + col
            stone.append(
                (sign * 0.791, y, 0.00, 1.568, 0.989, 0.095, 4 + (col + int(sign > 0)) % 2)
            )
    box_group("Promenade", stone, (dark, pool, brass, lamp, marble, inlay))
    box_group(
        "Monument base",
        [
            (0.0, 9.7, 0.28, 2.7, 1.34, 0.48, 0),
            (0.0, 9.7, 0.527, 2.76, 1.39, 0.03, 1),
            (0.0, 9.7, 0.59, 2.12, 1.12, 0.12, 0),
            (0.0, 9.7, 1.55, 0.042, 0.042, 1.9, 1),
        ],
        (dark, brass),
    )
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=96, ring_count=48, radius=0.652, location=(0.0, 9.7, 2.56)
    )
    sphere = bpy.context.object
    sphere.name = "Ocean stone"
    sphere.data.materials.append(figures)
    sphere.data.polygons.foreach_set("use_smooth", np.ones(len(sphere.data.polygons), np.bool_))
    # Three silhouettes in the distance. Actual depth, not a background photograph.
    for i in range(3):
        xx = np.linspace(-150.0, 150.0, 1201)
        base = 1.45 + 1.6 * i
        zz = (
            base
            + 1.4 * np.sin(xx * 0.102 + 1.26 * i)
            + 0.57 * np.cos(0.184 * xx - 1.5 * i)
            + 0.18 * np.sin(0.821 * xx + i)
        )
        zz += (
            0.16 * np.sin(xx * 1.19 + i * 0.24)
            + 0.08 * np.sin(xx * 2.97 + i * 0.15)
            + 0.063 * np.sin(xx * 5.63 - i)
        )
        y = np.full_like(xx, 32.0 + i * 14.0)
        roof = np.stack((xx, y, zz), axis=1)
        low = roof.copy()
        low[:, 2] = -4.0
        hill = material(
            "Haze " + str(i),
            [(0.013, 0.048, 0.083), (0.057, 0.152, 0.268), (0.23, 0.436, 0.55)][i],
            0.86,
            glow=0.6,
        )
        grid = batch.grid(
            "Ridgeline", np.stack((low, roof)), uv=False, smooth=False, materials=(hill,)
        )
        place("Hills " + str(i), grid)
    box_group("Terrace", [(0.0, 35.0, -0.65, 210.0, 28.0, 0.71, 0)], (umber,))

    def light(name, source, target, strength, col, width=None, height=None):
        a = bpy.data.lights.new(name, "AREA" if width else "SUN")
        a.color = col
        a.energy = strength
        if width:
            a.shape = "RECTANGLE"
            a.size = width
            a.size_y = height or width
        else:
            a.angle = 0.13
        place(name, a, source, target)

    light("Amber sun", (-11.0, -5.5, 9.2), (2.0, 3.0, 0.0), 4.45, (1.0, 0.78, 0.48))
    light("Overhead", (-0.55, 5.3, 5.6), (0.0, 7.0, 1.6), 672.0, (1.0, 0.762, 0.514), 1.7, 7.1)
    light(
        "Sculpture grazing", (2.7, 12.6, 3.5), (0.0, 9.7, 2.4), 425.0, (0.67, 0.84, 1.0), 1.5, 3.3
    )
    light("Entry", (-0.9, -11.0, 4.0), (0.0, -0.4, 2.0), 560.0, (1.0, 0.91, 0.76), 7.0, 2.8)
    camera = bpy.data.cameras.new("Gallery perspective")
    camera.lens = 25.4
    s.camera = place("Camera", camera, (sideview, -12.65, 1.92), (0.0, 7.0, 2.99))
    s.frame_start = s.frame_end = 1
