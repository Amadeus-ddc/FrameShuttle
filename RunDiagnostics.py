# SPDX-License-Identifier: GPL-3.0-or-later
"""Classify diagnostic messages in private AnyBlend job directories without loading Blender."""

from __future__ import annotations
from pathlib import Path
from collections import Counter
import sys
import json
import hashlib
import argparse
import re

PATTERNS = [
    (
        "simulation",
        r'failed to add relation "point cache"|error in point cache relation|point cache.*(?:failed|invalid|missing)|(?:missing|invalid|failed to load).{0,60}\b(?:cache|bake)\b',
    ),
    (
        "asset",
        r"missing (?:image|texture|file|font|library|data.?block)|(?:failed|unable) to (?:open|load|read) (?:file|image|library|texture|font)|image .{0,140} (?:not found|unavailable)|(?:library|linked data|texture|external file) .{0,150} (?:missing|not found)",
    ),
    (
        "graph",
        r"dependency cycle detected|dependency graph cycle|detected \d+ dependency cycles|failed to add relation|invalid driver|error in relation",
    ),
    (
        "shader",
        r"llvm error:|shader compilation failed|error compiling shader|failed to compile (?:kernel|shader)|compilation error:|out of (?:device |gpu |video )?memory",
    ),
    ("conversion", r"WARNING Region type \d+ missing|blend\.doversion\s*\| WARNING"),
    ("exit_memory", r"error: not freed memory blocks:"),
    ("other", r"\b(?:warning|error|failed)\b"),
]
MATCH = [(key, re.compile(p, re.I)) for key, p in PATTERNS]
RISK = {"simulation", "asset", "graph", "shader"}
TERMS = dict(
    simulation="模拟或点缓存",
    asset="外部资源",
    graph="依赖关系或驱动表达式",
    shader="编译或显存",
    conversion="版本转换",
    exit_memory="退出时仍有内存块",
    other="其他提示",
)


def analyze_line(line):
    if line.startswith(("GENERAL ", "ITEM_VERIFIED ", "SET_READY ")):
        return
    for name, pattern in MATCH:
        if pattern.search(line):
            return name


def diagnostics(folder):
    """No output names or source paths are returned. A clean log is not a quality verdict."""
    tags = Counter()
    logs = []
    for p in sorted(folder.glob("*.log")):
        if p.resolve() != p or not p.is_file() or p.stat().st_size > 128 * 1024**2:
            raise ValueError("无法安全读取作业日志。")
        sha = hashlib.sha256()
        with p.open("rb") as f:
            for raw in f:
                sha.update(raw)
                kind = analyze_line(raw.decode("utf-8", "replace").strip()[:4096])
                if kind:
                    tags[kind] += 1
        logs.append(sha.hexdigest())
    return dict(counts=dict(tags), logs=logs, review=sorted(set(tags) & RISK), missing=not logs)


def message(sig):
    if sig["missing"]:
        return "没有可核对的阶段日志。"
    return (
        "，".join(TERMS[k] + " " + str(n) + " 行" for k, n in sig["counts"].items())
        or "未发现所查提示。"
    )


def main():
    a = argparse.ArgumentParser(
        description="在一个单帧作业目录内，检查后台 Blender 日志中会影响成片的提示。"
    )
    a.add_argument("job", type=Path)
    a.add_argument("--json", action="store_true")
    args = a.parse_args()
    try:
        home = args.job.absolute()
        if home.is_file() and home.name in ("job.json", "result.json"):
            home = home.parent
        if home.resolve() != home or not home.is_dir() or not (home / "job.json").is_file():
            raise ValueError("请指定单帧任务目录。")
        result = diagnostics(home)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(message(result))
            if result["review"]:
                print("请核对日志和场景，尤其是模拟缓存、外部资源以及材质编译。")
            print("检查限于已知日志文本。即使没有警告，也要检查实际成片和依赖。")
        return 2 if result["review"] or result["missing"] else 0
    except (ValueError, OSError) as e:
        print("未能核对记录。", e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
