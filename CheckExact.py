# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and check the color and interpretation chunks for benchmark comparisons."""

import struct
import zlib
import hashlib
from ExplainFirst import require


def marks(p):
    """The PNG digest includes color/interpretation chunks, not compression data."""
    out = []
    with p.open("rb") as f:
        require(f.read(8) == b"\x89PNG\r\n\x1a\n", "PNG 文件头无效。")
        for i in range(65536):
            prefix = f.read(8)
            require(len(prefix) == 8, "PNG 文件截断。")
            n, k = struct.unpack(">I4s", prefix)
            require(n <= 0x7FFFFFFF, "PNG 块过大。")
            if k in (
                b"IHDR",
                b"iCCP",
                b"sRGB",
                b"gAMA",
                b"cHRM",
                b"cICP",
                b"mDCV",
                b"cLLI",
                b"sBIT",
                b"pHYs",
                b"sTER",
                b"tRNS",
                b"eXIf",
                b"PLTE",
                b"acTL",
            ):
                require(n <= 1 << 24 and k != b"acTL", "PNG 元数据超出支持范围。")
                data = f.read(n)
                require(
                    len(data) == n
                    and f.read(4) == struct.pack(">I", zlib.crc32(data, zlib.crc32(k))),
                    "PNG 元数据损坏。",
                )
                out.append((k, hashlib.sha256(data).digest()))
            else:
                f.seek(n + 4, 1)
            if k == b"IEND":
                require(n == 0 and f.tell() == p.stat().st_size, "PNG 结尾无效。")
                return sorted(out)
    raise ValueError("PNG 块数量超出限制。")
