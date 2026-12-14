# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional, host-local Python bytecode for Blender's own factory modules only.
No project code or scene data enters this directory. Fall back on any mismatch.
"""

from __future__ import annotations
import os
import json
import time
import hashlib
import uuid
import subprocess as sp
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / "state"
FOLDER = STATE / "startup"
INDEX = STATE / "bytecode.json"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def env_clean(env):
    d = {k: v for k, v in env.items() if not k.upper().startswith(("PYTHON", "__PYVENV"))}
    return dict(
        d,
        PYTHONNOUSERSITE="1",
        PYTHONSAFEPATH="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )


def install(blender):
    from features import atomic

    folder = json.loads((HERE / "startup-sources.json").read_text("utf8"))["folder"]
    interp = blender.parent / folder / "python/bin/python.exe"
    if not interp.is_file():
        raise ValueError("找不到此版本随附的解释器。可以直接用原生启动。")
    STATE.mkdir(exist_ok=True, parents=True)
    FOLDER.mkdir(exist_ok=True, parents=True)
    if FOLDER.resolve() != FOLDER or interp.resolve() != interp:
        raise RuntimeError("启动模块路径有重定向。")
    dest = FOLDER / uuid.uuid4().hex
    dest.mkdir()
    t = time.perf_counter()
    task = sp.run(
        [
            str(interp),
            "-I",
            "-S",
            "-B",
            str(HERE / "bootstrap.py"),
            str(HERE / "startup-sources.json"),
            str(dest),
        ],
        cwd=dest,
        env=env_clean(os.environ),
        creationflags=sp.CREATE_NO_WINDOW,
        stdout=sp.PIPE,
        stderr=sp.STDOUT,
    )
    if task.returncode:
        raise RuntimeError(task.stdout.decode("utf8", "replace")[-1200:])
    data = (dest / "installed.json").read_bytes()
    info = json.loads(data)
    if not info["files"]:
        raise RuntimeError("没有可用的启动脚本。")
    record = dict(
        key=dest.name,
        manifest=sha(data),
        application=str(blender),
        stamp=blender.stat().st_mtime_ns,
        count=len(info["files"]),
        elapsed_s=time.perf_counter() - t,
    )
    if not valid(blender, record):
        raise RuntimeError("预编译结果不完整。")
    atomic(INDEX, record)
    return record


def valid(blender, record):
    blender = Path(blender)
    if str(blender) != record["application"] or blender.stat().st_mtime_ns != record["stamp"]:
        return None
    key = record["key"]
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        return None
    prefix = FOLDER / key
    if prefix.resolve() != prefix:
        return None
    manifest = prefix / "installed.json"
    if manifest.resolve() != manifest or manifest.stat().st_size > 16 * 1024**2:
        return None
    payload = manifest.read_bytes()
    if sha(payload) != record["manifest"]:
        return None
    expected = json.loads(payload)["files"]
    from boot_verification import verify

    return prefix if verify(prefix, expected) else None


def select(blender):
    try:
        return valid(blender, json.loads(INDEX.read_text("utf8")))
    except (ValueError, KeyError, OSError, TypeError, AttributeError, RuntimeError, OverflowError):
        return None


def configure(prefix, env, cmd):
    if not prefix:
        return False
    opts = env_clean(env)
    opts["PYTHONPYCACHEPREFIX"] = str(prefix)
    env.clear()
    env.update(opts)
    cmd.insert(cmd.index("--disable-autoexec") + 1, "--python-use-system-env")
    return True
