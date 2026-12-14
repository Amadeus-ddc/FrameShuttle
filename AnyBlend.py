# SPDX-License-Identifier: GPL-3.0-or-later
"""Open an arbitrary .blend in an isolated worker."""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
import argparse

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "general"))
import host


def choose():
    import tkinter as tk
    from tkinter import filedialog

    window = tk.Tk()
    window.withdraw()
    try:
        return filedialog.askopenfilename(
            title="选择一个可信的 .blend 工程", filetypes=[("Blender 工程", "*.blend")]
        )
    finally:
        window.destroy()


def run():
    p = argparse.ArgumentParser(description="通用 Blender 工程入口。只读原文件，输出到新目录。")
    p.add_argument("source", nargs="?", help="工程文件的完整路径，省略时弹出文件选择框")
    p.add_argument("--frames", default="current", help="默认当前帧，可选 1、1-10、1-10x2、all")
    p.add_argument(
        "--backend",
        choices=["auto", "optix", "source", "inspect"],
        default="source",
        help="默认保留 CPU 或 GPU 选择。auto 可调整渲染资源。",
    )
    p.add_argument("--out", default=root / "general-jobs")
    p.add_argument("--no-startup-cache", action="store_true", help="关闭本地 Blender 脚本预编译")
    p.add_argument(
        "--quality",
        choices=("source", "auto", "balanced", "fine", "final", "reference"),
        default="source",
        help="source 保留原采样。auto 在兼容时选平衡档。fine、final、reference 为 2、3、8 倍上限。",
    )
    p.add_argument(
        "--tiles",
        choices=("auto", "source", "whole"),
        default="auto",
        help="auto 后端的分块策略。体积项目默认沿用工程分块，whole 在显存足够时尝试整帧。",
    )
    p.add_argument("--seed", type=int, help="明确覆盖 Cycles 初始种子，用于独立质量验证")
    p.add_argument("--threads", type=int, default=0, help="Blender CPU 线程上限，默认自动")
    p.add_argument(
        "--no-persistent-data", action="store_true", help="关闭跨帧常驻数据，降低内存峰值"
    )
    p.set_defaults(memory="normal")
    p.add_argument(
        "--strict-assets", action="store_true", help="有丢失或无法自动核实的静态依赖时停止。"
    )
    p.add_argument("--strict", action="store_true", help="另有任何 Blender 窗口时退出")
    a = p.parse_args()
    try:
        src = a.source or choose()
        if not src:
            return 0
        host.launch(
            src,
            a.out,
            a.frames,
            a.backend,
            a.strict,
            a.threads,
            not a.no_startup_cache,
            a.quality,
            a.seed,
            a.tiles,
            a.no_persistent_data,
            memory=a.memory,
            strict_assets=a.strict_assets,
        )
    except (host.guard.Busy, KeyboardInterrupt) as e:
        print("已让出工作站。", e, file=sys.stderr)
        return 2
    except Exception as e:
        print("任务未交付。", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
