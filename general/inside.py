# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs only inside a new, factory-startup, background Blender process."""

import sys

sys.dont_write_bytecode = True
from pathlib import Path
import os
import time
import json
import shutil
import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from features import parse_frames, describe, use_gpu, isolate_outputs, atomic


def check(flag, msg):
    if not flag:
        raise RuntimeError(msg)


def report(event, **row):
    print("GENERAL", event, json.dumps(row, ensure_ascii=False, separators=(",", ":")), flush=True)


def active(job):
    check(not Path(job["pause"]).exists(), "pause requested")
    check(shutil.disk_usage(job["directory"]).free >= job["reserve"], "disk reserve")


def load(job):
    active(job)
    path = Path(job["source"])
    t = time.perf_counter()
    if "builder" in job:
        from make_scene import execute

        s, cost = execute(bpy, job, report)
        return s, cost, isolate_outputs(bpy)
    result = bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    check("FINISHED" in result and Path(bpy.data.filepath).resolve() == path, "未能载入工程")
    check(not bpy.app.autoexec_fail, "此场景依赖自动执行脚本，无法在禁用脚本下保证画面。")
    scn = bpy.context.scene
    elapsed = time.perf_counter() - t
    suppressed = isolate_outputs(bpy)
    report("open", elapsed=elapsed, muted_outputs=suppressed)
    return scn, elapsed, suppressed


def native(job, s, frames, dst, backend):
    r = s.render
    if job.get("no_persistent_data"):
        r.use_persistent_data = False
    initial = s.render.engine
    enabled = "source"
    if initial == "CYCLES" and (backend != "source" or s.cycles.device == "GPU"):
        if (
            not s.cycles.shading_system
            and not getattr(s.cycles, "use_guiding", False)
            and not (
                (backend == "auto" or job.get("first_view"))
                and s.cycles.time_limit > 0
                and s.cycles.device == "CPU"
            )
        ):
            enabled = use_gpu(bpy)
            s.cycles.device = "GPU"
    if r.is_movie_format:
        if hasattr(r.image_settings, "media_type"):
            r.image_settings.media_type = "IMAGE"
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGBA" if r.film_transparent else "RGB"
        report("format", still="PNG", reason="movie")
    if (
        backend == "auto"
        and initial == "CYCLES"
        and enabled != "source"
        and s.cycles.time_limit <= 0
    ):
        import plan

        resources = plan.apply(s, job, len(frames))
        report("resources", **resources)
        atomic(dst.parent / "resources.json", resources)
    if r.use_multiview:
        raise RuntimeError("多视图工程需要单独的视图交付方式，目前只支持单视图输出。")
    r.use_file_extension = True
    r.use_placeholder = False
    r.use_overwrite = False
    stats = []
    for f in frames:
        active(job)
        start = time.perf_counter()
        if s.frame_current != f:
            s.frame_set(f)
        if "adjusted" in job:
            c = s.cycles
            check(
                job["adjusted"]
                == (
                    c.samples,
                    c.use_adaptive_sampling,
                    c.adaptive_min_samples,
                    c.adaptive_threshold,
                    c.seed,
                ),
                "动画更改了采样参数，请用默认设置渲染。",
            )
        ext = r.file_extension
        if not ext or not ext.startswith(".") or len(ext) > 13 or not ext[1:].isalnum():
            raise ValueError("无法确定输出格式")
        name = f"{f:04d}" + ext
        path = dst / name
        part = dst / (".part-" + name)
        check(not path.exists() and not part.exists(), "文件已存在")
        r.filepath = str(part)
        import processor_log

        processor = processor_log.current(bpy, s, enabled, job.get("first_device"))
        report("render", frame=f, engine=initial, device=enabled, processor=processor)
        check("FINISHED" in bpy.ops.render.render(write_still=True), "Blender 未完成")
        check(part.is_file() and part.stat().st_size > 30 and part.resolve() == part, "未生成输出")
        part.rename(path)
        elapsed = time.perf_counter() - start
        record = dict(
            frame=f,
            seconds=elapsed,
            file=name,
            bytes=path.stat().st_size,
            device=enabled,
            processor=processor,
        )
        stats.append(record)
        with (dst.parent / "frames.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(record, ensure_ascii=False) + "\n")
        report("done", **record)
    return stats


def main(request=None):
    check(
        bpy.app.background and os.getenv("FIRSTRENDER_CHILD") == "ANYBLEND1",
        "请通过 AnyBlend.py 启动",
    )
    if request is None:
        request = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    job = json.loads(request.read_text("utf8"))
    home = Path(job["directory"])
    check(
        home == Path.cwd().resolve() == request.parent and home.resolve() == home, "作业路径不匹配"
    )
    dst = home / "output"
    check(dst.is_dir() and dst.resolve() == dst and not any(dst.iterdir()), "输出目录必须独立")
    now = time.perf_counter()
    if job.get("wait_admission"):
        while not (home / "admitted").is_file():
            if time.perf_counter() - now > 12:
                raise RuntimeError("未通过工作站空闲检查。")
            time.sleep(0.005)
    t = time.perf_counter()
    scn, cost, muted = load(job)
    frames = parse_frames(
        job.get("frames"), scn.frame_current, scn.frame_start, scn.frame_end, scn.frame_step
    )
    check(frames and -1048574 <= min(frames) <= max(frames) <= 1048574, "无效帧")
    if frames[0] != scn.frame_current:
        scn.frame_set(frames[0])
    from sampling import adjusted, automatic, reference_supported

    can_verify = reference_supported(scn)
    if job.get("quality") == "auto":
        job["quality"] = automatic(scn)
    original = adjusted(scn, job.get("quality", "source"), job.get("seed"))
    info = describe(bpy, scn)
    import assets

    dependencies = assets.inspect(bpy)
    atomic(home / "dependencies.json", dependencies)
    info["dependencies"] = assets.summary(dependencies)
    if dependencies["missing"] or dependencies["unverified"]:
        report("dependencies", **info["dependencies"])
    if job.get("strict_assets") and (dependencies["missing"] or dependencies["unverified"]):
        raise ValueError("存在丢失或未核实的外部依赖。请检查 dependencies.json。")
    job["has_volume"] = info["volume"]
    info.update(
        quality=job.get("quality", "source"),
        before_sampling=original,
        reference_supported=can_verify,
    )
    if original:
        job["adjusted"] = (
            scn.cycles.samples,
            scn.cycles.use_adaptive_sampling,
            scn.cycles.adaptive_min_samples,
            scn.cycles.adaptive_threshold,
            scn.cycles.seed,
        )
    info.update(
        open_s=cost,
        muted_file_outputs=muted,
        selected=frames,
        admission_s=t - now,
        started_s=now - job["t0"],
    )
    if "builder" in job:
        info["build_s"] = info.pop("open_s")
    report(
        "scene",
        engine=info["engine"],
        size=info["dimensions"],
        materials=info["materials"],
        textures=info["textures"],
        native_reasons=info["native_reasons"],
        samples=info["samples"],
    )
    atomic(home / "scene.json", info)
    mode = job["backend"]
    check(mode in ("inspect", "source", "optix", "auto"), "Unrecognized task")
    if mode == "inspect":
        stats = []
    else:
        stats = native(job, scn, frames, dst, mode)
    assets.validate(dependencies)
    atomic(home / "worker.json", dict(frames=stats, backend=mode, id=job["id"]))
    report("complete", id=job["id"])


if __name__ == "__main__":
    main()
