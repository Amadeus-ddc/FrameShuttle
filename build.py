# SPDX-License-Identifier: GPL-3.0-or-later
"""Build selected native targets with LLVM-MinGW. No downloads and no Blender process."""

from pathlib import Path
import argparse
import shutil
import subprocess
import sys
import tempfile
import hashlib

ROOT = Path(__file__).resolve().parent


def run(script, *args):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(ROOT / script), *map(str, args)],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    )
    if result.stdout:
        print(result.stdout.decode("utf8", "replace").rstrip(), flush=True)
    result.check_returncode()


def destination(name):
    dst = ROOT / name
    if dst.exists() or dst.is_symlink() or dst.resolve() != dst:
        raise FileExistsError(
            f"{dst} already exists or is redirected. Use a fresh source directory."
        )
    return dst


def build_cpu():
    dest = destination("general/bin")
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".build-") as scratch:
        local = Path(scratch)
        ready = local / "ready"
        ready.mkdir()
        for name in ("profile", "measure"):
            run("source/cpu/build_" + name + ".py", local / name)
            dll = local / name / (name + ".dll")
            digest = hashlib.sha256(dll.read_bytes()).hexdigest()
            (ready / (dll.name + ".sha256")).write_bytes((digest + "\n").encode("ascii"))
            dll.rename(ready / dll.name)
        ready.rename(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--launcher",
        action="store_true",
        help="Compile ParallelFirst.exe (default with no options)",
    )
    parser.add_argument(
        "--cpu",
        action="store_true",
        help="Compile the optional profile sweep and pixel comparison libraries",
    )
    parser.add_argument(
        "--stl",
        type=Path,
        metavar="ZLIB_SOURCE",
        help="Build the STL illustrator against your own local zlib 1.3.1 source tree",
    )
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize < 2**32:
        parser.error("The native targets require 64-bit Windows and Python.")
    launcher = args.launcher or not (args.cpu or args.stl)
    for tool in ["clang++"] + (["clang", "llvm-ar"] if args.stl else []):
        if not shutil.which(tool):
            parser.error("Add LLVM-MinGW to PATH. Missing tool: " + tool)
    if args.stl:
        zlib = args.stl.resolve(strict=True)
        if not (zlib / "zlib.h").is_file():
            parser.error("Pass the unpacked zlib source directory, not an archive.")
        destination("FacetFirst/build")
    if args.cpu:
        destination("general/bin")
    if launcher:
        exe = destination("ParallelFirst.exe")
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".build-") as scratch:
            target = Path(scratch) / exe.name
            run("ParallelSource/compile.py", target)
            target.rename(exe)
    if args.cpu:
        build_cpu()
    if args.stl:
        dest = destination("FacetFirst/build")
        with tempfile.TemporaryDirectory(dir=ROOT, prefix=".build-") as scratch:
            target = Path(scratch) / "stl"
            run("FacetFirst/direct/build_abi.py", zlib, target)
            delivery = Path(scratch) / "ready"
            delivery.mkdir()
            for name in (
                "FacetFirst.dll",
                "FacetFirst.py",
                "FacetArrays.py",
                "FacetPrint.exe",
                "StartOnce.exe",
            ):
                (target / name).rename(delivery / name)
            delivery.rename(dest)
    print("FrameShuttle build complete.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
