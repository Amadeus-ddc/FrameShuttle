# SPDX-License-Identifier: GPL-3.0-or-later
"""Overlap input hashing and current-item verification in one finite RenderSet session.
No listener or long-lived worker. Do not share Blender objects between threads.
"""

from __future__ import annotations
import processor_log
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import hashlib
import time
import host
import assets
from features import atomic
from series import read, need

HERE = Path(__file__).resolve().parent


def identity(p):
    s = p.stat()
    need(
        p.resolve() == p and p.is_file() and p.suffix.lower() == ".blend",
        "工程路径无效或发生变化。",
    )
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def scan(path, stopped):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1048576):
            if stopped.is_set():
                return None
            h.update(data)
    return h.hexdigest()


def verify_one(spec, precompiled, start):
    item = Path(spec["directory"])
    record = read(item / "finished.json")
    need(
        read(item / "job.json") == spec and item.resolve() == item and record["id"] == spec["id"],
        "子任务信息有变化。",
    )
    source = Path(spec["source"])
    info = read(item / "scene.json")
    worker = read(item / "worker.json")
    need(worker["id"] == spec["id"] and worker["backend"] == spec["backend"], "子任务后端不符。")
    deps = read(item / "dependencies.json")
    need(assets.summary(deps) == info["dependencies"], "外部资源摘要不符。")
    assets.validate(deps)
    proof = host.proof(item, worker, info) if spec["backend"] != "inspect" else {}
    need(host.digest(source) == spec["sha256"], "渲染期间工程发生变化。")
    result = dict(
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
    result["verified_s"] = time.perf_counter() - start
    atomic(item / "result.json", result)
    if info["dependencies"]["missing"] or info["dependencies"]["unverified"]:
        print("请检查", item / "dependencies.json", flush=True)
    print(
        "ITEM_VERIFIED",
        spec["id"],
        item / "output",
        round(result["verified_s"], 4),
        "s",
        flush=True,
    )
    return result


def launch(job, cmd, stage, meta, folder, files, precompiled):
    need(
        files
        and job["backend"] in ("auto", "inspect", "source", "optix")
        and job["memory"] != "split"
        and job["quality"] in ("source", "auto", "balanced", "fine", "final")
        and "builder" not in job,
        "批量入口需要可信的 .blend 清单和常规单进程设置。",
    )
    root = folder / "output"
    plans = []
    stats = []
    for index, f in enumerate(files, 1):
        host.paused()
        src = Path(f).expanduser().resolve(strict=True)
        stats.append(identity(src))
        tag = str(index).zfill(4)
        location = root / tag
        plans.append(
            dict(
                job,
                source=str(src),
                sha256=None,
                directory=str(location),
                id=tag,
                wait_admission=False,
            )
        )
    need(plans[0]["source"] == job["source"], "首份工程不符。")
    stop = Event()
    done = Event()

    def prepare(i):
        if stop.is_set():
            return
        host.paused()
        spec = plans[i]
        location = Path(spec["directory"])
        src = Path(spec["source"])
        need(identity(src) == stats[i], "等待期间工程发生变化。")
        value = job["sha256"] if i == 0 else scan(src, stop)
        if stop.is_set():
            return
        need(value and identity(src) == stats[i], "计算散列期间工程发生变化。")
        spec["sha256"] = value
        location.mkdir()
        (location / "output").mkdir()
        need(
            location.resolve() == location
            and (location / "output").resolve() == location / "output",
            "子任务目录重定向。",
        )
        atomic(location / "job.json", spec)

    prepare(0)
    batch = dict(
        id=folder.name,
        items=[p["id"] for p in plans],
        wait_admission=job["wait_admission"],
        t0=job["t0"],
        pause=job["pause"],
        streaming=True,
    )
    atomic(folder / "job.json", batch)
    cmd[cmd.index(HERE / "inside.py")] = HERE / "series.py"
    meta.update(backend="set", requested=job["backend"], streaming=True, items=[], count=len(plans))

    def produce():
        for i in range(1, len(plans)):
            if stop.is_set():
                return
            prepare(i)

    def verify():
        for spec in plans:
            signal = Path(spec["directory"]) / "finished.json"
            while not signal.is_file():
                if done.wait(0.016):
                    if not signal.is_file():
                        return
            record = verify_one(spec, precompiled, job["t0"])
            meta["items"].append(record)
            if len(meta["items"]) == 1:
                meta["first_item_s"] = record["ready_s"]
                meta["first_verified_s"] = record["verified_s"]
            meta["verified_count"] = len(meta["items"])

    with ThreadPoolExecutor(2, thread_name_prefix="FrameShuttle") as pool:
        verifying = pool.submit(verify)
        producing = pool.submit(produce)

        def observe():
            for future in (producing, verifying):
                if future.done():
                    future.result()

        normal = False
        try:
            stage(cmd, "blender", job["backend"] != "inspect", observe=observe)
            normal = True
        finally:
            stop.set()
            done.set()
            # Reap verification of items which finished just before an interruption.
            try:
                if normal:
                    producing.result()
                    verifying.result()
                else:
                    for future in (producing, verifying):
                        if future.exception() is not None:
                            meta.setdefault("set_errors", []).append(str(future.exception()))
            finally:
                meta["verified_count"] = len(meta["items"])
    need(len(meta["items"]) == len(plans), "批量输出不完整。")
    # An early receipt concerns that instant only. Revalidate at close, as in
    # the sequential runner, so later modifications cannot silently pass.
    for i, (spec, report) in enumerate(zip(plans, meta["items"])):
        host.paused()
        src = Path(spec["source"])
        item = Path(spec["directory"])
        need(
            identity(src) == stats[i] and host.digest(src) == spec["sha256"],
            "核对期间工程发生变化。",
        )
        need(
            item.resolve() == item
            and read(item / "result.json") == report
            and read(item / "job.json") == spec,
            "核对期间子任务已改变。",
        )
        dep = read(item / "dependencies.json")
        need(assets.summary(dep) == report["dependencies"], "核对期间静态资源清单发生变化。")
        assets.validate(dep)
        if spec["backend"] != "inspect":
            worker = read(item / "worker.json")
            need(
                worker["id"] == spec["id"]
                and worker["backend"] == spec["backend"]
                and worker["frames"] == report["frames"],
                "核对期间记录发生变化。",
            )
            current = host.proof(item, worker, read(item / "scene.json"))
            need(current == report["proof"], "核对期间图像发生变化。")
    meta["status"] = "complete"
    return root
