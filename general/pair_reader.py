# SPDX-License-Identifier: GPL-3.0-or-later
"""A bounded, per-comparison store for decoded frames in CheckBlend.
The caller verifies the original on disk before every lookup. No write or
cross-project state. File decode, raw-byte hashing and pixel metrics stay distinct.
"""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
from pixelcheck import decoded, metrics


def _rgba8(path):
    # Only overlap small PNG decodes. Large frames and ffmpeg jobs are serial.
    with Path(path).open("rb") as f:
        p = f.read(26)
    return (
        len(p) == 26
        and p[:8] == b"\x89PNG\r\n\x1a\n"
        and p[12:16] == b"IHDR"
        and p[24] == 8
        and p[25] in (2, 6)
        and 0 < int.from_bytes(p[16:20], "big") * int.from_bytes(p[20:24], "big") <= 16777216
    )


def _read(path):
    if Path(path).suffix.lower() == ".exr":
        from hdrcheck import decoded_exr

        pixels, mode = decoded_exr(path)
    else:
        pixels, mode = decoded(path)
    sig = hashlib.sha256(
        memoryview(pixels) if pixels.flags.c_contiguous else pixels.tobytes()
    ).hexdigest()
    return pixels, mode, sig


class CheckedPairs:
    def __init__(self, limit=112 * 1024**2):
        self.frames = OrderedDict()
        self.used = 0
        self.limit = int(limit)

    def clear(self):
        self.frames.clear()
        self.used = 0

    def compare(self, left, right, sig_left=None, sig_right=None):
        names = [left, right]
        keys = [
            (str(k), s) if s and self.limit > 0 else None
            for k, s in zip(names, (sig_left, sig_right))
        ]
        obj = [self.frames.get(k) for k in keys]
        if obj[0] is None and obj[1] is None and _rgba8(left) and _rgba8(right):
            with ThreadPoolExecutor(1, thread_name_prefix="VerifyPNG") as pool:
                remote = pool.submit(_read, right)
                obj[0] = _read(left)
                obj[1] = remote.result()
        for i, k in enumerate(keys):
            if obj[i] is None:
                obj[i] = _read(names[i])
            if k is not None:
                size = obj[i][0].nbytes
                if k in self.frames:
                    self.frames.move_to_end(k)
                elif size <= self.limit:
                    while self.frames and self.used + size > self.limit:
                        last = self.frames.popitem(last=False)
                        self.used -= last[1][0].nbytes
                    self.frames[k] = obj[i]
                    self.used += size
        (a, one, u), (b, two, v) = obj
        if one != two:
            raise ValueError("两张图的色彩通道或位深不同。")
        if isinstance(one, tuple):
            from hdrcheck import moments

            return dict(**moments(a, b), mode=one[0], window=list(one[1][1]), rgb_a=u, rgb_b=v)
        return dict(**metrics(a, b), mode=one, rgb_a=u, rgb_b=v)
