# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare two isolated launches on trusted local .blend files, in both orders."""

from __future__ import annotations
import argparse
import sys
import os
import subprocess as sp
import time
import datetime as dt
import uuid
from pathlib import Path

sys.dont_write_bytecode = True
from FirstBenchmark import (
    ROOT,
    study,
    series,
    write_new,
    plain,
    require,
    digest,
    read,
    capture,
    EVENTS,
)
from ParallelReview import pairup, aggregate, display


def name(k, s, n):
    return "trial_%04d_%s_%d" % (k + 1, s, n + 1)


def order(n):
    return [[k, "native" if s == "base" else "parallel", q] for k, s, q in series(n)]


def versions():
    return {
        f: digest(ROOT / f)
        for f in [
            "FirstNative.py",
            "AnyBlend.py",
            "RunDiagnostics.py",
            "ParallelFirst.exe",
            "ParallelControl.py",
            "ParallelGate.py",
            "general/inside.py",
            "general/host.py",
            "general/assets.py",
            "core/guard.py",
            "general/processor_log.py",
            "general/features.py",
            "general/bootcache.py",
            "FirstBenchmark.py",
            "ParallelBenchmark.py",
            "ParallelReview.py",
            "ExplainFirst.py",
            "CheckExact.py",
            "general/pixelcheck.py",
        ]
    }


def checked_result(where, source, as_saved):
    if not as_saved:
        return capture(where, "test", source)
    from FirstBenchmark import positive, inspect_frame, PARAMS

    rec = read(where, "run.json")
    events = rec["events"]
    require(rec["code"] == 0, "任务停止或未通过检查。")
    needed = ["GENERAL_JOB", "FIRST_VIEW", "FIRST_READY"]
    require(set(events) == set(needed), "任务通知不完整。")
    points = [positive(events[k]) for k in needed] + [positive(rec["wall_s"])]
    require(points == sorted(points), "通知时间顺序异常。")
    require(where.is_dir() and where.resolve() == where, "测量目录有重定向。")
    jobs = [p for p in where.iterdir() if p.name.startswith("20") and p.is_dir()]
    require(len(jobs) == 1, "无法确认单次渲染的作业目录。")
    folder = plain(where, jobs[0].name)
    r = inspect_frame(folder)
    require(not r["diagnostics"]["missing"] and not r["diagnostics"]["review"], "日志要求复核。")
    request = read(folder, "job.json")
    output = read(folder, "result.json")
    sc = read(folder, "scene.json")
    proof = output["proof"]
    (name,) = proof
    image = plain(plain(folder, "output"), name)
    require(
        r["source_sha256"] == source
        and r["path"] == "source"
        and request["strict_assets"]
        and request["requested"] == "source"
        and request["quality"] == sc["quality"] == r["quality"] == "source"
        and not sc.get("before_sampling")
        and not (folder / "resources.json").exists(),
        "输入、原生参数或处理路径不一致。",
    )
    require(
        r["frame"] == sc["frame"]
        and request["frames"] == "current"
        and request["tiles"] == "auto"
        and request["seed"] is None
        and request["memory"] == "normal"
        and not request["no_persistent_data"],
        "工程帧、分块或内存选项已改变。",
    )
    require(
        r["internal_s"] <= rec["wall_s"]
        and positive(rec["t0"]) <= positive(request["t0"]) <= rec["t0"] + points[0],
        "计时冲突。",
    )
    import assets
    import processor_log

    deps = assets.summary(read(folder, "dependencies.json"))
    require(
        not deps["missing"]
        and not deps["unverified"]
        and deps == sc["dependencies"] == output["dependencies"],
        "工程依赖有异常。",
    )
    require(
        processor_log.decision(sc, read(folder, "worker.json")) == r["processor"], "设备回执有误。"
    )
    if sc["engine"] == "CYCLES" and sc["device"] == "CPU":
        require(r["processor"] == "CPU", "保存的 CPU 设置未保留。")
    view = output["first_view"]
    require(
        view["reported"]
        and view["proof"] == proof
        and view["dependencies"] == deps
        and view["processor"] == r["processor"]
        and output["diagnostics"] == r["diagnostics"]
        and 0
        < view["seen_s"]
        <= view["checked_s"]
        <= points[1] + rec["t0"] - request["t0"] + 0.001,
        "首图与终检不一致。",
    )
    lines = plain(where, "study.log").read_text("utf8", "replace").splitlines()
    names = [s.partition(" ")[0] for s in lines if s.partition(" ")[0] in EVENTS]
    require(
        names == needed
        and any(s.startswith("GENERAL_JOB ") and s.endswith(folder.name) for s in lines),
        "事件与渲染日志不一致。",
    )
    settings = {k: sc[k] for k in PARAMS}
    return dict(
        job=folder.name,
        file=name,
        sha256=r["image_sha256"],
        engine=r["engine"],
        processor=r["processor"],
        frame=r["frame"],
        source=source,
        static=deps["metadata_sha256"],
        settings=settings,
        view_s=points[1],
        ready_s=points[-2],
        wall_s=points[-1],
        render_s=r["breakdown"]["render_save_s"],
        gpu_Wh=r["sampled_board_Wh"],
    ), image


def once(where, side, src, strict, cold, as_saved):
    from AnyBlend import host

    host.paused()
    require(digest(Path(src["path"])) == src["sha256"], "输入已变化。")
    cmd = (
        [str(ROOT / "ParallelFirst.exe")]
        if side == "parallel"
        else [sys.executable, "-B", "-u", str(ROOT / "FirstNative.py")]
    )
    cmd.extend([src["path"], "--out", str(where)])
    if as_saved:
        cmd.append("--source-device")
    if strict:
        cmd.append("--strict")
    if cold:
        cmd.append("--no-startup-cache")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    entries = {}
    where.mkdir(exist_ok=False)
    with (where / "study.log").open("xb") as log, host.ownership.tree() as launch:
        start = time.perf_counter()
        with launch(
            cmd,
            cwd=where,
            env=env,
            stdout=sp.PIPE,
            stderr=sp.STDOUT,
            creationflags=sp.CREATE_NO_WINDOW,
        ) as proc:
            for raw in proc.stdout:
                now = time.perf_counter() - start
                log.write(raw)
                log.flush()
                line = raw.decode("utf8", "replace").strip()
                marker = line.partition(" ")[0]
                if marker in EVENTS:
                    require(marker not in entries, "重复回执。")
                    entries[marker] = now
                    if marker == "FIRST_READY":
                        print(line, flush=True)
            status = proc.wait()
        total = time.perf_counter() - start
    write_new(where / "run.json", dict(wall_s=total, events=entries, code=status, t0=start))
    if status == 2:
        raise host.guard.Busy("其他活动或暂停。")
    require(not status, "出图未通过。请查看 " + str(where / "study.log"))
    require(digest(Path(src["path"])) == src["sha256"], "工程在运行期间有变化。")


def review(root):
    plan = read(root, "plan.json")
    rows = plan["inputs"]
    require(rows and len({v["sha256"] for v in rows}) == len(rows), "输入不存在或重复。")
    require(plan["order"] == order(len(rows)), "次序不符合登记。")
    require(plan["program"] == versions(), "测量环境中的程序已变更，请用原版本复核。")
    cases = [{} for v in rows]
    startup = []
    for k, side, i in plan["order"]:
        block = plain(root, name(k, side, i))
        rec, pic = checked_result(block, rows[k]["sha256"], plan["source_device"])
        job = plain(block, rec["job"])
        req = read(job, "job.json")
        meta = read(job, "result.json")
        require(
            ("parallel" in meta) == ("parallel_token" in req) == (side == "parallel"),
            "测量入口与记录不符。",
        )
        if side == "parallel":
            require(
                req["wait_admission"]
                and req["worker_pid"] > 0
                and plain(job, "admitted").read_text("ascii") == req["parallel_token"],
                "并行启动缺少放行记录。",
            )
            status, ticks = plain(job, "worker-exit.txt").read_text("ascii").split()
            require(int(status) == 0 and int(ticks) > 0, "进程退出异常。")
        startup.append(meta["factory_bytecode"])
        cases[k][side, i] = (rec, pic)
    require(
        len(set(startup)) == 1 and not (plan["no_startup_cache"] and startup[0]),
        "两边原厂模块预编译状态不同。",
    )
    data = [pairup(rec["file"], "job_%04d" % (i + 1), cases[i]) for i, rec in enumerate(rows)]
    return dict(
        summary=aggregate(data), items=data, factory_bytecode=startup[0], program=plan["program"]
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="比较 FirstNative.py 与 ParallelFirst.exe。每个 .blend 出图四次，保留原通道与降噪。"
    )
    parser.add_argument("files", nargs="*", type=Path)
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--plan", action="store_true", help="只列计划，不渲染")
    how.add_argument("--report", type=Path, help="重新核对已有结果目录")
    how.add_argument("--out", type=Path, help="在现有目录内新建一份测试")
    parser.add_argument("--strict", action="store_true", help="有其他 Blender 时退出")
    parser.add_argument(
        "--source-device", action="store_true", help="两边保持工程保存的 CPU 或 GPU 选择"
    )
    parser.add_argument(
        "--no-startup-cache", action="store_true", help="两边都不使用本工具预编译的 Blender 模块"
    )
    args = parser.parse_args(argv)
    from AnyBlend import host

    try:
        if args.report:
            require(
                not (args.files or args.no_startup_cache or args.source_device or args.strict),
                "复查只需测量目录。",
            )
            root = args.report.resolve(strict=True)
            result = review(root)
            require(result == read(root, "summary.json"), "本次复算与历史汇总不同。")
        else:
            sources = study(args.files)
            n = len(sources)
            print("工程", n, "渲染", n * 4, "次。")
            print("保留保存设备" if args.source_device else "原入口 OptiX 选择策略")
            for s in sources:
                print(s["file"], s["sha256"])
            if args.plan:
                return 0
            dst = args.out.expanduser().resolve(strict=True)
            require(dst.is_dir(), "请输入现有文件夹。")
            host.paused()
            root = plain(
                dst,
                "parallel_" + dt.datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:10],
            )
            root.mkdir()
            print("PARALLEL_STUDY", root, flush=True)
            sequence = order(n)
            write_new(
                root / "plan.json",
                dict(
                    inputs=sources,
                    order=sequence,
                    strict=args.strict,
                    source_device=args.source_device,
                    no_startup_cache=args.no_startup_cache,
                    program=versions(),
                ),
            )
            for k, s, r in sequence:
                print(k + 1, s, r + 1, flush=True)
                once(
                    plain(root, name(k, s, r)),
                    s,
                    sources[k],
                    args.strict,
                    args.no_startup_cache,
                    args.source_device,
                )
            result = review(root)
            write_new(root / "summary.json", result)
        display(result["summary"])
        if result["summary"]["strict"] != result["summary"]["n"]:
            print("存在输出差异。请检查原图与日志，不可直接认定等质提速。")
            return 3
        return 0
    except (host.guard.Busy, KeyboardInterrupt) as error:
        print("已让出工作站。", error, file=sys.stderr)
        return 2
    except Exception as error:
        print("对照未通过。", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
