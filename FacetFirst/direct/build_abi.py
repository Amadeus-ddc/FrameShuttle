# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild the optional in-process STL renderer from the same headers."""

import subprocess as sp
import hashlib
import sys
from pathlib import Path


def build(zlib, output, sanitize=False):
    h = Path(__file__).resolve().parent
    z = Path(zlib).resolve(strict=True)
    src = h.parent / "src"
    if not (src / "stl.hpp").is_file() or not (z / "zlib.h").is_file():
        raise ValueError("Missing source directory")
    out = Path(output).absolute()
    if out.resolve() != out or out.exists():
        raise ValueError("Use a new, local build directory")
    out.mkdir(parents=True)

    def run(*args):
        sp.run(
            [str(s) for s in args],
            cwd=out,
            check=True,
            creationflags=sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS,
        )

    obj = "adler32 compress crc32 deflate trees zutil".split()
    run(
        "clang",
        "-O3",
        "-std=c11",
        "-fno-ident",
        "-ffunction-sections",
        "-c",
        *(z / (name + ".c") for name in obj),
    )
    run("llvm-ar", "rcsD", "pack.a", *(n + ".o" for n in obj))
    flags = [
        "-std=c++17",
        "-O3",
        "-ffp-contract=off",
        "-fno-ident",
        "-ffunction-sections",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-static",
        "-Wl,--no-insert-timestamp",
        "-Wl,--gc-sections",
        "-Wl,-s",
    ]
    if sanitize:
        flags += ["-fsanitize=undefined", "-fsanitize-trap=all"]
    out_file = out / "FacetFirst.dll"
    run(
        "clang++",
        *flags,
        "-shared",
        "-I" + str(z),
        "-I" + str(src),
        h / "first.cpp",
        h / "arrays.cpp",
        "pack.a",
        "-lbcrypt",
        "-o",
        out_file,
    )
    code = hashlib.sha256(out_file.read_bytes()).hexdigest()
    print(out_file.name, code, out_file.stat().st_size, flush=True)
    a = (h / "FacetArrays.py").read_text("utf8")
    assert a.count("@abi_sha@") == 1
    (out / "FacetArrays.py").write_text(a.replace("@abi_sha@", code), "utf8", newline="\n")
    if (h / "FacetFirst.py").is_file():
        s = (h / "FacetFirst.py").read_text("utf8")
        assert s.count("@abi_sha@") == 1
        (out / "FacetFirst.py").write_text(s.replace("@abi_sha@", code), "utf8", newline="\n")
    if (h / "main.cpp").exists():
        run(
            "clang++",
            *flags,
            "-municode",
            "-I" + str(z),
            "-I" + str(src),
            h / "main.cpp",
            "pack.a",
            "-lbcrypt",
            "-o",
            out / "FacetPrint.exe",
        )
    if (h / "client.cpp").exists():
        run(
            "clang++",
            *flags,
            "-municode",
            h / "client.cpp",
            "-lbcrypt",
            '-DFACET_CODE="' + code + '"',
            "-o",
            out / "StartOnce.exe",
        )


if __name__ == "__main__":
    build(sys.argv[1], sys.argv[2], "--sanitize" in sys.argv[3:])
