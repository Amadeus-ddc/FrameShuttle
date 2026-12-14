# SPDX-License-Identifier: GPL-3.0-or-later
"""A local stop flag. No process lookup, no project access, no automatic restart."""

import sys
import argparse
from pathlib import Path


def change(home, mode):
    p = home / "PAUSE"
    if p.resolve() != p or p.is_symlink():
        raise ValueError("暂停标记被重定向。")
    if p.exists() and (not p.is_file() or p.stat().st_size):
        raise ValueError("请检查同名的非空文件或目录。")
    if mode == "pause":
        p.touch(exist_ok=True)
    elif mode == "resume":
        p.unlink(missing_ok=True)
    elif mode != "status":
        raise ValueError(mode)
    return p.exists()


if __name__ == "__main__":
    q = argparse.ArgumentParser(description="仅改变本目录内的暂停标记。")
    q.add_argument("action", choices=("pause", "resume", "status"))
    try:
        flag = change(Path(__file__).resolve().parent, q.parse_args().action)
        print("已请求暂停本套工具。" if flag else "本目录允许启动新作业。不会自动重启。")
    except (ValueError, OSError) as e:
        print("标记未改变。", e, file=sys.stderr)
        sys.exit(1)
