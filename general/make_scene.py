# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a builder explicitly chosen via BuildRender.py in this disposable process.
A builder has ordinary Python permissions. Only the separate trusted builder CLI enables it.
"""

from pathlib import Path
import hashlib
import os
import sys
import types
import time


def execute(bpy, job, report):
    path = Path(job["source"])
    src = path.read_bytes()
    signature = os.environ.pop("FIRSTRENDER_BUILDER", "")
    if not (
        path.suffix.lower() == ".py"
        and signature == job["sha256"] == hashlib.sha256(src).hexdigest()
    ):
        raise ValueError("构建器内容或启动方式不匹配。")
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent))
    import ModelBatch
    from sampling import adjusted

    del adjusted
    home = Path(job["directory"])
    clock = time.perf_counter
    t = clock()
    status = bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in status or len(bpy.context.scene.objects):
        raise RuntimeError("无法创建空白场景。")
    key = "fr_builder_" + signature[:16]
    user = types.ModuleType(key)
    user.__file__ = str(path)
    user.__package__ = ""
    sys.modules[key] = user
    sys.path.insert(0, str(path.parent))
    spec = job["builder"]
    try:
        exec(compile(src, str(path), "exec"), user.__dict__)
        if not callable(getattr(user, "build", None)):
            raise ValueError("构建器需要定义 build(bpy, batch, options)。")
        user.build(bpy, ModelBatch, spec["options"])
    finally:
        if str(path.parent) in sys.path:
            sys.path.remove(str(path.parent))
    if Path.cwd().resolve() != home:
        raise RuntimeError("构建器改变了进程的工作目录。")
    bpy.context.view_layer.update()
    elapsed = clock() - t
    report("build", seconds=elapsed, objects=len(bpy.context.scene.objects))
    if spec["save"]:
        start = clock()
        partial = home / "building.blend"
        final = home / "model.blend"
        if partial.exists() or final.exists():
            raise RuntimeError("建模文件已存在。")
        status = bpy.ops.wm.save_as_mainfile(
            filepath=str(partial), copy=True, relative_remap=True, compress=True
        )
        if "FINISHED" not in status or partial.resolve() != partial or not partial.is_file():
            raise RuntimeError("无法生成模型文件。")
        partial.rename(final)
        report("save_model", seconds=clock() - start, bytes=final.stat().st_size)
    return bpy.context.scene, elapsed
