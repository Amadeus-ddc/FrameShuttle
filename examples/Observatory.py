# SPDX-License-Identifier: GPL-3.0-or-later
"""A configurable polygonal volume and optics test, generated entirely from primitives.

Use BuildRender.py with an optional JSON dictionary. The model stands on its own.
No render backend imports this file or uses any of these parameter defaults.
"""

from math import sin, cos, pi, radians


def build(bpy, batch, options):
    from mathutils import Vector, Matrix
    import numpy as np

    s = bpy.context.scene
    s.name = "Observatory"
    r = s.render
    r.engine = "CYCLES"
    c = s.cycles

    def integer(key, default, a, b):
        x = options.get(key, default)
        if type(x) != int or not a <= x <= b:
            raise ValueError(key)
        return x

    def flag(key, default):
        x = options.get(key, default)
        if type(x) != bool:
            raise ValueError(key)
        return x

    allowed = {
        "width",
        "height",
        "samples",
        "tile",
        "auto_tile",
        "adaptive",
        "minimum",
        "threshold",
        "angle",
        "medium",
        "view",
        "seed",
        "motion",
        "bounces",
        "denoise",
        "density",
        "ribs",
        "transparent",
        "exposure",
        "blades",
    }
    unexpected = set(options) - allowed
    if unexpected:
        raise ValueError("Unknown option " + str(sorted(unexpected)))
    r.resolution_x = integer("width", 1280, 32, 8192)
    r.resolution_y = integer("height", 800, 32, 8192)
    r.resolution_percentage = 100
    r.film_transparent = flag("transparent", False)
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA" if r.film_transparent else "RGB"
    r.image_settings.color_depth = "8"
    r.image_settings.compression = 15
    c.samples = integer("samples", 32, 1, 2048)
    c.use_auto_tile = flag("auto_tile", True)
    c.tile_size = integer("tile", 512, 32, 8192)
    c.use_adaptive_sampling = flag("adaptive", True)
    c.adaptive_threshold = float(options.get("threshold", 0.035))
    c.adaptive_min_samples = integer("minimum", 8, 1, 1024)
    c.max_bounces = integer("bounces", 6, 1, 48)
    c.volume_bounces = 2
    c.seed = integer("seed", 71, 0, 10000000)
    c.use_denoising = flag("denoise", True)
    c.denoiser = "OPENIMAGEDENOISE"
    c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    c.denoising_prefilter = "ACCURATE"
    c.denoising_use_gpu = False
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = float(options.get("exposure", -0.35))
    s.world = bpy.data.worlds.new("Dusk")
    s.world.use_nodes = True
    back = s.world.node_tree.nodes.get("Background")
    back.inputs["Color"].default_value = (0.105, 0.18, 0.31, 1)
    back.inputs["Strength"].default_value = 0.33

    def finish(obj, m):
        obj.data.materials.append(m)
        return obj

    def enamel(name, rgb, metal, rough, glow=0):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        m.diffuse_color = (*rgb, 1.0)
        bsdf = m.node_tree.nodes.get("Principled BSDF")
        for k, v in [
            ("Base Color", (*rgb, 1.0)),
            ("Metallic", metal),
            ("Roughness", rough),
            ("Emission Strength", glow),
            ("Emission Color", (*rgb, 1.0)),
        ]:
            bsdf.inputs[k].default_value = v
        return m

    brass = enamel("Brushed gold", (0.83, 0.36, 0.075), 0.82, 0.21)
    stone = enamel("Deep green slate", (0.019, 0.053, 0.057), 0.31, 0.26)
    bronze = enamel("Chased bronze", (0.25, 0.084, 0.012), 0.88, 0.32)
    sun = enamel("Sun", (0.99, 0.44, 0.09), 0.06, 0.16, 3.9)
    copper = enamel("Burnished copper", (0.78, 0.165, 0.044), 0.91, 0.16)
    ivory = enamel("Ivory", (0.88, 0.71, 0.44), 0.1, 0.23)
    blue = enamel("Night lacquer", (0.01, 0.153, 0.25), 0.57, 0.15)
    center = Vector((0.0, 0.0, 2.75))

    def block(pos, dim, mat, edge=0.035):
        bpy.ops.mesh.primitive_cube_add(size=1, location=pos)
        ob = bpy.context.object
        ob.data.transform(Matrix.Diagonal((*dim, 1)))
        if edge:
            mod = ob.modifiers.new("Polished bevel", "BEVEL")
            mod.width = edge
            mod.segments = 3
        return finish(ob, mat)

    def torus(radius, minor, rot, mat, pos=center):
        bpy.ops.mesh.primitive_torus_add(
            major_segments=112,
            minor_segments=12,
            major_radius=radius,
            minor_radius=minor,
            location=pos,
            rotation=rot,
        )
        ob = finish(bpy.context.object, mat)
        ob.data.polygons.foreach_set("use_smooth", np.ones(len(ob.data.polygons), dtype=bool))
        return ob

    def orb(radius, pos, mat):
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=4, radius=radius, location=pos)
        ob = finish(bpy.context.object, mat)
        ob.data.polygons.foreach_set("use_smooth", np.ones(len(ob.data.polygons), dtype=bool))
        return ob

    block((0, 0, -0.13), (22, 22, 0.24), stone)
    for z, radius, h, m in [
        (0.07, 2.84, 0.14, bronze),
        (0.18, 2.66, 0.10, brass),
        (0.34, 2.62, 0.23, stone),
        (0.48, 2.52, 0.05, brass),
        (0.55, 2.33, 0.09, stone),
    ]:
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=128, radius=radius, depth=h, location=(0, 0, z)
        )
        ob = finish(bpy.context.object, m)
        mod = ob.modifiers.new("Edge", "BEVEL")
        mod.width = min(0.027, h / 3)
        mod.segments = 3
    for radius in [2.21, 2.26, 2.3]:
        torus(radius, 0.012, (0, 0, 0), brass, (0, 0, 0.60))
    for i in range(3):
        torus(
            2.07 - 0.27 * i,
            0.053 - 0.008 * i,
            (pi / 2 + radians(i * 22 - 16), radians(12 + i * 9), radians(i * 57 - 33)),
            (brass, copper, ivory)[i],
        )
    torus(0.94, 0.067, (0.35, -0.31, 0.15), brass)
    orb(0.67, center, sun)
    hand = float(options.get("angle", 1.24))
    planet = orb(0.245, center + Vector((1.37 * cos(hand), -0.84, 1.37 * sin(hand))), blue)
    orb(0.132, center + Vector((-1.86, -0.23, -0.58)), copper)
    if flag("motion", False):
        r.use_motion_blur = True
        r.motion_blur_shutter = 0.52
        s.frame_start = 1
        s.frame_end = 3
        for frame, step in ((1, -0.32), (3, 0.32)):
            planet.location = center + Vector(
                (1.37 * cos(hand + step), -0.84, 1.37 * sin(hand + step))
            )
            planet.keyframe_insert("location", frame=frame)
        s.frame_set(2)
    # The engraved scale stays editable as one geometry node instance group.
    n = integer("ribs", 240, 12, 20000)
    vertices = [(x / 2, y / 2, z / 2) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    mark = batch.mesh("Scale", vertices, faces, materials=(ivory,))
    a = np.arange(n) * 2 * pi / n
    major = np.arange(n) % 10 == 0
    pos = np.stack((2.09 * np.cos(a), 2.09 * np.sin(a), np.full(n, 0.61)), axis=1)
    rot = np.stack((a * 0, a * 0, a), axis=1)
    size = np.stack(
        (np.where(major, 0.22, 0.087), np.full(n, min(0.021, 6 / n)), np.full(n, 0.022)), axis=1
    )
    batch.instances_matrix("Graduations", mark, batch.transforms(pos, rotation=rot, scale=size))
    count = integer("blades", 16, 6, 56)
    for i in range(count):
        ang = pi * (i + 0.5) / count
        x, y = 5.15 * cos(ang), 5.15 * sin(ang)
        shutter = block((x, y, 3.7), (0.8, 12 / count, 7.4), stone, 0.046)
        shutter.rotation_euler.z = ang + 0.8
        edge = block(
            (x - 0.38 * cos(ang), y - 0.38 * sin(ang), 3.68), (0.065, 0.055, 7.32), brass, 0.012
        )
        edge.rotation_euler.z = ang

    def point_at(ob, target):
        ob.rotation_euler = (Vector(target) - ob.location).to_track_quat("-Z", "Y").to_euler()

    def lamp(name, pos, style, energy, tint, radius):
        l = bpy.data.lights.new(name, style)
        l.energy = energy
        l.color = tint
        if style == "AREA":
            l.shape = "DISK"
            l.size = radius
        else:
            l.shadow_soft_size = radius
        ob = bpy.data.objects.new(name, l)
        s.collection.objects.link(ob)
        ob.location = pos
        point_at(ob, center)
        return l

    lamp("Window", (-3.2, -3.1, 5.3), "AREA", 810, (0.99, 0.62, 0.32), 4.2)
    lamp("Skylight", (3.5, -0.82, 6.15), "AREA", 1560, (0.33, 0.64, 1.0), 3.0)
    lamp("Rim", (-4.1, 5.7, 6.4), "AREA", 6420, (0.49, 0.76, 1.0), 0.84)
    lamp("Pool", (0, -0.5, 3.32), "POINT", 40, (1.0, 0.42, 0.08), 0.64)
    vista = options.get("view", "wide")
    if vista not in ("wide", "inside", "ortho"):
        raise ValueError("view")
    cam = bpy.data.cameras.new("Lens")
    ob = bpy.data.objects.new("Observatory camera", cam)
    s.collection.objects.link(ob)
    s.camera = ob
    ob.location = (3.9, -10.2, 4.65) if vista != "inside" else (-1.82, -4.71, 2.04)
    point_at(ob, center - (0.18 * Vector((0, 0, 1))))
    cam.lens = 44 if vista != "inside" else 33
    if vista == "ortho":
        cam.type = "ORTHO"
        cam.ortho_scale = 8.8
    else:
        cam.dof.use_dof = True
        cam.dof.focus_distance = (center - ob.location).length
        cam.dof.aperture_fstop = 1.4
    state = options.get("medium", "uniform")
    if state not in ("uniform", "noise", "nested", "clear"):
        raise ValueError("medium")
    density = float(options.get("density", 0.07))
    if not 0 <= density <= 3:
        raise ValueError("density")

    def fog(pos, dim, depth, noise, tint):
        m = bpy.data.materials.new("Veil")
        m.use_nodes = True
        tree = m.node_tree
        tree.nodes.remove(tree.nodes.get("Principled BSDF"))
        v = tree.nodes.new("ShaderNodeVolumePrincipled")
        tree.links.new(v.outputs[0], tree.nodes.get("Material Output").inputs["Volume"])
        v.inputs["Color"].default_value = (*tint, 1)
        v.inputs["Density"].default_value = depth
        v.inputs["Anisotropy"].default_value = 0.36
        if noise:
            xyz = tree.nodes.new("ShaderNodeTexCoord")
            pattern = tree.nodes.new("ShaderNodeTexNoise")
            pattern.inputs["Scale"].default_value = 3.55
            pattern.inputs["Detail"].default_value = 2.1
            multiply = tree.nodes.new("ShaderNodeMath")
            multiply.operation = "MULTIPLY"
            multiply.inputs[1].default_value = 2 * depth
            tree.links.new(xyz.outputs["Generated"], pattern.inputs["Vector"])
            tree.links.new(pattern.outputs["Fac"], multiply.inputs[0])
            tree.links.new(multiply.outputs[0], v.inputs["Density"])
        block(pos, dim, m, 0.0)

    if state != "clear":
        fog((0, 0, 3.61), (12.8, 12.0, 7.5), density, state == "noise", (0.74, 0.83, 1.0))
        if state == "nested":
            fog((0, 0.85, 2.89), (5.3, 4.57, 4.61), 1.35 * density, False, (1.0, 0.52, 0.18))
    print(
        "OBSERVATORY",
        state,
        vista,
        r.resolution_x,
        r.resolution_y,
        c.samples,
        c.tile_size,
        flush=True,
    )
