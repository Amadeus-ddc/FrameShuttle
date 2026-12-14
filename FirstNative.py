# SPDX-License-Identifier: GPL-3.0-or-later
"""One new .blend, one fresh isolated Blender process. No sample or pass overrides."""

import sys
import time
import argparse
from pathlib import Path

sys.dont_write_bytecode = True
from AnyBlend import host, root
from RunDiagnostics import diagnostics, message


def notice(folder, job, stop):
    """Verify the file concurrently with normal renderer shutdown.
    This is an intermediate notification. The parent checks the exit code,
    input digest and all of the final logs and files before final delivery.
    """
    import assets
    import processor_log

    done = folder / "worker.json"
    while not done.is_file():
        if stop.wait(0.012):
            if not done.is_file():
                return None
            break
    observed = time.perf_counter()
    host.paused()
    meta = host.read(done)
    cfg = host.read(folder / "scene.json")
    host.check(
        meta["id"] == folder.name and meta["backend"] == job["requested"],
        "渲染回执与本次任务不符。",
    )
    host.check(
        len(cfg["selected"]) == len(meta["frames"]) == 1 and cfg["selected"][0] == cfg["frame"],
        "只允许工程当前帧。",
    )
    host.check(cfg.get("quality", "source") == "source", "采样策略已改变。")
    device = processor_log.decision(cfg, meta)
    deps = host.read(folder / "dependencies.json")
    audit = assets.summary(deps)
    host.check(
        audit == cfg["dependencies"] and not audit["missing"] and not audit["unverified"],
        "输入依赖未通过复核。",
    )
    assets.validate(deps)
    check = host.proof(folder, meta, cfg)
    host.check(host.digest(Path(job["source"])) == job["sha256"], "核对时输入已变化。")
    signals = diagnostics(folder)
    (file,) = check
    record = dict(
        proof=check,
        dependencies=audit,
        processor=device,
        seen_s=observed - job["t0"],
        checked_s=time.perf_counter() - job["t0"],
        reported=not (signals["missing"] or signals["review"]),
    )
    host.paused()
    if record["reported"]:
        print(
            "FIRST_VIEW", folder / "output" / file, round(record["checked_s"], 5), "s", flush=True
        )
    return record


def finish(folder, meta, record):
    host.check(
        record
        and meta["proof"] == record["proof"]
        and meta["dependencies"] == record["dependencies"]
        and meta["processor"] == record["processor"],
        "提前核对结果与最终文件不一致。",
    )
    signals = diagnostics(folder)
    meta["diagnostics"] = signals
    meta["first_view"] = record
    if signals["counts"] or signals["missing"]:
        print("日志检查", message(signals), flush=True)
    if not record["reported"] or signals["missing"] or signals["review"]:
        return False
    return True


def render(file, output=None, *, source=False, strict=False, startup=True):
    path = Path(file).expanduser().resolve(strict=True)
    if path.suffix.lower() != ".blend":
        raise ValueError("请选择可信的 .blend 文件。")
    return host.launch(
        path,
        output or root / "general-jobs",
        backend="source" if source else "optix",
        strict=strict,
        strict_assets=True,
        quality="source",
        precompiled=startup,
        early=(notice, finish),
    )


def main(argv=None):
    p = argparse.ArgumentParser(
        description="按工程原采样、原通道、原分块和原降噪设置渲染当前帧。常规 Cycles 使用 OptiX。"
    )
    p.add_argument("project", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--source-device", action="store_true", help="保留工程 CPU 或 GPU 选择。")
    p.add_argument("--strict", action="store_true", help="有其他 Blender 窗口时退出。")
    p.add_argument("--no-startup-cache", action="store_true")
    a = p.parse_args(argv)
    try:
        where = render(
            a.project,
            a.out,
            source=a.source_device,
            strict=a.strict,
            startup=not a.no_startup_cache,
        )
        result = host.read(where / "result.json")
        if result["status"] == "review":
            print("请先复核日志。", where, flush=True)
            return 3
        host.check(result["status"] == "complete", "缺少最终成功状态。")
        (name,) = result["proof"]
        print(
            "FIRST_READY", where / "output" / name, round(result["elapsed_s"], 5), "s", flush=True
        )
        return 0
    except (host.guard.Busy, KeyboardInterrupt) as exc:
        print("已让出工作站。", exc, file=sys.stderr)
        return 2
    except Exception as exc:
        print("成片未交付。", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
