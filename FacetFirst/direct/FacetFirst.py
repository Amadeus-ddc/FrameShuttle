# SPDX-License-Identifier: GPL-3.0-or-later
"""STL to a new PNG in an existing host. No Blender or NumPy import.
Use only with trusted inputs, a verified build, and calibrated time budgets.
"""

import ctypes as c
import hashlib
import sys
import time
from pathlib import Path

CODE = "@abi_sha@"


class Receipt(c.Structure):
    _fields_ = (
        [(k, c.c_uint64) for k in ("triangles", "raster", "png_bytes")]
        + [(k, c.c_uint32) for k in ("width", "height", "channels", "grid", "workers", "binary")]
        + [
            (k, c.c_double)
            for k in ("load", "project", "visibility", "compress", "publish", "total")
        ]
        + [("sha256", c.c_char * 65), ("error", c.c_char * 223)]
    )


def _file(x, extension):
    p = Path(x).absolute()
    if (
        p.suffix.lower() != extension
        or str(p).find("\x00") >= 0
        or not (p.drive and len(p.drive) == 2 and p.drive[1] == ":")
        or ":" in str(p)[2:]
        or p.resolve() != p
    ):
        raise ValueError("Use a plain local " + extension + " path")
    return p


class Renderer:
    def __init__(self):
        if sys.platform != "win32" or c.sizeof(c.c_void_p) != 8 or c.sizeof(Receipt) != 384:
            raise RuntimeError("Windows x64 required")
        p = Path(__file__).resolve().with_suffix(".dll")
        if (
            p.resolve() != p
            or not p.is_file()
            or hashlib.sha256(p.read_bytes()).hexdigest() != CODE
        ):
            raise RuntimeError("The expected verified FacetFirst.dll is not available")
        self.lib = c.WinDLL(str(p), winmode=0x900)
        self.call = self.lib.FacetFirst1
        self.call.argtypes = (c.c_int, c.POINTER(c.c_wchar_p), c.POINTER(Receipt), c.c_size_t)
        self.call.restype = c.c_int

    def draw(self, src, dst, *flags):
        start = time.perf_counter_ns()
        p = _file(src, ".stl")
        f = _file(dst, ".png")
        if not p.is_file() or f.exists() or not f.parent.is_dir():
            raise ValueError("Expected an existing STL and new PNG")
        keys = tuple(map(str, flags)) if flags else ("--area",)
        if "--out" in keys or any(not k or "\0" in k for k in keys):
            raise ValueError("Unexpected option")
        args = ["FacetFirst", str(p), "--out", str(f), *keys]
        array = (c.c_wchar_p * len(args))(*args)
        out = Receipt()
        result = self.call(len(args), array, c.byref(out), c.sizeof(out))
        if result:
            raise ValueError(out.error.decode("utf8", "replace") or "Invalid ABI")
        data = {k: getattr(out, k) for k, _ in out._fields_ if k not in ("error", "sha256")}
        # The library already reads back every byte before the final rename.
        data["sha256"] = out.sha256.decode("ascii")
        if len(data["sha256"]) != 64 or f.stat().st_size != data["png_bytes"]:
            raise OSError("PNG receipt mismatch")
        data["api_ms"] = (time.perf_counter_ns() - start) / 1.0e6
        return data


def render(src, dst, *flags):
    """Create, verify, load, draw and return a receipt. All times in ms."""
    start = time.perf_counter_ns()
    out = Renderer().draw(src, dst, *flags)
    out["call_ms"] = (time.perf_counter_ns() - start) / 1.0e6
    return out


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("python FacetFirst.py source.stl new.png [--area | --aa 8] [other flags]")
    import json

    print(json.dumps(render(*sys.argv[1:])))
