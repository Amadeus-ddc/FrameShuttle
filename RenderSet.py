# SPDX-License-Identifier: GPL-3.0-or-later
"""A single explicitly bounded session for a series of trusted .blend inputs."""

import sys
import argparse

sys.dont_write_bytecode = True
from AnyBlend import root, host


def choose_many():
    import tkinter as tk
    from tkinter import filedialog

    window = tk.Tk()
    window.withdraw()
    try:
        return list(
            filedialog.askopenfilenames(
                title="选择一批可信的 Blender 工程", filetypes=[("Blender 工程", "*.blend")]
            )
        )
    finally:
        window.destroy()


def main():
    p = argparse.ArgumentParser(
        description="每个工程重新载入，共用一次后台进程。仅在当前清单期间保留进程。"
    )
    p.add_argument("files", nargs="*", help="按此顺序逐个处理的 .blend 文件")
    p.add_argument("--out", default=root / "set-jobs")
    p.add_argument(
        "--frames", default="current", help="每个工程独立解析。可用 current、all、帧号或范围。"
    )
    p.add_argument("--backend", choices=("auto", "optix", "source", "inspect"), default="source")
    p.add_argument(
        "--quality", choices=("source", "auto", "balanced", "fine", "final"), default="source"
    )
    p.set_defaults(memory="normal")
    p.add_argument(
        "--stream",
        action="store_true",
        help="并行核对后续输入和已完成的主图。每份完成后输出 ITEM_VERIFIED，结束时再复核。",
    )
    p.add_argument("--strict", action="store_true")
    p.add_argument("--strict-assets", action="store_true")
    p.add_argument("--no-startup-cache", action="store_true")
    p.add_argument("--threads", type=int, default=0)
    a = p.parse_args()
    try:
        files = a.files or choose_many()
        if not files:
            return 0
        dest = host.launch(
            files[0],
            a.out,
            a.frames,
            a.backend,
            a.strict,
            a.threads,
            not a.no_startup_cache,
            a.quality,
            memory=a.memory,
            strict_assets=a.strict_assets,
            batch_files=files,
            stream=a.stream,
        )
        result = host.read(dest / "result.json")
        print(
            "SET_READY",
            result["verified_count"],
            dest / "output",
            round(result["elapsed_s"], 3),
            "s",
        )
        print("按清单核对各工程和路径", dest / "result.json")
    except (host.guard.Busy, KeyboardInterrupt) as e:
        print("已中断。", e, file=sys.stderr)
        return 2
    except Exception as e:
        print("整批未交付。", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
