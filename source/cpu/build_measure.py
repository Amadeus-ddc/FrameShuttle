# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild the optional Windows CPU comparison library in a new directory."""

import sys
import hashlib
import subprocess as sp
from pathlib import Path


def build(out):
    src = Path(__file__).resolve().parent / "measure_pixels.cpp"
    target = Path(out).absolute()
    if target.resolve() != target or target.exists():
        raise ValueError("provide a new local directory")
    target.mkdir(parents=True)
    binary = target / "measure.dll"
    cmd = [
        "clang++",
        "-std=c++17",
        "-O3",
        "-ffp-contract=off",
        "-fno-ident",
        "-static",
        "-shared",
        "-Wl,--no-insert-timestamp",
        "-Wl,-s",
        "-Wall",
        "-Wextra",
        "-Werror",
        str(src),
        "-o",
        str(binary),
    ]
    sp.run(
        cmd,
        cwd=target,
        check=True,
        creationflags=sp.BELOW_NORMAL_PRIORITY_CLASS | sp.CREATE_NO_WINDOW,
    )
    h = hashlib.sha256(binary.read_bytes()).hexdigest()
    print("measure.dll", h, binary.stat().st_size)
    return h


if __name__ == "__main__":
    build(sys.argv[1])
