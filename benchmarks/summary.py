# SPDX-License-Identifier: GPL-3.0-or-later
"""Recompute the historical tables from numerical exports or summarize a new modeling run."""

from __future__ import annotations
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from math import isfinite

HERE = Path(__file__).resolve().parent
MAIN = ("small", "large", "new")
COUNTS = {"small": 24, "large": 22, "new": 23, "fresh": 12, "saved": 22}
METHODS = ("scalar", "legacy", "generic", "connected")


def require(test, what):
    if not test:
        raise ValueError(what)


def read(name):
    with (HERE / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def seconds(value):
    result = float(value)
    require(isfinite(result) and result > 0, "Invalid positive measurement")
    return result


def boolean(text):
    require(text in ("True", "False"), "Missing verdict")
    return text == "True"


def launch_summary(pairs):
    cases = defaultdict(dict)
    for p in pairs:
        key = p["case"]
        repeat = int(p["round"])
        require(repeat in (1, 2) and repeat not in cases[key], "Duplicate or unknown round")
        exact = boolean(p["pair_exact"])
        require(
            exact == (boolean(p["pair_metadata"]) and boolean(p["pair_pixels"])),
            "Comparison label mismatch",
        )
        for side in ("native", "parallel"):
            wall, view, ready, render = (
                seconds(p[side + "_" + n + "_s"]) for n in ("wall", "view", "ready", "render")
            )
            require(view <= ready <= wall and render <= wall, "Inconsistent timings")
        cases[key][repeat] = (seconds(p["parallel_wall_s"]) < seconds(p["native_wall_s"]), exact)
    require(len(pairs) == 2 * len(cases) and len(cases) > 0, "Incomplete comparison")
    results = [tuple(all(x) for x in zip(*record.values())) for record in cases.values()]
    out = dict(
        cases=len(cases),
        starts=len(pairs) * 2,
        faster=sum(r[0] for r in results),
        strict=sum(r[1] for r in results),
        both=sum(all(r) for r in results),
    )
    out["median_saved_s"] = median(
        float(r["native_wall_s"]) - float(r["parallel_wall_s"]) for r in pairs
    )
    for metric in ("wall_s", "view_s", "ready_s", "render_s", "monitored_Wh"):
        left, right = ["native_" + metric, "parallel_" + metric]
        valid = [p for p in pairs if p[left] and p[right]]
        if metric != "monitored_Wh":
            require(len(valid) == len(pairs), "Timing is missing")
        if valid:
            a = sum(seconds(p[left]) for p in valid)
            b = sum(seconds(p[right]) for p in valid)
            out[metric] = dict(pairs=len(valid), native=a, parallel=b, saving=1 - b / a)
    return out


def models(rows):
    cases = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        method = row["mode"]
        trial = int(row["trial"])
        group = cases[row["name"]][method]
        require(method in METHODS and trial > 0 and trial not in group, "Invalid model trial")
        require(
            all(0 <= float(row[k]) <= 1e-6 for k in ("position_error", "uv_error")),
            "Geometry mismatch",
        )
        group[trial] = seconds(row["model_s"])
    require(cases, "No completed geometry measurements")
    for name, group in cases.items():
        require(set(group) == set(METHODS), "Missing method for " + name)
        trials = set(group["connected"])
        require(
            trials == set(range(1, len(trials) + 1))
            and all(set(g) == trials for g in group.values()),
            "Missing trial for " + name,
        )
    times = {key: sum(median(group[key].values()) for group in cases.values()) for key in METHODS}
    return dict(
        cases=len(cases),
        trials=len(rows),
        seconds=times,
        vs_scalar=times["scalar"] / times["connected"],
        vs_legacy=times["legacy"] / times["connected"],
    )


def illustration_passed(row):
    worse = []
    lower = ("mse", "edge_mse", "mse8", "alpha_mse")
    higher = ("ssim", "ssim_p01")
    for metric in lower + higher:
        original = float(row["blender_" + metric])
        drawing = float(row["illustrator_" + metric])
        require(isfinite(original) and isfinite(drawing), "Missing quality measurement")
        if drawing > original if metric in lower else drawing < original:
            worse.append(metric)
    require(
        worse == row["failed"].split() and boolean(row["passed"]) == (not worse),
        "Invalid quality verdict",
    )
    return not worse


def history():
    rows = read("launch")
    require(set(r["group"] for r in rows) == set(COUNTS), "Unexpected or missing test group")
    groups = {name: launch_summary([r for r in rows if r["group"] == name]) for name in COUNTS}
    require(all(groups[name]["cases"] == n for name, n in COUNTS.items()), "Incomplete group")
    primary = launch_summary([r for r in rows if r["group"] in MAIN])
    require(len({r["case"] for r in rows}) == primary["cases"], "Supplement has unidentified cases")
    parts = read("illustration")
    require(len({p["case"] for p in parts}) == len(parts) == 44, "Incomplete illustration data")
    require(
        all(boolean(p["passed"]) == (not p["failed"]) for p in parts), "Inconsistent pass label"
    )
    a = sum(seconds(p["blender_s"]) for p in parts)
    b = sum(seconds(p["illustrator_s"]) for p in parts)
    illustration = dict(
        parts=len(parts),
        blender_s=a,
        illustrator_s=b,
        speed=a / b,
        passed=sum(illustration_passed(p) for p in parts),
    )
    model = models(read("model"))
    require(model["trials"] == 112 and model["cases"] == 7, "Incomplete geometry data")
    return dict(
        primary=primary,
        groups=groups,
        total_starts=2 * len(rows),
        model=model,
        illustration=illustration,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--model-job", type=Path, help="Fresh BuildRender job folder, must have completed"
    )
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    if args.model_job:
        home = args.model_job
        job = json.loads((home / "result.json").read_text("utf-8"))
        require(job["status"] == "complete" and job["id"] == home.name, "Unfinished job")
        marker = "SURFACE_DONE "
        with (home / "blender.log").open(encoding="utf-8", errors="replace") as f:
            data = [json.loads(line[len(marker) :]) for line in f if line.startswith(marker)]
        print(json.dumps(models(data), indent=2))
        return
    data = history()
    if args.json:
        print(json.dumps(data, indent=2))
        return
    print("Historical measurements only. No Blender process started.")
    print("             cases  baseline   parallel    saved    faster & exact (both rounds)")
    for name, group in [("main", data["primary"]), *data["groups"].items()]:
        t = group["wall_s"]
        print(
            f"{name:12} {group['cases']:5} {t['native']:8.2f}s {t['parallel']:9.2f}s {t['saving']:8.2%}     {group['both']}/{group['cases']}"
        )
    print("Main includes small, large and new. Fresh and saved reuse projects.")
    model = data["model"]
    part = data["illustration"]
    print(
        f"Modeling    {model['vs_scalar']:.2f}x vs scalar, {model['vs_legacy']:.2f}x vs older array path"
    )
    print(
        f"STL         {part['speed']:.2f}x, {part['passed']}/{part['parts']} passed all six checks"
    )
    energy = data["primary"]["monitored_Wh"]
    print(
        f"Energy      {energy['saving']:.2%} less for CPU package plus dGPU on {energy['pairs']} measured pairs"
    )


if __name__ == "__main__":
    main()
