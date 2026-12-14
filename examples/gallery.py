# SPDX-License-Identifier: GPL-3.0-or-later
"""Rebuild the three README images from equations in Forms.py, with no Blender or GPU."""

from pathlib import Path
import argparse
import subprocess
from tempfile import TemporaryDirectory

import Forms

ROOT = Path(__file__).resolve().parents[1]

ANGLES = {
    "knot": ["--azimuth", "16", "--elevation", "62", "--margin", "0.08"],
    "spiral": [
        "--azimuth",
        "66",
        "--elevation",
        "35",
        "--shadow",
        "253451",
        "--mid",
        "C25D45",
        "--light",
        "FAD48D",
        "--paper",
        "F6EFDE",
    ],
    "ridges": [
        "--azimuth",
        "35",
        "--elevation",
        "34",
        "--shadow",
        "16283C",
        "--mid",
        "4877A6",
        "--light",
        "F6DD9F",
        "--paper",
        "EDF1F2",
    ],
}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path, help="New folder for the three PNGs")
    args = cli.parse_args()
    exe = ROOT / "FacetFirst/build/FacetPrint.exe"
    if not exe.is_file():
        cli.error("Build the STL tool first with python build.py --stl <zlib-source>")
    dest = args.out.resolve()
    dest.mkdir(exist_ok=False)
    with TemporaryDirectory(prefix="shape-") as td:
        for name, flags in ANGLES.items():
            stl = Path(td).resolve() / (name + ".stl")
            Forms.export(stl, *Forms.SHAPES[name]())
            image = dest / (name + ".png")
            subprocess.run(
                [
                    str(exe),
                    str(stl),
                    "--area",
                    "--size",
                    "512",
                    "384",
                    "--threads",
                    "1",
                    *flags,
                    "--out",
                    str(image),
                ],
                check=True,
            )
            original = ROOT / "docs" / image.name
            print(
                image.name,
                "matches bundled PNG"
                if image.read_bytes() == original.read_bytes()
                else "bytes differ, check compiler and dependency versions",
            )


if __name__ == "__main__":
    main()
