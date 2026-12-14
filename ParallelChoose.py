# SPDX-License-Identifier: GPL-3.0-or-later
"""The optional interactive picker is opened only when the user double-clicks a button."""

import sys
import subprocess as sp
from pathlib import Path

root = Path(__file__).resolve().parent


def command(path, mode):
    selected = Path(path).absolute()
    if not selected.is_file() or selected.suffix.lower() != ".blend":
        raise ValueError("请选择 .blend 文件。")
    if mode not in ([], ["--source-device"]):
        raise ValueError("设备选项不支持。")
    return [root / "ParallelFirst.exe", selected, *mode]


def main(argv):
    if argv not in ([], ["--source-device"]):
        return 2
    if (root / "PAUSE").exists():
        print("FrameShuttle 已暂停。")
        return 2
    import tkinter as tk
    from tkinter import filedialog

    win = tk.Tk()
    win.withdraw()
    try:
        path = filedialog.askopenfilename(
            title="选择可信的本地工程", filetypes=[("Blender 工程", "*.blend")]
        )
    finally:
        win.destroy()
    if not path:
        return 0
    return sp.call(command(path, argv), cwd=root)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError) as exc:
        print("启动失败。", exc, file=sys.stderr)
        sys.exit(1)
