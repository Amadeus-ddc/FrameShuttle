# SPDX-License-Identifier: GPL-3.0-or-later
"""Vectorized modeling in Blender. Explicit API, no patches or application-wide hooks.

mesh() returns an editable mesh datablock and object() links it to a collection.
instances() represents many rigid copies as a Geometry Nodes point set.
linked() returns a collection of separately addressable objects sharing a mesh.
Coordinates are local xyz, rotations are XYZ Euler radians, scale is positive xyz.
"""

from __future__ import annotations
import numpy as np
import bpy

_LIMIT = (1 << 31) - 1


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _floats(a, shape, label):
    ar = np.ascontiguousarray(a, dtype=np.float32)
    _require(ar.shape == shape and np.isfinite(ar).all(), label + " shape or value")
    return ar


def _points(xyz):
    a = np.ascontiguousarray(xyz, dtype=np.float32)
    _require(
        a.ndim == 2 and a.shape[1] == 3 and 0 < len(a) <= _LIMIT and np.isfinite(a).all(),
        "vertices must be finite N x 3",
    )
    return a


def _indices(x, n, name):
    a = np.asarray(x)
    _require(
        a.dtype.kind in "iu" and 0 < a.size <= _LIMIT and a.min() >= 0 and a.max() < n,
        name + " must be in bounds",
    )
    return np.ascontiguousarray(a, dtype=np.int32)


def _face_data(faces, offsets, n):
    raw = _indices(faces, n, "corner vertex indices")
    if offsets is None:
        _require(
            raw.ndim == 2 and raw.shape[1] >= 3,
            "provide triangles, quads or a corner array with offsets",
        )
        start = np.arange(0, raw.size, raw.shape[1], dtype=np.int32)
    else:
        v = _indices(offsets, raw.size + 1, "face offsets")
        _require(
            raw.ndim == 1
            and v.ndim == 1
            and len(v) >= 2
            and v[0] == 0
            and v[-1] == raw.size
            and np.all(np.diff(v) >= 3),
            "offsets must include 0 and the final corner count, with >=3 corners per face",
        )
        start = v[:-1]
    return raw.ravel(), start


def _buffer(indices):
    # RNA expects the Python buffer format 'i'. On Windows NumPy may identify
    # the very same signed 32 bits as 'l', which forces scalar conversion.
    if indices.dtype == np.dtype(np.int32) and np.dtype("i").itemsize == 4:
        return indices.view("i")
    return indices


def _attribute(data, name, kind, domain, values, *, create=False, field="value"):
    # Work on a newly-created data block only, with an exact RNA schema match.
    attrs = getattr(data, "attributes", None)
    if attrs is None:
        return False
    layer = attrs.get(name)
    if layer is None and create:
        layer = attrs.new(name, kind, domain)
        if layer.name != name:
            attrs.remove(layer)
            return False
    if layer is None or layer.data_type != kind or layer.domain != domain:
        return False
    if len(layer.data) != len(values):
        return False
    layer.data.foreach_set(field, values.ravel())
    return True


def _vertices(data, xyz):
    data.vertices.add(len(xyz))
    if not _attribute(data, "position", "FLOAT_VECTOR", "POINT", xyz, field="vector"):
        data.vertices.foreach_set("co", xyz.ravel())


def mesh(
    name, vertices, faces, *, offsets=None, uv=None, smooth=False, materials=(), material_ids=None
):
    """Build a mesh. Optional UVs are per corner, in the same order as faces.
    For mixed polygons use a flat corner buffer and F+1 offsets.
    """
    return _mesh(
        name,
        vertices,
        faces,
        offsets=offsets,
        uv=uv,
        smooth=smooth,
        materials=materials,
        material_ids=material_ids,
    )


def _mesh(
    name,
    vertices,
    faces,
    *,
    offsets=None,
    uv=None,
    smooth=False,
    materials=(),
    material_ids=None,
    _adjacency=None,
):
    # _adjacency is only supplied by an internal generator that owns the fresh topology.
    xyz = _points(vertices)
    corners, starts = _face_data(faces, offsets, len(xyz))
    if _adjacency is not None:
        edges, uses = _adjacency
        _require(
            edges.ndim == 2 and edges.shape[1] == 2 and uses.shape == corners.shape,
            "edge dimensions",
        )
        edges = _indices(edges, len(xyz), "edge vertex indices")
        uses = _indices(uses, len(edges), "corner edge indices")
    materials = tuple(materials)
    _require(all(isinstance(mat, bpy.types.Material) for mat in materials), "invalid material")
    if material_ids is not None:
        slots = _indices(material_ids, len(materials), "material indices")
        _require(slots.shape == (len(starts),), "one material index per face")
    if uv is not None:
        coords = _floats(uv, (len(corners), 2), "corner UVs")
    if np.isscalar(smooth):
        flags = np.full(len(starts), bool(smooth), dtype=np.bool_)
    else:
        flags = np.ascontiguousarray(smooth, dtype=np.bool_)
        _require(flags.shape == (len(starts),), "one smooth flag per face")
    data = bpy.data.meshes.new(name)
    try:
        _vertices(data, xyz)
        if _adjacency is not None:
            data.edges.add(len(edges))
        data.loops.add(len(corners))
        data.polygons.add(len(starts))
        data.polygons.foreach_set("loop_start", _buffer(starts))
        corners = _buffer(corners)
        if not _attribute(data, ".corner_vert", "INT", "CORNER", corners):
            data.loops.foreach_set("vertex_index", corners)
        if _adjacency is not None:
            edges = _buffer(edges)
            uses = _buffer(uses)
            if not _attribute(data, ".edge_verts", "INT32_2D", "EDGE", edges):
                data.edges.foreach_set("vertices", edges.ravel())
            if not _attribute(data, ".corner_edge", "INT", "CORNER", uses):
                data.loops.foreach_set("edge_index", uses)
        if not _attribute(
            data, "sharp_face", "BOOLEAN", "FACE", np.logical_not(flags), create=True
        ):
            data.polygons.foreach_set("use_smooth", flags)
        for mat in materials:
            data.materials.append(mat)
        if material_ids is not None:
            slots = _buffer(slots)
            if not _attribute(data, "material_index", "INT", "FACE", slots, create=True):
                data.polygons.foreach_set("material_index", slots)
        if uv is not None:
            layer = data.uv_layers.new(name="UVMap", do_init=False)
            layer.uv.foreach_set("vector", coords.ravel())
        data.update(calc_edges=_adjacency is None, calc_edges_loose=False)
        if data.validate(verbose=False, clean_customdata=False):
            raise ValueError("invalid mesh topology")
        return data
    except BaseException:
        bpy.data.meshes.remove(data)
        raise


def grid(name, xyz, *, uv=True, smooth=True, materials=(), material_ids=None):
    """Create a quad grid. Consecutive columns define local U, rows define V."""
    p = np.asarray(xyz, dtype=np.float32)
    _require(
        p.ndim == 3 and p.shape[2] == 3 and min(p.shape[:2]) >= 2, "grid shape must be H x W x 3"
    )
    h, w = p.shape[:2]
    _require(4 * (w - 1) * (h - 1) <= _LIMIT, "grid too large")
    top = np.arange(w * h, dtype=np.int32).reshape(h, w)[:-1, :-1]
    faces = (top[..., None] + np.array((0, 1, w + 1, w), np.int32)).reshape(-1, 4)
    tex = None
    if uv is not False and uv is not None:
        if uv is True:
            coords = np.empty((h, w, 2), "f")
            coords[..., 0] = np.linspace(0.0, 1.0, w, dtype="f")
            coords[..., 1] = np.linspace(0.0, 1.0, h, dtype="f")[:, None]
        else:
            coords = _floats(uv, (h, w, 2), "grid UVs")
        tex = coords.reshape(-1, 2)[faces.ravel()]
    return mesh(
        name,
        p.reshape(-1, 3),
        faces,
        uv=tex,
        smooth=smooth,
        materials=materials,
        material_ids=material_ids,
    )


def object(name, data, collection=None):
    """Link one newly created object, leaving selection and active object unchanged."""
    item = bpy.data.objects.new(name, data)
    try:
        (collection if collection is not None else bpy.context.collection).objects.link(item)
    except BaseException:
        bpy.data.objects.remove(item)
        raise
    return item


def _arrays(mesh, positions, rotation, scale):
    _require(isinstance(mesh, bpy.types.Mesh), "provide the source mesh, in its local coordinates")
    pos = _points(positions)
    rot = None if rotation is None else _floats(rotation, pos.shape, "rotation")
    size = None if scale is None else _floats(scale, pos.shape, "scale")
    if size is not None:
        _require(np.all(size > 0), "scale must be positive")
    return pos, rot, size


def linked(name, data, positions, *, rotation=None, scale=None, collection=None):
    """Create separate objects in an unlinked collection, then publish it once."""
    pos, rot, size = _arrays(data, positions, rotation, scale)
    parent = collection if collection is not None else bpy.context.collection
    group = bpy.data.collections.new(name)
    items = []
    try:
        for i, location in enumerate(pos):
            x = bpy.data.objects.new(name, data)
            items.append(x)
            x.location = location
            if rot is not None:
                x.rotation_euler = rot[i]
            if size is not None:
                x.scale = size[i]
            group.objects.link(x)
        parent.children.link(group)
        return group
    except BaseException:
        for x in items:
            bpy.data.objects.remove(x, do_unlink=True)
        bpy.data.collections.remove(group)
        raise


def transforms(positions, rotation=None, scale=None):
    """Produce Blender-style affine 4x4 matrices, in Python's row-major convention."""
    p = _points(positions)
    ar = np.zeros((len(p), 4, 4), dtype=np.float32)
    ar[:, 3, 3] = 1.0
    ar[:, :3, 3] = p
    if rotation is None:
        ar[:, 0, 0] = ar[:, 1, 1] = ar[:, 2, 2] = 1.0
    else:
        r = _floats(rotation, p.shape, "rotation").astype(np.float64)
        ci, cj, ch = np.cos(r).T
        si, sj, sh = np.sin(r).T
        cc = ci * ch
        cs = ci * sh
        sc = si * ch
        ss = si * sh
        ar[:, 0, 0] = cj * ch
        ar[:, 0, 1] = sj * sc - cs
        ar[:, 0, 2] = sj * cc + ss
        ar[:, 1, 0] = cj * sh
        ar[:, 1, 1] = sj * ss + cc
        ar[:, 1, 2] = sj * cs - sc
        ar[:, 2, 0] = -sj
        ar[:, 2, 1] = cj * si
        ar[:, 2, 2] = cj * ci
    if scale is not None:
        size = _floats(scale, p.shape, "scale")
        _require(np.all(size > 0), "scale must be positive")
        ar[:, :3, :3] *= size[:, None, :]
    _require(np.isfinite(ar).all(), "non-finite transform")
    return ar


def instances(name, data, positions, *, rotation=None, scale=None, collection=None, exact=True):
    """One editable host mesh, one prototype, one GN modifier. No hidden duplicates.
    Use linked() if object identity, per-copy drivers, physics or animation matter.
    """
    pos, rot, size = _arrays(data, positions, rotation, scale)
    matrices = (
        transforms(pos, rot, size) if exact and (rot is not None or size is not None) else None
    )
    return _assemble(
        name, data, pos, None if exact else rot, None if exact else size, collection, matrices
    )


def instances_matrix(name, data, matrices, *, collection=None):
    """Use complete positive-determinant affine matrices directly, without Euler conversion."""
    _require(isinstance(data, bpy.types.Mesh), "a prototype mesh is required")
    a = np.ascontiguousarray(matrices, dtype=np.float32)
    _require(
        a.ndim == 3 and a.shape[1:] == (4, 4) and len(a) > 0 and np.isfinite(a).all(),
        "expected N x 4 x 4",
    )
    _require(
        np.all(a[:, 3, :] == [0, 0, 0, 1]) and np.all(np.linalg.det(a[:, :3, :3].astype("f8")) > 0),
        "affine, positive determinant required",
    )
    return _assemble(name, data, _points(a[:, :3, 3]), None, None, collection, a)


def _assemble(name, data, pos, rot, size, collection, matrices):
    points = bpy.data.meshes.new(name + " points")
    host = proto = tree = None
    try:
        _vertices(points, pos)
        for label, values in [("fr_rotation", rot), ("fr_scale", size)]:
            if values is not None:
                attr = points.attributes.new(label, "FLOAT_VECTOR", "POINT")
                attr.data.foreach_set("vector", values.ravel())
        if matrices is not None:
            attr = points.attributes.new("fr_transform", "FLOAT4X4", "POINT")
            attr.data.foreach_set(
                "value", np.ascontiguousarray(matrices.transpose(0, 2, 1)).ravel()
            )
        points.update()
        host = bpy.data.objects.new(name, points)
        proto = bpy.data.objects.new(name + " source", data)
        tree = bpy.data.node_groups.new(name + " instances", "GeometryNodeTree")
        tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket(
            name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
        )

        def node(key, x, y):
            n = tree.nodes.new(key)
            n.location = (x, y)
            return n

        wire = tree.links.new
        src = node("NodeGroupInput", -650, 240)
        dst = node("NodeGroupOutput", 300, 200)
        template = node("GeometryNodeObjectInfo", -650, 50)
        template.transform_space = "ORIGINAL"
        template.inputs["Object"].default_value = proto
        template.inputs["As Instance"].default_value = False
        scatter = node("GeometryNodeInstanceOnPoints", 0, 180)
        wire(src.outputs[0], scatter.inputs["Points"])
        wire(template.outputs["Geometry"], scatter.inputs["Instance"])
        result = scatter.outputs["Instances"]
        if matrices is not None:
            dst.location.x = 640
            pose = node("GeometryNodeSetInstanceTransform", 320, 180)
            named = node("GeometryNodeInputNamedAttribute", 0, -180)
            named.data_type = "FLOAT4X4"
            named.inputs["Name"].default_value = "fr_transform"
            wire(named.outputs["Attribute"], pose.inputs["Transform"])
            wire(result, pose.inputs["Instances"])
            result = pose.outputs["Instances"]
        wire(result, dst.inputs[0])
        for label, values, socket, y in [
            ("fr_rotation", rot, "Rotation", -230),
            ("fr_scale", size, "Scale", -460),
        ]:
            if values is None:
                continue
            attr = node("GeometryNodeInputNamedAttribute", -650, y)
            attr.data_type = "FLOAT_VECTOR"
            attr.inputs["Name"].default_value = label
            socket_in = attr.outputs["Attribute"]
            if socket == "Rotation":
                converter = node("FunctionNodeEulerToRotation", -320, y)
                wire(socket_in, converter.inputs[0])
                socket_in = converter.outputs[0]
            wire(socket_in, scatter.inputs[socket])
        mod = host.modifiers.new("Instances", "NODES")
        mod.node_group = tree
        (collection if collection is not None else bpy.context.collection).objects.link(host)
        return host
    except BaseException:
        if host is not None:
            bpy.data.objects.remove(host, do_unlink=True)
        if tree is not None:
            bpy.data.node_groups.remove(tree)
        if proto is not None:
            bpy.data.objects.remove(proto, do_unlink=True)
        bpy.data.meshes.remove(points)
        raise
