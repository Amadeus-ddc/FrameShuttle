# SPDX-License-Identifier: GPL-3.0-or-later
"""Batch runner. Factory runtime lives for one explicit list, then exits.
Every item is freshly loaded and owns an independent working directory.
"""

from __future__ import annotations
import sys
import os
import time
import json
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import processor_log
from features import atomic


def need(cond, why):
    if not cond:
        raise ValueError(why)


def read(p):
    return json.loads(p.read_text("utf8"))


def signature(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def launch(job, cmd, stage, meta, folder, files, precompiled):
    import host
    import assets

    need(
        files
        and job["backend"] in ("auto", "inspect", "source", "optix")
        and job["memory"] != "split"
        and job["quality"] in ("source", "auto", "balanced", "fine", "final")
        and "builder" not in job,
        "批量入口只接受 .blend 文件，支持常规后端、标准或紧凑内存与常规采样档。",
    )
    root = folder / "output"
    plans = []
    for i, f in enumerate(files, 1):
        host.paused()
        src = Path(f).expanduser().resolve(strict=True)
        need(src.is_file() and src.suffix.lower() == ".blend", "批量入口只接受 .blend 文件。")
        tag = str(i).zfill(4)
        location = root / tag
        location.mkdir()
        (location / "output").mkdir()
        need(location.resolve() == location, "重定向目录。")
        digest = job["sha256"] if i == 1 and src == Path(job["source"]) else host.digest(src)
        spec = dict(
            job,
            source=str(src),
            sha256=digest,
            directory=str(location),
            id=tag,
            wait_admission=False,
        )
        atomic(location / "job.json", spec)
        plans.append(spec)
    batch = dict(
        id=folder.name,
        items=[p["id"] for p in plans],
        wait_admission=job["wait_admission"],
        t0=job["t0"],
        pause=job["pause"],
    )
    atomic(folder / "job.json", batch)
    cmd[cmd.index(HERE / "inside.py")] = HERE / "series.py"
    meta.update(backend="set", requested=job["backend"], items=[], count=len(plans))
    error = None
    try:
        stage(cmd, "blender", job["backend"] != "inspect")
    except BaseException as exc:
        error = exc
    # Collect and recheck completed items even after a pause.
    for spec in plans:
        item = Path(spec["directory"])
        if not (item / "finished.json").is_file():
            break
        try:
            record = read(item / "finished.json")
            need(
                read(item / "job.json") == spec
                and item.resolve() == item
                and record["id"] == spec["id"],
                "子任务信息有变化。",
            )
            source = Path(spec["source"])
            info = read(item / "scene.json")
            worker = read(item / "worker.json")
            need(
                worker["id"] == spec["id"] and worker["backend"] == spec["backend"],
                "子任务后端不符。",
            )
            deps = read(item / "dependencies.json")
            need(assets.summary(deps) == info["dependencies"], "外部资源摘要不符。")
            assets.validate(deps)
            proof = host.proof(item, worker, info) if spec["backend"] != "inspect" else {}
            need(host.digest(source) == spec["sha256"], "渲染期间工程发生变化。")
            report = dict(
                **record,
                source=str(source),
                sha256=spec["sha256"],
                output="output/" + spec["id"] + "/output",
                backend=worker["backend"],
                processor=processor_log.decision(info, worker),
                dependencies=info["dependencies"],
                proof=proof,
                status="complete",
                open_s=info["open_s"],
                frames=worker["frames"],
                factory_bytecode=precompiled,
            )
            atomic(item / "result.json", report)
            meta["items"].append(report)
            if info["dependencies"]["missing"] or info["dependencies"]["unverified"]:
                print("请检查", item / "dependencies.json", flush=True)
        except BaseException as exc:
            if error is None:
                error = exc
            break
    meta["verified_count"] = len(meta["items"])
    if error:
        raise error
    need(len(plans) == len(meta["items"]), "批量输出不完整。")
    meta["first_item_s"] = meta["items"][0]["ready_s"]
    meta["status"] = "complete"
    return root


def child():
    sys.dont_write_bytecode = True
    import bpy
    import inside

    need(
        bpy.app.background and os.getenv("FIRSTRENDER_CHILD") == "ANYBLEND1",
        "只能由 RenderSet.py 启动。",
    )
    f = Path(sys.argv[sys.argv.index("--") + 1])
    base = Path.cwd().resolve()
    need(f == base / "job.json" and f.resolve() == f, "目录不符。")
    batch = read(f)
    need(batch["id"] == base.name, "清单编号不符。")
    begin = batch["t0"]
    stop = Path(batch["pause"])
    if batch["wait_admission"]:
        while not (base / "admitted").is_file():
            need(time.perf_counter() - begin < 30 and not stop.exists(), "未通过首项工作站检查。")
            time.sleep(0.005)
    for index, ident in enumerate(batch["items"], 1):
        need(str(index).zfill(4) == ident and not stop.exists(), "中断或输入序号无效。")
        location = base / "output" / ident
        request = location / "job.json"
        if batch.get("streaming"):
            # The parent hashes the next file in the background and atomically
            # publishes its job. It owns this child via a Windows Job object.
            while not request.is_file():
                need(not stop.exists(), "工作站暂停。")
                time.sleep(0.012)
        need(request.resolve() == request, "请求路径重定向。")
        one = read(request)
        need(
            one["id"] == ident
            and one["backend"] in ("auto", "inspect", "optix", "source")
            and "builder" not in one
            and Path(one["source"]).suffix.lower() == ".blend"
            and Path(one["directory"]) == location,
            "子请求不匹配。",
        )
        start = time.perf_counter()
        need(signature(Path(one["source"])) == one["sha256"], "工程在开始前已变化。")
        os.chdir(location)
        try:
            inside.main(request)
        finally:
            os.chdir(base)
        now = time.perf_counter()
        data = dict(id=ident, index=index, ready_s=now - begin, child_s=now - start)
        atomic(location / "finished.json", data)
        print("GENERAL item", ident, round(now - start, 4), flush=True)
    print("SET_READY", len(batch["items"]), flush=True)


if __name__ == "__main__":
    child()
