# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate a fresh blank sibling, then admit one project and supervise it to exit."""

import os
import sys
import time
import threading
import shutil
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

sys.dont_write_bytecode = True
import FirstNative as first
from FirstNative import host
import assets
import processor_log
import psutil
import bootcache

root = Path(__file__).resolve().parent
guard, check = host.guard, host.check


class Watch(guard.Guard):
    """Exclude exactly one identified child of this launch. No attachment or process control."""

    def __init__(self, app, strict, pid):
        self.worker = pid
        super().__init__(app, strict)

    def detect(self, own=0, first=False):
        check(not own or own == self.worker, "Worker identity changed")
        return super().detect(self.worker, first)


def previous(watch, pid, start, used, front, stamp):
    if set(watch.idle) != ({pid} if pid else set()):
        raise guard.Busy("Blender 窗口发生变化。")
    if pid:
        if abs((start / 1e7 - 11644473600) - watch.idle[pid]) > 0.002:
            raise guard.Busy("Blender 进程已变更。")
        if watch.history[-1][1] - used / 1e7 > 0.45:
            raise guard.Busy("另一个 Blender 正在工作。")
        if front and watch.last is not None and watch.last != stamp:
            raise guard.Busy("检测到你正在操作 Blender。")


def is_venv_redirector(me, parent, python):
    """CPython on Windows can leave one verified venv redirector between launcher and supervisor."""
    if not parent or sys.prefix == sys.base_prefix:
        return False
    venv = Path(sys.prefix).resolve()
    forwarded = parent.cmdline()
    return bool(
        forwarded
        and (venv / "pyvenv.cfg").is_file()
        and python == venv / "Scripts/python.exe"
        and Path(parent.exe()).resolve() == python
        and Path(forwarded[0]).resolve() == python
        and forwarded[1:] == sys.orig_argv[1:]
        and Path(me.exe()).resolve() == Path(sys._base_executable).resolve()
    )


def launcher(me, expected_pid, python):
    check(
        expected_pid > 0 and python.is_absolute() and python == Path(sys.executable).resolve(),
        "Unexpected controller interpreter",
    )
    parent = me.parent()
    if parent and parent.pid != expected_pid:
        check(is_venv_redirector(me, parent, python), "Unexpected controller parent")
        parent = parent.parent()
    check(
        parent
        and parent.pid == expected_pid
        and Path(parent.exe()).resolve() == root / "ParallelFirst.exe",
        "请用 ParallelFirst.exe 启动。",
    )
    return parent


def identity(app, home, pid, token, prefix):
    parent = launcher(
        psutil.Process(),
        int(os.environ.pop("FRAMESHUTTLE_LAUNCH_PID", "0")),
        Path(os.environ.pop("FRAMESHUTTLE_PYTHON", "")),
    )
    child = psutil.Process(pid)
    check(
        child.ppid() == parent.pid and Path(child.exe()).resolve() == app,
        "Worker must be an immediate sibling",
    )
    args = child.cmdline()
    expected = ["-b", "--factory-startup", "--disable-autoexec"]
    if prefix:
        expected.append("--python-use-system-env")
    expected += [
        "--python-exit-code",
        "11",
        "-P",
        str(root / "ParallelGate.py"),
        "--",
        str(home / "job.json"),
        token,
    ]
    check(args[1:] == expected, "Unexpected background process arguments")
    check(Path(child.cwd()).resolve() == home and home.resolve() == home, "Job folder mismatch")
    check(
        not any(
            (home / v).exists() for v in ("job.json", "worker.json", "admitted", "result.json")
        ),
        "Job folder has been used",
    )
    for name in ("output", "config", "data", "temp"):
        p = home / name
        check(p.is_dir() and p.resolve() == p, "Job directory has been redirected")
    check(not any((home / "output").iterdir()), "Output folder is not empty")
    return child


def pausecheck(home, watch):
    host.paused()
    watch.detect()
    if shutil.disk_usage(home).free < 2 * host.G:
        raise guard.Busy("输出盘空间不足。")


def wait_exit(home, watch, child, scale, before):
    marker = home / "worker-exit.txt"
    # Synchronous wait on this one child. The launcher owns the handle throughout.
    while True:
        try:
            child_status = child.wait(0.24)
            break
        except psutil.TimeoutExpired:
            pausecheck(home, watch)
    deadline = time.perf_counter() + 6.0
    while not marker.is_file():
        if time.perf_counter() > deadline:
            raise RuntimeError("No process exit receipt")
        host.paused()
        time.sleep(0.002)
    host.paused()
    check(marker.resolve() == marker, "Unexpected exit receipt path")
    code, end = map(int, marker.read_text("ascii").split())
    elapsed = (end - before) / scale
    check(
        elapsed > 0 and not child.is_running() and child_status == code,
        "Worker exit status mismatch",
    )
    lines = (home / "blender.log").read_text("utf8", "replace").splitlines()
    for row in lines:
        if row.startswith(("GENERAL scene", "GENERAL done", "GENERAL fallback", "PARALLEL_GATE")):
            print(row, flush=True)
    if code:
        print("\n".join(lines[-16:])[-1400:], file=sys.stderr, flush=True)
        raise RuntimeError("背景渲染失败，请检查日志。")
    return dict(seconds=elapsed, **host.stats(home / "blender-gpu.csv", elapsed))


def finish(home, job, meta, preliminary):
    cfg = host.read(home / "scene.json")
    worker = host.read(home / "worker.json")
    check(worker["id"] == home.name and worker["backend"] == job["requested"], "任务不匹配。")
    route = processor_log.decision(cfg, worker)
    board = processor_log.usage(meta["stages"])
    meta.update(
        processor=route,
        board_activity=board,
        board_comparable=processor_log.eligibility(route, board),
        proof=host.proof(home, worker, cfg),
    )
    print("PROCESSOR", route, board["status"], flush=True)
    data = host.read(home / "dependencies.json")
    check(
        assets.summary(data) == cfg["dependencies"]
        and not data["missing"]
        and not data["unverified"],
        "资源核对未通过。",
    )
    assets.validate(data)
    check(host.digest(Path(job["source"])) == job["sha256"], "输入发生了变化。")
    meta.update(
        dependencies=cfg["dependencies"],
        backend=worker["backend"],
        native_reasons=cfg["native_reasons"],
        quality=cfg["quality"],
        samples=cfg["samples"],
        seed=cfg["seed"],
    )
    review = not first.finish(home, meta, preliminary)
    host.paused()
    meta["status"] = "review" if review else "complete"


def perform(args):
    (
        source,
        folder,
        proc,
        route,
        strict,
        start,
        before,
        freq,
        pid,
        stamp,
        used,
        front,
        last,
        prefix,
        guarded,
        verified,
        cache,
    ) = args
    home = Path(folder)
    path = Path(source)
    token = os.environ.pop("FIRSTRENDER_PARALLEL_ID", "")
    check(
        re.fullmatch("[a-f0-9]{24}", token) and route in ("optix", "source"), "请通过专用入口启动。"
    )
    check(
        re.fullmatch(r"\d{8}_\d{6}_[a-f0-9]{10}", home.name) and home.is_absolute(),
        "Wrong job identity",
    )
    host.paused()
    check(
        path.resolve(strict=True) == path and path.is_file() and path.suffix.lower() == ".blend",
        "请选择可信的本地工程。",
    )
    scale = int(freq)
    begin = int(start) / scale
    check(
        0 <= time.perf_counter() - begin <= 30 and int(before) >= int(start),
        "Monotonic clock mismatch",
    )
    app = host.exe()
    use_cache = prefix != "-"
    child = identity(app, home, int(proc), token, use_cache)
    print("GENERAL_JOB", home, flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        signature = pool.submit(host.digest, path)
        prepared = pool.submit(bootcache.select, app) if int(cache) else None
        watch = Watch(app, bool(int(strict)), child.pid)
        previous(watch, *map(int, (pid, stamp, used, front, last)))
        # Keep the native CPU sample in the 1.5 s history. It was taken BEFORE
        # the reported guard tick. Both clocks are local, monotonically increasing.
        sample = int(guarded) / scale
        check(
            begin <= sample <= int(before) / scale <= time.perf_counter(),
            "Invalid workstation timestamps",
        )
        if watch.idle:
            watch.history.insert(
                0, (time.monotonic() - max(0.0, time.perf_counter() - sample), int(used) / 1e7)
            )
        reader = pool.submit(host.prime_readers)
        meta = dict(
            status="working",
            id=home.name,
            stages={},
            experimental_candidate=False,
            before_child_s=(int(before) - int(start)) / scale,
            factory_bytecode=use_cache,
            parallel=dict(
                native_guard_s=int(guarded) / scale - begin,
                native_cache_s=int(verified) / scale - begin,
                python_checked_s=time.perf_counter() - begin,
            ),
        )
        try:
            ready_at = sample + 0.50 if watch.idle else 0.0
            while not all(r is None or r.done() for r in (signature, prepared, reader)):
                time.sleep(0.03)
                if not child.is_running():
                    raise RuntimeError("空载进程已退出。")
                pausecheck(home, watch)
            check(signature.result(), "Missing source hash")
            found = prepared.result() if prepared else None
            check(
                not use_cache or Path(prefix) == found,
                "原厂模块校验结果发生变化，请使用 FirstNative.py。",
            )
            if found and not use_cache:
                print("本次未使用预编译模块，使用原厂启动。", flush=True)
            if guard.remaining() < 4.5 * host.G:
                raise guard.Busy("可用内存或提交空间不足。")
            for part in (home, app.parent):
                check(shutil.disk_usage(part).free > 6 * host.G, "需要 6 GiB 安全余量。")
            host.gpu_idle(guard.device())
            reader.result()
            while True:
                remain = ready_at - time.perf_counter()
                if remain <= 0:
                    break
                time.sleep(min(0.095, remain))
                pausecheck(home, watch)
            pausecheck(home, watch)
            previous(watch, *map(int, (pid, stamp, used, front, last)))
            guard.check_compute({*watch.idle, child.pid})
            gpu = guard.device()
            host.gpu_idle(gpu)
            if guard.remaining() < 4.5 * host.G:
                raise guard.Busy("可用内存不足。")
            check(child.is_running(), "未获许可前后台进程已退出。")
            job = dict(
                id=home.name,
                source=str(path),
                sha256=signature.result(),
                directory=str(home),
                gpu=gpu,
                frames="current",
                backend=route,
                threads=0,
                reserve=6 * host.G,
                pause=str(host.PAUSE),
                memory_gib=guard.remaining() / host.G,
                blender=str(app),
                memory="normal",
                strict_assets=True,
                wait_admission=True,
                requested=route,
                t0=begin,
                quality="source",
                seed=None,
                tiles="auto",
                no_persistent_data=False,
                first_view=True,
                parallel_token=token,
                worker_pid=child.pid,
            )
            host.atomic(home / "job.json", job)
            stop = threading.Event()
            ready = pool.submit(first.notice, home, job, stop)
            try:
                host.paused()
                part = home / "admission.tmp"
                with part.open("x", encoding="ascii") as out:
                    out.write(token)
                part.rename(home / "admitted")
                meta["parallel"]["admitted_s"] = time.perf_counter() - begin
                meta["stages"]["blender"] = wait_exit(home, watch, child, scale, int(before))
            finally:
                stop.set()
            finish(home, job, meta, ready.result())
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
            host.atomic(home / "result.json", meta)
    host.paused()
    result = host.read(home / "result.json")
    if result["status"] == "review":
        print("请先复核日志。", home, flush=True)
        return 3
    check(result["status"] == "complete", "未交付。")
    (name,) = result["proof"]
    print("FIRST_READY", home / "output" / name, round(result["elapsed_s"], 5), "s", flush=True)
    return 0


def main(args):
    try:
        return perform(args)
    except (guard.Busy, KeyboardInterrupt) as e:
        print("已让出工作站。", e, file=sys.stderr)
        return 2
    except Exception as e:
        print("成片未交付。", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
