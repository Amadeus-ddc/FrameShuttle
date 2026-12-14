# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only comparison of four independently captured results per new project."""

from __future__ import annotations
import statistics as stats
import sys
import json
import math
from pathlib import Path


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def positive(x):
    return type(x) in (int, float) and x > 0 and math.isfinite(x)


def difference(a, x, b, y):
    from FirstBenchmark import agreement

    q = agreement(a, x, b, y)
    flag = q["max_color"] == q["max_alpha"] == 0
    return dict(q, pixels=flag)


def metrics(a):
    return {
        k: a.get(k)
        for k in (
            "job",
            "sha256",
            "wall_s",
            "view_s",
            "ready_s",
            "render_s",
            "monitored_Wh",
            "setup_s",
            "entry_s",
            "open_s",
            "gate_wait_s",
        )
    }


def pairup(name, key, four):
    # The renderer and sensor readings are frozen before opening any of the images.
    first = four["native", 0][0]
    trials = []
    for i in (0, 1):
        a, x = four["native", i]
        b, y = four["parallel", i]
        trials.append(
            dict(native=metrics(a), parallel=metrics(b), comparison=difference(a, x, b, y))
        )
    repeats = {}
    for side in ("native", "parallel"):
        a, x = four[side, 0]
        b, y = four[side, 1]
        repeats[side] = difference(a, x, b, y)
    return dict(
        key=key,
        name=name,
        source=first["source"],
        frame=first["frame"],
        engine=first["engine"],
        processor=first["processor"],
        size=first["settings"]["dimensions"],
        channels=first["settings"]["channels"],
        depth=first["settings"]["depth"],
        samples=first["settings"]["samples"],
        trials=trials,
        repeats=repeats,
    )


def validate(item):
    check(len(item["trials"]) == 2, "每份工程须包含两轮结果。")
    jobs = set()
    for v in item["trials"]:
        for side in ("native", "parallel"):
            d = v[side]
            check(
                positive(d["view_s"])
                and positive(d["ready_s"])
                and positive(d["wall_s"])
                and d["view_s"] <= d["ready_s"] <= d["wall_s"],
                "时间不完整或次序错误。",
            )
            check(positive(d["render_s"]) and d["render_s"] <= d["view_s"], "渲染时间异常。")
            check(d["monitored_Wh"] is None or positive(d["monitored_Wh"]), "缺失能耗不得改填零。")
            check(d["job"] not in jobs, "重复的作业。")
            jobs.add(d["job"])
    for c in [v["comparison"] for v in item["trials"]] + list(item["repeats"].values()):
        check(
            c["pixels"] == (c["max_color"] == c["max_alpha"] == 0)
            and c["exact"] == (c["pixels"] and c["metadata"]),
            "图像标签有误。",
        )
    return jobs


def brief(item):
    t = item["trials"]

    def total(side, k):
        return sum(q[side][k] for q in t)

    def win(k, ratio=1.0):
        return all(q["parallel"][k] < q["native"][k] * ratio for q in t)

    measured = all(q[arm]["monitored_Wh"] is not None for q in t for arm in ("native", "parallel"))
    strict = all(q["comparison"]["exact"] for q in t)
    faster = win("wall_s")
    return dict(
        native=total("native", "wall_s"),
        parallel=total("parallel", "wall_s"),
        speed=total("native", "wall_s") / total("parallel", "wall_s"),
        min_saving=min(1 - q["parallel"]["wall_s"] / q["native"]["wall_s"] for q in t),
        earlier=win("view_s"),
        ready=win("ready_s"),
        faster=faster,
        pixels=all(q["comparison"]["pixels"] for q in t),
        strict=strict,
        strict_faster=bool(strict and faster),
        native_repeat=item["repeats"]["native"]["pixels"],
        parallel_repeat=item["repeats"]["parallel"]["pixels"],
        metered=measured,
        lower=win("monitored_Wh") if measured else None,
        simultaneous=bool(strict and faster and measured and win("monitored_Wh")),
        energy_unknown=bool(strict and faster and not measured),
    )


def aggregate(items):
    check(bool(items), "没有完整工程。")
    jobs = set()
    keys = set()
    sources = set()
    short = []
    for row in items:
        check(row["key"] not in keys and row["source"] not in sources, "请勿重复统计相同输入。")
        keys.add(row["key"])
        sources.add(row["source"])
        run = validate(row)
        check(not jobs & run, "作业被重复引用。")
        jobs.update(run)
        short.append(brief(row))
    data = [j for item in items for j in item["trials"]]
    involved = [
        j for j in data if all(j[a]["monitored_Wh"] is not None for a in ("native", "parallel"))
    ]
    result = dict(
        n=len(items),
        starts=len(jobs),
        paired=len(data),
        energy_pairs=len(involved),
        wins=sum(j["native"]["wall_s"] > j["parallel"]["wall_s"] for j in data),
        exact_pairs=sum(j["comparison"]["exact"] for j in data),
        median_seconds=stats.median(j["native"]["wall_s"] - j["parallel"]["wall_s"] for j in data),
        at_least_5=sum(x["min_saving"] >= 0.05 for x in short),
        at_least_10=sum(x["min_saving"] >= 0.10 for x in short),
        strict_5=sum(x["min_saving"] >= 0.05 and x["strict"] for x in short),
        strict_100x=sum(x["min_saving"] >= 0.99 and x["strict"] for x in short),
        most_saved_both=max(x["min_saving"] for x in short),
    )
    for flag in (
        "earlier",
        "ready",
        "faster",
        "pixels",
        "strict",
        "strict_faster",
        "native_repeat",
        "parallel_repeat",
        "metered",
        "lower",
        "simultaneous",
        "energy_unknown",
    ):
        result[flag] = sum(x[flag] is True for x in short)
    for field in (
        "wall_s",
        "view_s",
        "ready_s",
        "render_s",
        "setup_s",
        "entry_s",
        "open_s",
        "monitored_Wh",
    ):
        rows = involved if field == "monitored_Wh" else data
        if not rows or any(r[s][field] is None for r in rows for s in ("native", "parallel")):
            continue
        a, b = [sum(v[side][field] for v in rows) for side in ("native", "parallel")]
        if min(a, b) > 0:
            result[field] = dict(native=a, parallel=b, speed=a / b, saving=1 - b / a)
    a, b = result["wall_s"]["native"], result["wall_s"]["parallel"]
    result["outside_render"] = {
        s: result["wall_s"][s] - result["render_s"][s] for s in ("native", "parallel")
    }
    if len(items) > 1:
        ratios = [(a - q["native"]) / (b - q["parallel"]) for q in short]
        result["exclude_one_speed"] = [min(ratios), max(ratios)]
    return result


def display(d):
    print(
        "工程",
        d["n"],
        "全程两轮均更快",
        d["faster"],
        "两轮严格一致",
        d["strict"],
        "同时更快且一致",
        d["strict_faster"],
    )
    for k, title in [("view_s", "查看"), ("ready_s", "终检"), ("wall_s", "退出")]:
        m = d[k]
        print(
            title,
            "%.4f → %.4f 秒，耗时变化 %+.2f%%，原耗时为 %.3f 倍"
            % (m["native"], m["parallel"], -100 * m["saving"], m["speed"]),
        )
    print("两轮均减少至少 5%% 且严格一致 %d 份。" % d["strict_5"])


def review(p):
    doc = json.loads(p.read_text("utf8"))
    d = aggregate(doc["items"])
    check(doc["summary"] == d, "结果与明细不一致。")
    display(d)


if __name__ == "__main__":
    for n in sys.argv[1:]:
        review(Path(n))
