# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only inventory of resolved static dependencies. It never scans unrelated folders."""

from pathlib import Path
import os
import hashlib
import json


def unchanged(item):
    try:
        p = Path(item["file"])
        stat = p.stat()
        return (
            stat.st_size == item["bytes"] and stat.st_mtime_ns == item["mtime_ns"] and p.is_file()
        )
    except (OSError, ValueError):
        return False


def inspect(bpy):
    files = {}
    missing = []
    unverified = []
    packed = 0
    for data in ("libraries", "images", "movieclips", "fonts", "volumes", "cache_files", "sounds"):
        for obj in getattr(bpy.data, data, ()):
            if data != "libraries" and not getattr(obj, "users", 1):
                continue
            raw = getattr(obj, "filepath", "")
            if not raw or raw == "<builtin>":
                continue
            if getattr(obj, "packed_file", None) or len(getattr(obj, "packed_files", ())):
                packed += 1
                continue
            source = getattr(obj, "source", "")
            if source in ("GENERATED", "VIEWER"):
                continue
            tag = {"kind": data, "name": obj.name}
            if (
                source in ("TILED", "SEQUENCE")
                or getattr(obj, "is_sequence", False)
                or "<UDIM>" in raw
                or "<UVTILE>" in raw
            ):
                unverified.append(dict(tag, reason="sequence or tiles"))
                continue
            try:
                ref = (
                    getattr(obj, "parent", None)
                    if data == "libraries"
                    else getattr(obj, "library", None)
                )
                resolved = bpy.path.abspath(raw, library=ref)
                p = Path(os.path.normpath(resolved))
                if not p.is_absolute() or str(p).startswith("\\\\"):
                    unverified.append(dict(tag, reason="relative or network path"))
                    continue
                if p in files:
                    continue
                if not p.is_file():
                    missing.append(dict(tag, file=str(p)))
                    continue
                st = p.stat()
                files[p] = dict(tag, file=str(p), mtime_ns=st.st_mtime_ns, bytes=st.st_size)
            except (OSError, ValueError, TypeError, RuntimeError):
                unverified.append(dict(tag, reason="unresolved"))
    records = sorted(files.values(), key=lambda r: r["file"].casefold())
    key = json.dumps(
        [(f["file"], f["bytes"], f["mtime_ns"]) for f in records], ensure_ascii=True
    ).encode("ascii")
    return dict(
        metadata_sha256=hashlib.sha256(key).hexdigest(),
        static=len(records),
        packed=packed,
        missing=missing,
        unverified=unverified,
        items=records,
    )


def summary(data):
    return dict(
        static=data["static"],
        packed=data["packed"],
        missing=len(data["missing"]),
        unverified=len(data["unverified"]),
        metadata_sha256=data["metadata_sha256"],
    )


def validate(data):
    if any(not unchanged(entry) for entry in data["items"]):
        raise ValueError("渲染期间外部文件发生变化。请检查 dependencies.json 并重新渲染。")
