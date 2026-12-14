# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile a local command-line launcher with LLVM-MinGW clang++ on Windows."""

import sys
import subprocess as sp
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(dst):
    out = Path(dst).absolute()
    if out.exists() or out.resolve() != out or not out.parent.is_dir():
        raise FileExistsError(out)
    r = sp.run(
        [
            "clang++",
            "-O2",
            "-std=c++17",
            "-DNDEBUG",
            "-Wall",
            "-Wextra",
            "-Wno-missing-field-initializers",
            "-static",
            "-municode",
            "-Wl,--no-insert-timestamp",
            "-Wl,--strip-all",
            str(HERE / "ParallelFirst.cpp"),
            "-lbcrypt",
            "-lpsapi",
            "-luser32",
            "-o",
            str(out),
        ],
        cwd=HERE,
        stdout=sp.PIPE,
        stderr=sp.STDOUT,
        creationflags=sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS,
    )
    if r.stdout:
        print(r.stdout.decode("utf8", "replace"))
    r.check_returncode()
    print(out.name, out.stat().st_size, hashlib.sha256(out.read_bytes()).hexdigest(), flush=True)


if __name__ == "__main__":
    build(sys.argv[1])
