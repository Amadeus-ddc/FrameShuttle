# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional on-machine setup. No scene is opened and nothing is installed into Blender."""

from pathlib import Path
import sys
import json
import argparse

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "general"))
import host
import bootcache


def main():
    p = argparse.ArgumentParser(description="本机启动加速。")
    p.add_argument("--refresh", action="store_true", help="重新编译本机原厂启动脚本")
    p.add_argument("--status", action="store_true", help="只核实状态")
    args = p.parse_args()
    if args.status and (args.refresh):
        p.error("只读检查不接受写入选项。")
    with host.guard.exclusive():
        host.paused()
        app = host.exe()
        if not args.status and (args.refresh or not bootcache.select(app)):
            print(json.dumps(bootcache.install(app), indent=2, ensure_ascii=False))
        usable = bool(bootcache.select(app))
        print("启动脚本预编译", "就绪" if usable else "未启用，可正常启动")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)
