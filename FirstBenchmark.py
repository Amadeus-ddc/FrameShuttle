# SPDX-License-Identifier: GPL-3.0-or-later
"""Reproducible first-frame comparisons for user-supplied, trusted projects.
Two independent process starts per round, two rounds, reversed order. No input cache.
"""

from __future__ import annotations
import sys

sys.dont_write_bytecode = True
from pathlib import Path
import json
from ExplainFirst import inspect as inspect_frame, read, digest, require, plain, positive
from CheckExact import marks

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "general"))
EVENTS = ("GENERAL_JOB", "GENERAL_READY", "FIRST_VIEW", "FIRST_READY")
PARAMS = (
    "frame",
    "engine",
    "camera",
    "dimensions",
    "view_layers",
    "view",
    "look",
    "display",
    "exposure",
    "format",
    "channels",
    "depth",
    "transparent",
    "compositor",
    "motion_blur",
    "seed",
    "seed_animation",
    "samples",
    "adaptive",
    "minimum",
    "threshold",
    "bounces",
    "denoise",
    "denoiser",
    "denoise_gpu",
    "denoise_quality",
    "prefilter",
    "tile",
    "auto_tile",
    "version",
    "build",
)


def write_new(path, body):
    data = json.dumps(body, ensure_ascii=False, indent=2, allow_nan=False)
    with path.open("x", encoding="utf8") as f:
        f.write(data + "\n")


def series(n):
    first = [
        (k, side, 0)
        for k in range(n)
        for side in (("base", "test") if not k % 2 else ("test", "base"))
    ]
    return first + [(k, s, 1) for k, s, _ in first[::-1]]


def study(files):
    rows = []
    seen = set()
    for raw in files:
        p = Path(raw).expanduser().resolve(strict=True)
        require(p.suffix.lower() == ".blend" and p.is_file(), "请输入可信的 .blend 文件。")
        h = digest(p)
        require(h not in seen, "输入中有相同文件，不能按独立项目计数。")
        seen.add(h)
        rows.append(dict(file=p.name, sha256=h, path=str(p)))
    require(bool(rows), "缺少对照工程。")
    return rows


def capture(where, target, source):
    rec = read(where, "run.json")
    events = rec["events"]
    test = target == "test"
    require(target in ("test", "base") and rec["code"] == 0, "任务停止或未通过检查。")
    needed = ["GENERAL_JOB"] + (["FIRST_VIEW", "FIRST_READY"] if test else ["GENERAL_READY"])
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
        and r["path"] == "optix"
        and request["strict_assets"]
        and request["requested"] == "optix"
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

    deps = assets.summary(read(folder, "dependencies.json"))
    require(
        not deps["missing"]
        and not deps["unverified"]
        and deps == sc["dependencies"] == output["dependencies"],
        "工程依赖有异常。",
    )
    if test:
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
    else:
        require(not output.get("first_view"), "对照入口不符。")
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
        view_s=points[1] if test else None,
        ready_s=points[-2],
        wall_s=points[-1],
        render_s=r["breakdown"]["render_save_s"],
        gpu_Wh=r["sampled_board_Wh"],
    ), image


def agreement(a, x, b, y):
    require(
        all(a[k] == b[k] for k in ("source", "frame", "processor", "static", "settings")),
        "两次输入、设置、设备或依赖不一致。",
    )
    same = a["sha256"] == b["sha256"]
    png = x.suffix.lower() == y.suffix.lower() == ".png"
    match = same or png and marks(x) == marks(y)
    if same:
        rgb = alpha = 0
    elif (png or x.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff")) and a["settings"][
        "channels"
    ] in ("RGB", "RGBA"):
        from pixelcheck import pair

        diff = pair(x, y)
        rgb = diff["maximum"]
        alpha = diff["alpha_maximum"]
    else:
        rgb = alpha = None
    require(digest(x) == a["sha256"] and digest(y) == b["sha256"], "对照期间文件已变化。")
    return dict(
        identical_bytes=same,
        metadata=bool(match),
        max_color=rgb,
        max_alpha=alpha,
        exact=bool(match and rgb == alpha == 0),
    )
