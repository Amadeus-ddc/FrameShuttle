# SPDX-License-Identifier: GPL-3.0-or-later
"""Full-resolution 8-bit RGBA metrics. Inputs are the original decoded bytes.
Other depths and small images retain the NumPy path in pixelcheck.py.
"""

from pathlib import Path
from functools import lru_cache
import sys
import hashlib
import math
import os
import numpy as np


@lru_cache(maxsize=1)
def load():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        return None
    import ctypes as c

    file = Path(__file__).resolve().parent / "bin/measure.dll"
    if not file.exists():
        return None
    if file.resolve() != file or not file.is_file() or not (0 < file.stat().st_size <= 1024**2):
        raise ValueError("像素比较库路径异常。")
    # A build receipt catches later corruption. It is not a publisher signature.
    receipt = file.with_suffix(".dll.sha256")
    if receipt.resolve() != receipt or receipt.stat().st_size > 67:
        raise ValueError("Invalid local build receipt")
    if hashlib.sha256(file.read_bytes()).hexdigest() != receipt.read_text("ascii").strip():
        raise ValueError("像素比较库内容已变更，请先核对安装文件。")
    f = c.CDLL(str(file), winmode=0x00000800).measure8
    f.restype = c.c_int
    f.argtypes = [c.c_void_p] * 2 + [c.c_int] * 3 + [c.c_void_p] * 4 + [c.c_int]
    return f


def compute(x, y, workers=None):
    if x.shape != y.shape or x.dtype != y.dtype or x.dtype != np.uint8:
        return None
    if x.ndim != 3 or x.shape[2] != 4:
        return None
    # NumPy changes its reduction order for transposed and strided arrays.
    if not (x.flags.c_contiguous and y.flags.c_contiguous):
        return None
    height, width, _ = x.shape
    w, h = int(width), int(height)
    pixels = w * h
    if not (16 <= w <= 65536 and 8 <= h <= 65536 and pixels <= 33554432):
        return None
    if workers is None:
        workers = min(12, max(1, (os.cpu_count() or 2) // 2), max(1, (pixels + 196607) // 196608))
    f = load()
    if f is None:
        return None
    a = x
    b = y
    hist = np.empty(256, dtype=np.int64)
    stats = np.empty(13, dtype=np.int64)
    count = (h // 8) * (w // 8)
    values = np.empty(count, dtype=np.float64)
    low = np.empty_like(values)
    status = f(
        a.ctypes.data,
        b.ctypes.data,
        w,
        h,
        workers,
        hist.ctypes.data,
        stats.ctypes.data,
        values.ctypes.data,
        low.ctypes.data,
        count,
    )
    if status:
        raise ValueError("像素比较参数不匹配。")
    alpha, changed, amax, exact, over, x0, y0, x1, y1, worst, loc, edges, nedges = stats.tolist()
    den = pixels * 3
    if hist.sum() != den or not (0 <= loc < den and 0 <= worst <= 255):
        raise RuntimeError("像素比较计数无效。")
    bins = np.arange(256, dtype=np.int64)
    mse = float(hist @ (bins * bins) / den)
    offset, channel = divmod(loc, 3)
    ypos, xpos = divmod(offset, w)
    return dict(
        dimensions=f"{w}x{h}",
        identical_pixels=exact / pixels,
        mse=mse,
        mae=float(hist @ bins / den),
        ssim=float(np.mean(values)),
        alpha_mse=alpha / pixels,
        ssim_p01=float(np.percentile(values, 1)),
        psnr=10 * math.log10(255 * 255 / mse) if mse > 0 else None,
        diff999=int(hist.cumsum().searchsorted(0.999 * den)),
        maximum=worst,
        over8=float(hist[9:].sum() / den),
        edge_mse=edges / nedges if nedges else 0.0,
        mse8=float(low.mean()),
        alpha_maximum=amax,
        alpha_changed=float(1.0 - (pixels - changed) / pixels),
        bits=8,
        max_change_8bit=float(worst),
        over1=float(hist[2:].sum() / den),
        count_over8=int(hist[9:].sum()),
        ssim_window=8,
        pixels_over8=over,
        over8_bounds=(x0, y0, x1, y1) if over else None,
        max_xy_channel=[xpos, ypos, channel] if worst else None,
    )
