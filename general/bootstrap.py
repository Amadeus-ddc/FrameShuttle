# SPDX-License-Identifier: GPL-3.0-or-later
"""Recompile only trusted installed, static Blender scripts into a private local folder."""

import sys

sys.dont_write_bytecode = True
from pathlib import Path
import json
import hashlib
import py_compile
import importlib.util


def main():
    root = Path(sys.executable).resolve().parents[2]
    source, destination = map(lambda s: Path(s).resolve(), sys.argv[1:3])
    assert sys.flags.isolated and sys.flags.no_site
    if not destination.is_dir() or any(destination.iterdir()) or destination.is_relative_to(root):
        raise ValueError("cache directory must be new and private")
    sys.pycache_prefix = str(destination)
    trusted = [root / "scripts", root / "python"]
    info = json.loads(source.read_text("utf8"))
    if root.name != info["folder"]:
        raise RuntimeError("version mismatch")
    inputs = sorted({(root / f).resolve() for f in info["sources"]})
    paths = {}
    for p in inputs:
        if (
            not p.is_file()
            or p.suffix != ".py"
            or not any(p.is_relative_to(folder) for folder in trusted)
        ):
            continue
        out = Path(importlib.util.cache_from_source(str(p))).resolve()
        if not out.is_relative_to(destination):
            raise RuntimeError("cache escape")
        out.parent.mkdir(exist_ok=True, parents=True)
        py_compile.compile(
            str(p),
            cfile=str(out),
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
            optimize=0,
        )
        paths[str(out.relative_to(destination))] = [
            str(p),
            hashlib.sha256(out.read_bytes()).hexdigest(),
            p.stat().st_mtime_ns,
            p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest(),
        ]
    manifest = dict(
        python=sys.version,
        interpreter=str(sys.executable),
        cache_tag=sys.implementation.cache_tag,
        files=paths,
    )
    (destination / "installed.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), "utf8"
    )
    print(len(paths), sum(p.stat().st_size for p in destination.rglob("*.pyc")), flush=True)


if __name__ == "__main__":
    main()
