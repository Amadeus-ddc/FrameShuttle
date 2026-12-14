# SPDX-License-Identifier: GPL-3.0-or-later
"""One process, from a trusted Python scene builder to the first finished frame."""

from pathlib import Path
import argparse
import sys
import json

sys.dont_write_bytecode = True
from AnyBlend import host, root


def run():
    p = argparse.ArgumentParser(
        description="运行自己编写的可信 Python 构建函数。脚本具备本机 Python 的全部权限。"
    )
    p.add_argument("builder", help="Python 文件，定义 build(bpy, batch, options)")
    p.add_argument("--options", type=Path, help="可选的 UTF-8 JSON 字典文件")
    p.add_argument("--frames", default="current")
    p.add_argument("--out", default=root / "builds")
    p.add_argument("--backend", choices=["auto", "optix", "source"], default="source")
    p.add_argument(
        "--quality",
        choices=["source", "auto", "balanced", "fine", "final", "reference"],
        default="source",
    )
    p.add_argument("--seed", type=int, help="覆盖 Cycles 的采样种子，用于独立参考图。")
    p.add_argument("--threads", type=int, default=0)
    p.add_argument("--save-model", action="store_true", help="同时导出可编辑的 model.blend")
    p.add_argument("--model-only", action="store_true", help="只生成 model.blend，不渲染")
    p.set_defaults(memory="normal")
    p.add_argument(
        "--strict-assets", action="store_true", help="有丢失或无法自动核实的静态依赖时停止。"
    )
    p.add_argument("--strict", action="store_true")
    p.add_argument("--no-startup-cache", action="store_true")
    p.add_argument("--no-persistent-data", action="store_true")
    args = p.parse_args()
    try:
        opts = {}
        if args.options:
            if args.options.stat().st_size > 1024**2:
                raise ValueError("配置过大，请在构建器中按路径读取大型原始数据。")
            opts = json.loads(args.options.read_text("utf-8-sig"))
            if type(opts) != dict:
                raise ValueError("配置必须是 JSON 对象。")
        if args.model_only and (args.quality != "source" or args.seed is not None):
            raise ValueError("仅建模时请在构建器中指定原始渲染参数。")
        result = host.launch(
            args.builder,
            args.out,
            args.frames,
            "inspect" if args.model_only else args.backend,
            args.strict,
            args.threads,
            not args.no_startup_cache,
            args.quality,
            seed=args.seed,
            no_persistent_data=args.no_persistent_data,
            builder=dict(save=args.save_model or args.model_only, options=opts),
            memory=args.memory,
            strict_assets=args.strict_assets,
        )
        if args.model_only:
            print("MODEL_READY", result / "model.blend")
    except (host.guard.Busy, KeyboardInterrupt) as e:
        print("已中断。", e, file=sys.stderr)
        return 2
    except Exception as e:
        print("未交付。", e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run())
