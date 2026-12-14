# SPDX-License-Identifier: GPL-3.0-or-later
"""General isolated renderer. Inputs are ordinary .blend files, no project files required."""

from __future__ import annotations
import os
import sys
import time
import shutil
import datetime as dt
import hashlib
import json
import uuid
import subprocess as sp
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "core"))
import guard
import ownership
from features import atomic

G = 1024**3
PAUSE = ROOT / "PAUSE"


def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as fp:
        while b := fp.read(1048576):
            h.update(b)
    return h.hexdigest()


def read(p):
    return json.loads(p.read_text("utf8"))


def check(ok, why):
    if not ok:
        raise ValueError(why)


def paused():
    if PAUSE.exists():
        raise guard.Pause("FrameShuttle 已暂停。")


def new_folder(base):
    dst = Path(base).expanduser().absolute()
    dst.mkdir(parents=True, exist_ok=True)
    check(dst.resolve() == dst, "拒绝重定向的输出目录")
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:10]
    folder = dst / stamp
    folder.mkdir(exist_ok=False)
    for name in ("output", "temp", "config", "data"):
        (folder / name).mkdir()
    return folder


def exe():
    default = (
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation/blender.exe"
    )
    candidate = os.environ.get("BLENDER_EXE") or str(
        default if default.is_file() else (shutil.which("blender.exe") or default)
    )
    x = Path(candidate).resolve(strict=True)
    check(x.name.lower() == "blender.exe", "BLENDER_EXE 应指向 blender.exe")
    return x


def settings(folder):
    cfg = dict(os.environ)
    for key in (
        "BLENDER_USER_RESOURCES",
        "BLENDER_USER_SCRIPTS",
        "BLENDER_SYSTEM_SCRIPTS",
        "BLENDER_SYSTEM_EXTENSIONS",
        "CYCLES_KERNEL_PATH",
        "CYCLES_CUDA_EXTRA_CFLAGS",
        "CUDA_VISIBLE_DEVICES",
        "PYTHONPATH",
        "PYTHONHOME",
    ):
        # Keep user GPU restrictions. Refuse multi-device remapping instead of overriding it.
        if key == "CUDA_VISIBLE_DEVICES":
            if cfg.get(key, "0") != "0":
                raise RuntimeError("需在首张可见显卡上运行")
        else:
            cfg.pop(key, None)
    return dict(
        cfg,
        FIRSTRENDER_CHILD="ANYBLEND1",
        BLENDER_USER_CONFIG=str(folder / "config"),
        BLENDER_USER_DATAFILES=str(folder / "data"),
        BLENDER_USER_EXTENSIONS=str(folder / "data"),
        TEMP=str(folder / "temp"),
        TMP=str(folder / "temp"),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONDONTWRITEBYTECODE="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )


def stats(file, seconds):
    rows = []
    if file.exists():
        for line in file.read_text("ascii", "replace").splitlines():
            try:
                t, m, u, c, w, h = line.split(",")
                rows.append(
                    (
                        dt.datetime.strptime(t, "%Y/%m/%d %H:%M:%S.%f").timestamp(),
                        int(m),
                        int(c),
                        float(w),
                        int(u),
                    )
                )
            except (IndexError, ValueError):
                pass
    if len(rows) < 2:
        return dict(samples=len(rows))
    gaps = [
        (b[0] - a[0], (a[3] + b[3]) * 0.5)
        for a, b in zip(rows, rows[1:])
        if 0 < b[0] - a[0] < 1.5 and 0 < a[3] < 400 and 0 < b[3] < 400
    ]
    return dict(
        samples=len(rows),
        peak_MiB=max(r[1] for r in rows),
        peak_utilization=max(r[4] for r in rows),
        peak_C=max(r[2] for r in rows),
        sampled_s=sum(a for a, b in gaps),
        process_s=seconds,
        gpu_Wh=sum(a * b / 3600 for a, b in gaps) if gaps else None,
    )


def gpu_idle(info):
    if (
        info.get("free", info["total"] - info["used"]) < 4350
        or info["util"] > 25
        or info["temp"] > 83
    ):
        raise guard.Busy("显卡正在使用或可用显存不足。")


def invoke(watch, folder, cmd, label, env, monitor=True, gate=None, observe=None):
    paused()
    watch.detect()
    gpu = folder / (label + "-gpu.csv")
    flags = sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS
    log = folder / (label + ".log")
    with ownership.tree() as start, log.open("xb") as out, gpu.open("xb") as meter:
        sampler = None
        if monitor:
            sampler = start(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"),
                    "-i",
                    "0",
                    "--query-gpu=timestamp,memory.used,utilization.gpu,temperature.gpu,power.draw,clocks.current.sm",
                    "--format=csv,nounits",
                    "-lms",
                    "150",
                ],
                stdout=meter,
                stderr=sp.STDOUT,
                creationflags=sp.CREATE_NO_WINDOW,
            )
        try:
            t = time.perf_counter()
            handle = start(
                list(map(str, cmd)),
                cwd=folder,
                env=env,
                stdout=out,
                stderr=sp.STDOUT,
                creationflags=flags,
            )
            try:
                # A blank background Blender can load factory modules while the
                # idle interval elapses. Never admit the project before this gate.
                pending = gate is not None
                while True:
                    delay = 0.3
                    if pending:
                        left = gate - time.monotonic()
                        if left <= 0:
                            paused()
                            watch.detect(handle.pid)
                            gpu_idle(guard.device())
                            (folder / "admitted").touch(exist_ok=False)
                            pending = False
                        else:
                            delay = min(delay, left)
                    try:
                        handle.wait(delay)
                        break
                    except sp.TimeoutExpired:
                        paused()
                        watch.detect(handle.pid)
                        if observe:
                            observe()
                        if shutil.disk_usage(folder).free < 2 * G:
                            raise guard.Busy("作业输出盘剩余空间不足。")
            finally:
                if handle.poll() is None:
                    handle.terminate()
                    handle.wait()
            elapsed = time.perf_counter() - t
        finally:
            if sampler:
                if sampler.poll() is None:
                    sampler.terminate()
                sampler.wait()
    text = log.read_text("utf8", "replace")
    for row in text.splitlines():
        if row.startswith(("GENERAL scene", "GENERAL done", "GENERAL fallback", "FRAME_READY")):
            print(row, flush=True)
    if handle.returncode:
        print(text[-1493:], file=sys.stderr, flush=True)
        raise RuntimeError("后台任务失败，详见 " + str(log))
    return dict(seconds=elapsed, **stats(gpu, elapsed))


def prime_readers():
    from PIL import Image

    Image.preinit()


def proof(folder, worker, info):
    result = {}
    out = folder / "output"
    check(out.resolve() == out, "输出路径被重定向")
    for task in worker["frames"]:
        name = task["file"]
        p = out / name
        check(
            name == p.name
            and p.is_file()
            and p.resolve() == p
            and p.stat().st_size == task["bytes"]
            and name not in result,
            "输出文件有误",
        )
        from PIL import Image

        record = {"bytes": task["bytes"], "sha256": digest(p)}
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".tga", ".webp"):
            with Image.open(p) as image:
                record["size"] = list(image.size)
                image.verify()
        result[name] = record
    check(set(result) == {p.name for p in out.iterdir()}, "输出目录存在额外内容")
    check([item["frame"] for item in worker["frames"]] == info["selected"], "帧清单不完整")
    return result


def launch(
    src,
    base,
    frames="current",
    backend="auto",
    strict=False,
    threads=0,
    precompiled=True,
    quality="source",
    seed=None,
    tiles="auto",
    no_persistent_data=False,
    *,
    builder=None,
    memory="normal",
    strict_assets=False,
    batch_files=None,
    stream=False,
    early=None,
):
    paused()
    check(0 <= threads <= 1024, "无效线程数")
    check(memory == "normal", "Unsupported memory policy")
    check(backend in ("auto", "source", "optix", "inspect"), "Unsupported backend")
    begin = time.perf_counter()
    path = Path(src).expanduser().resolve(strict=True)
    build_mode = builder is not None
    if early:
        check(
            not build_mode
            and batch_files is None
            and frames == "current"
            and path.suffix.lower() == ".blend"
            and backend in ("source", "optix")
            and memory == "normal"
            and strict_assets
            and seed is None
            and quality == "source"
            and tiles == "auto"
            and not no_persistent_data,
            "提前核对仅用于单个原采样工程。",
        )
    if build_mode:
        check(
            path.is_file() and path.suffix.lower() == ".py" and isinstance(builder, dict),
            "构建器必须是可信的 Python 源文件。",
        )
        check(
            isinstance(builder.get("options"), dict) and isinstance(builder.get("save"), bool),
            "构建参数无效。",
        )
    else:
        check(path.is_file() and path.suffix.lower() == ".blend", "请选择可信的本地 .blend 文件。")
    check(quality in ("auto", "source", "balanced", "fine", "final", "reference"), "未知画质选项。")
    check(tiles in ("auto", "source", "whole"), "未知分块选项")
    check(tiles == "auto" or (backend == "auto"), "自定义分块请使用 .blend 的 auto 后端。")
    blender = exe()
    import concurrent.futures
    import bootcache

    with guard.exclusive(), concurrent.futures.ThreadPoolExecutor(3) as startup:
        prepared = startup.submit(bootcache.select, blender) if precompiled else None
        source_digest = startup.submit(digest, path)
        watch = guard.Guard(blender, strict)
        ready_at = watch.history[0][0] + 0.48 if watch.idle and watch.history else 0
        gate = None
        source_sig = source_digest.result()
        if backend == "inspect":
            gpu = None
        else:
            if ready_at > time.monotonic():
                gate = ready_at
                gpu = guard.device()
                gpu_idle(gpu)
            else:
                gpu = watch.preflight()
            if guard.remaining() < 4.5 * G:
                raise guard.Busy("系统可用内存或提交额度不足。")
        folder = new_folder(base)
        print("GENERAL_JOB", folder, flush=True)
        env = settings(folder)
        job = dict(
            id=folder.name,
            source=str(path),
            sha256=source_sig,
            directory=str(folder),
            gpu=gpu,
            frames=frames,
            backend=backend,
            threads=threads,
            reserve=6 * G,
            pause=str(PAUSE),
            memory_gib=guard.remaining() / G,
            blender=str(blender),
            memory=memory,
            strict_assets=bool(strict_assets),
            wait_admission=gate is not None,
            requested=backend,
            t0=begin,
            quality=quality,
            seed=seed,
            tiles=tiles,
            no_persistent_data=no_persistent_data,
        )
        env.pop("FIRSTRENDER_BUILDER", None)
        if build_mode:
            job["builder"] = builder
            env["FIRSTRENDER_BUILDER"] = source_sig
        meta = dict(status="working", id=folder.name, stages={}, experimental_candidate=False)
        reader = None

        def stage(cmd, label, monitor=True, observe=None):
            nonlocal gate, reader
            if reader is None and backend not in ("inspect",):
                reader = startup.submit(prime_readers)
            meta.setdefault("before_child_s", time.perf_counter() - begin)
            trace = invoke(watch, folder, cmd, label, env, monitor, gate, observe)
            meta["stages"][label] = trace
            gate = None
            return trace

        try:
            for vol in set((folder.anchor, blender.anchor)):
                free = shutil.disk_usage(vol).free / G
                check(
                    free > 6,
                    f"{vol} 只剩 {free:.2f} GiB，Blender 安装盘和输出盘都需要超过 6 GiB 的可用空间。",
                )
            cmd = [
                blender,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "11",
                "-P",
                HERE / "inside.py",
                "--",
                folder / "job.json",
            ]
            if prepared:
                meta["factory_bytecode"] = bootcache.configure(prepared.result(), env, cmd)
            if threads:
                cmd[2:2] = ["-t", str(threads)]
                env["OIDN_NUM_THREADS"] = str(threads)
            if batch_files is not None:
                if stream:
                    import stream_set as worker_queue
                else:
                    import series as worker_queue
                worker_queue.launch(
                    job, cmd, stage, meta, folder, batch_files, meta.get("factory_bytecode", False)
                )
                return folder
            if early:
                job["first_view"] = True
            atomic(folder / "job.json", job)
            if early:
                import threading

                stop = threading.Event()
                ready = startup.submit(early[0], folder, job, stop)
                try:
                    stage(cmd, "blender")
                finally:
                    stop.set()
                interim = ready.result()
            else:
                stage(cmd, "blender", backend != "inspect")
            info = read(folder / "scene.json")
            worker = read(folder / "worker.json")
            check(worker["id"] == folder.name, "作业不匹配")
            if reader is not None:
                reader.result()
            import processor_log

            route = processor_log.decision(info, worker)
            board = processor_log.usage(meta["stages"])
            meta.update(
                processor=route,
                board_activity=board,
                board_comparable=processor_log.eligibility(route, board),
            )
            if route != "NO_RENDER":
                print("PROCESSOR", route, board["status"], flush=True)
            if backend not in ("inspect",):
                meta["proof"] = proof(folder, worker, info)
            if build_mode and builder["save"]:
                model = folder / "model.blend"
                check(
                    model.is_file() and model.resolve() == model and model.stat().st_size > 32,
                    "建模副本缺失。",
                )
                meta["model"] = dict(
                    file=model.name, bytes=model.stat().st_size, sha256=digest(model)
                )
                print("MODEL", model, flush=True)
            if info.get("dependencies"):
                import assets

                data = read(folder / "dependencies.json")
                check(assets.summary(data) == info["dependencies"], "依赖摘要不匹配。")
                assets.validate(data)
                meta["dependencies"] = info["dependencies"]
                if data["missing"] or data["unverified"]:
                    print(
                        "请检查外部依赖。缺失",
                        len(data["missing"]),
                        "未核实",
                        len(data["unverified"]),
                        folder / "dependencies.json",
                        flush=True,
                    )
            check(digest(path) == source_sig, "运行期间工程内容已更改")
            meta.update(
                status="complete",
                backend=worker["backend"],
                native_reasons=info["native_reasons"],
                quality=info.get("quality", "source"),
                samples=info["samples"],
                seed=info["seed"],
            )
            if early and not early[1](folder, meta, interim):
                meta["status"] = "review"
        except BaseException as exc:
            meta["status"] = (
                "interrupted" if isinstance(exc, (guard.Busy, KeyboardInterrupt)) else "failed"
            )
            meta["message"] = str(exc)
            raise
        finally:
            meta.update(
                elapsed_s=time.perf_counter() - begin,
                min_headroom=watch.lowest_memory,
                min_system_free=watch.lowest_disk,
            )
            atomic(folder / "result.json", meta)
        if not early:
            print(
                "GENERAL_READY",
                folder / "output",
                worker["backend"],
                round(meta["elapsed_s"], 4),
                "s",
                flush=True,
            )
        return folder
