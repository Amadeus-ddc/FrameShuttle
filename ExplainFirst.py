# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and bind an existing first-frame receipt. No Blender, GPU query or network call.
Describe a counterfactual limit while holding each measured complement constant.
"""

from __future__ import annotations
import argparse
import hashlib
import json
import math
import sys
from RunDiagnostics import diagnostics, message
from pathlib import Path


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(file):
    h = hashlib.sha256()
    with file.open("rb") as fp:
        while b := fp.read(1048576):
            h.update(b)
    return h.hexdigest()


def plain(root, leaf):
    if (
        not isinstance(leaf, str)
        or not leaf
        or any(s in leaf for s in ("\\", "/", ":", "\0"))
        or leaf in (".", "..")
    ):
        raise ValueError("记录中的路径无效。")
    p = root / leaf
    require(not p.is_reserved() and p.resolve() == p and p.parent == root, "记录路径被重定向。")
    return p


def read(folder, leaf):
    f = plain(folder, leaf)
    require(f.is_file() and 0 < f.stat().st_size < 64 * 1024**2, "缺少记录或记录过大 " + leaf)
    return json.loads(f.read_text("utf-8"))


def positive(v, zero=False):
    require(
        isinstance(v, (float, int))
        and not isinstance(v, bool)
        and math.isfinite(v)
        and (v >= 0 if zero else v > 0),
        "无效时间或倍率。",
    )
    return v


def bounds(wall, render, target=100):
    total = positive(wall)
    cost = positive(render)
    require(1 < positive(target) <= 1.0e9 and cost <= total, "请核实总时长和目标倍率。")
    rest = total - cost
    budget = total / target

    def test(x, fixed):
        slack = budget - fixed
        return dict(
            limit=(total / fixed if fixed else None),
            minimum_speedup=(x / slack if slack > 0 else None),
            target_possible=slack > 0,
            remaining_s=slack,
        )

    return dict(
        render_save_s=cost,
        outside_s=rest,
        wall_s=total,
        target=target,
        budget_s=budget,
        render_only=test(cost, rest),
        outside_only=test(rest, cost),
    )


def inspect(folder, target=100, arm=None):
    req = read(folder, "job.json")
    meta = read(folder, "result.json")
    scene = read(folder, "scene.json")
    worker = read(folder, "worker.json")
    require(
        meta["status"] == "complete" and req["id"] == worker["id"] == meta["id"] == folder.name,
        "作业不完整或编号不一致。",
    )
    require(
        worker["backend"] == meta["backend"]
        and len(worker["frames"]) == len(meta.get("proof", {})) == 1,
        "需要单帧交付记录。批处理和检查模式没有单帧计时边界。",
    )
    frame = worker["frames"][0]
    name = frame["file"]
    require(scene["selected"] == [frame["frame"]], "帧号不一致。")
    info = meta["proof"][name]
    output = plain(folder, "output")
    file = plain(output, name)
    require(
        file.is_file()
        and file.stat().st_size == frame["bytes"] == info["bytes"]
        and digest(file) == info["sha256"],
        "成片尺寸或散列已变化。",
    )
    full = positive(meta["elapsed_s"])
    if arm is not None:
        require(
            arm["id"] == folder.name
            and arm["sha256"] == info["sha256"]
            and arm["frame"] == frame["frame"]
            and arm["backend"] == meta["backend"]
            and arm["file"] == folder.name + "/output/" + name,
            "对照记录与单帧结果不一致。",
        )
        seconds = positive(arm["wall_s"])
        require(seconds >= full, "对照计时比内部计时短。")
    else:
        seconds = full
    channels = meta["stages"]
    native = bool(
        len(channels) == 1
        and not meta.get("fallback")
        and meta["backend"]
        in ("optix", "auto", "cuda-first", "source", "smart", "cold", "osl-optix", "svm-lab")
    )
    sampled = [s.get("gpu_Wh") for s in channels.values()]
    good = bool(
        meta.get("board_comparable")
        and sampled
        and all(isinstance(v, (float, int)) and math.isfinite(v) and v > 0 for v in sampled)
    )
    record = dict(
        id=folder.name,
        role=arm["role"] if arm else "standalone",
        image_sha256=info["sha256"],
        source_sha256=req["sha256"],
        frame=frame["frame"],
        dimensions=scene["dimensions"],
        engine=scene["engine"],
        path=meta["backend"],
        processor=meta.get("processor"),
        policy=meta.get("device_policy"),
        samples=meta.get("samples") if scene["engine"] == "CYCLES" else None,
        quality=meta.get("quality"),
        clock="external" if arm else "internal",
        wall_s=seconds,
        internal_s=full,
        sampled_board_Wh=sum(sampled) if good else None,
        stages={k: positive(s["seconds"]) for k, s in channels.items()},
    )
    record["diagnostics"] = diagnostics(folder)
    if not native:
        record["scope"] = "分段或有回退，只列已计时的阶段。"
        return record
    (step,) = channels.values()
    call = positive(frame["seconds"])
    source_cost = "build_s" if "builder" in req else "open_s"
    require(
        ("build_s" in scene) != ("open_s" in scene) and source_cost in scene,
        "建模或工程载入计时不完整。",
    )
    numbers = [positive(scene[x], True) for x in ("started_s", "admission_s", source_cost)]
    require(call <= step["seconds"] <= full and sum(numbers) + call <= full, "时间区间不一致。")
    record.update(
        breakdown=bounds(seconds, call, target),
        entry_s=numbers[0],
        admission_s=numbers[1],
        open_or_build_s=numbers[2],
        other_s=seconds - call - sum(numbers),
    )
    return record


def inspect_report(root, target=100):
    doc = read(root, "report.json")
    require(doc["status"] == "complete" and doc["runs"], "只接受已完成的单工程报告。")
    rows = []
    for a in doc["runs"]:
        worker = plain(root, a["id"])
        r = inspect(worker, target, a)
        require(r["source_sha256"] == doc["sha256"], "对照工程散列不相同。")
        rows.append(r)
    index = {t["id"]: t for t in rows}
    require(len(index) == len(rows), "作业编号重复。")
    comparisons = []
    used = set()
    for p in doc["comparisons"]:
        b, t = index[p["base"]], index[p["test"]]
        require(
            b["role"] == "base"
            and t["role"] == "test"
            and b["frame"] == t["frame"]
            and b["dimensions"] == t["dimensions"]
            and b["id"] not in used
            and t["id"] not in used,
            "两次计时没有正确配对。",
        )
        used.update((b["id"], t["id"]))
        both = b["sampled_board_Wh"] and t["sampled_board_Wh"]
        d = p["difference"]
        eq = bool(
            d.get("rgb_a")
            and d.get("rgb_a") == d.get("rgb_b")
            and not d["maximum"]
            and not d["alpha_maximum"]
        )
        comparisons.append(
            dict(
                base=b["id"],
                test=t["id"],
                speed=b["wall_s"] / t["wall_s"],
                same_pixels_in_report=eq,
                identical_files=b["image_sha256"] == t["image_sha256"],
                board_Wh_ratio=(t["sampled_board_Wh"] / b["sampled_board_Wh"] if both else None),
            )
        )
    require(
        len(comparisons) > 0 and len(used) == sum(x["role"] in ("base", "test") for x in rows),
        "对照轮次不完整。",
    )
    return dict(runs=rows, pairs=comparisons, all_arm_seconds=sum(v["wall_s"] for v in rows))


def explain(path, target=100):
    start = Path(path).resolve(strict=True)
    root = start if start.is_dir() else start.parent
    if not start.is_dir():
        require(
            start.name in ("result.json", "report.json"),
            "请选择作业目录或 result.json、report.json。",
        )
    if (root / "report.json").is_file():
        return inspect_report(root, target)
    return dict(runs=[inspect(root, target)])


def pretty(answer):
    for r in answer["runs"]:
        label = "外部进程" if r["clock"] == "external" else "程序内部"
        print(f"{r['role']}　{r['id']}　{r['engine']} / {r['path']}　{label} {r['wall_s']:.4f} 秒")
        sig = r["diagnostics"]
        if sig["missing"] or sig["counts"]:
            print("  日志 " + message(sig))
        if sig["review"]:
            print("  成片需核对。先检查工作目录的日志和模拟或外部资源。")
        if "breakdown" not in r:
            print("  " + r["scope"])
            for k, t in r["stages"].items():
                print(f"  {k}  {t:.4f} 秒")
            continue
        b = r["breakdown"]
        print(
            f"  启动至进入脚本 {r['entry_s']:.4f} 秒，等候 {r['admission_s']:.4f} 秒，载入或建模 {r['open_or_build_s']:.4f} 秒，渲染与保存 {b['render_save_s']:.4f} 秒，其余 {r['other_s']:.4f} 秒。"
        )
        print(f"  要达到 {b['target']:g} 倍，整条路径只能用 {b['budget_s'] * 1000:.3f} 毫秒。")
        for kind, name in [("render_only", "只加快渲染与保存"), ("outside_only", "只加快其余部分")]:
            q = b[kind]
            upper = f"极限 {q['limit']:.3f} 倍" if q["limit"] is not None else "无有限上界"
            cost = (
                f"该段至少要加快 {q['minimum_speedup']:.2f} 倍"
                if q["target_possible"]
                else "单改这部分无法达到目标"
            )
            print("  " + name + "，" + upper + "，" + cost + "。")
    for p in answer.get("pairs", []):
        state = "报告记录像素相同" if p["same_pixels_in_report"] else "报告未证实像素相同"
        print(f"配对耗时倍率 {p['speed']:.4f}×，{state}。")
    if answer.get("pairs"):
        print(f"全部已计时进程合计 {answer['all_arm_seconds']:.3f} 秒，含额外参考和追加档。")
    print("上界假设其余时间完全固定。现有成片已复核文件散列，像素指标沿用原报告。")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="只读分析已有单帧作业或 CheckBlend 对照。不会启动渲染。"
    )
    parser.add_argument("path", type=Path)
    parser.add_argument("--target", type=float, default=100.0)
    parser.add_argument("--json", action="store_true")
    a = parser.parse_args(argv)
    try:
        result = explain(a.path, a.target)
        if a.json:
            print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=1))
        else:
            pretty(result)
    except (
        ValueError,
        OSError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
        IndexError,
    ) as exc:
        print("未能核对这份记录。", str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
