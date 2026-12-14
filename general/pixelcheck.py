# SPDX-License-Identifier: GPL-3.0-or-later
"""Full-size image comparison. Structural similarity uses complete 8x8 windows.
Report exact per-channel maxima in file units, MSE in squared 8-bit units."""

from pathlib import Path
import subprocess as sp
import os
import math
import shutil
import numpy as np
from PIL import Image


def decoded(p):
    path = Path(p).resolve(strict=True)
    with path.open("rb") as f:
        q = f.read(32)
    png = (
        len(q) >= 26
        and q[:8] == bytes.fromhex("89504e470d0a1a0a")
        and q[12:16] == b"IHDR"
        and q[24] in (8, 16)
        and q[25] in (2, 6)
    )
    tiff = q[:4] in (b"II*\x00", b"MM\x00*")
    jpeg = q[:3] == b"\xff\xd8\xff"
    if not png and not tiff and not jpeg:
        raise ValueError("比较器接受 8/16 位 RGB、RGBA PNG 和 TIFF，以及 8 位 RGB JPEG。")
    with Image.open(path) as image:
        w, h = image.size
        depth = image.mode
        if image.width * image.height > 33554432:
            raise ValueError("图像尺寸超出比较器上限。")
        if jpeg:
            if (
                image.format != "JPEG"
                or image.mode != "RGB"
                or image.getexif().get(274, 1) != 1
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError("JPEG 必须是未旋转的 8 位 RGB 单图。")
            image.load()
            return np.asarray(image.convert("RGBA")), "JPEG-RGB"
        if tiff:
            tags = image.tag_v2
            bits = tags.get(258, ())
            fmt = tags.get(339, (1,))
            if not isinstance(fmt, tuple):
                fmt = (fmt,)
            if (
                tags.get(262) != 2
                or tags.get(274, 1) != 1
                or len(bits) not in (3, 4)
                or len(set(bits)) != 1
                or bits[0] not in (8, 16)
                or set(fmt) != {1}
                or image.n_frames != 1
                or (len(bits) == 4 and tags.get(338, ()) not in ((1,), (2,)))
            ):
                raise ValueError("TIFF 必须是单页、无旋转、RGB 或 RGBA、各通道同位深的无符号整数。")
            depth = "RGB" if len(bits) == 3 else ("RGBA" if tags.get(338) == (2,) else "RGBa")
            bit = bits[0]
        else:
            bit = q[24]
        if png and bit == 8:
            image.load()
            return np.asarray(image.convert("RGBA")), depth
        image.verify()
    # Pillow's 16-bit RGBA to 8-bit conversion loses the least significant byte.
    exe = os.getenv("FFMPEG_EXE") or shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("比较 16 位 PNG 或 TIFF 需要 ffmpeg。")
    raw = sp.check_output(
        [
            exe,
            "-hide_banner",
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "1",
            "-f",
            "png_pipe" if png else "tiff_pipe",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-pix_fmt",
            "rgba64le" if bit == 16 else "rgba",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        timeout=90,
    )
    return np.frombuffer(raw, dtype="<u2" if bit == 16 else "u1").reshape(h, w, 4), depth + (
        "16" if bit == 16 else ""
    )


def numpy_metrics(x, y):
    if x.shape != y.shape or x.dtype != y.dtype:
        raise ValueError("位深或图像尺寸不一致。")
    full = np.iinfo(x.dtype).max
    levels = full + 1
    unit = full / 255.0
    assert x.shape == y.shape and x.ndim == 3 and x.shape[-1] == 4
    h, w, _ = x.shape
    q = {}
    squares = 0.0
    alpha = 0.0
    pixels = w * h
    exact = 0
    worst = -1
    where = None
    affected = 0
    bounds = None
    hist = np.zeros(levels, dtype=np.int64)
    ah = np.zeros(levels, dtype=np.int64)
    ss = []
    low = []
    edges = []
    edgecount = []
    prev = tail = None
    for j in range(0, h, 128):
        end = min(h, j + 128)
        a = x[j:end].astype("f")
        b = y[j:end].astype("f")
        delta = np.abs(a - b).astype("i")
        change = delta[:, :, :3].max(axis=2)
        if change.max() > worst:
            worst = int(change.max())
            py, px = divmod(int(change.argmax()), w)
            where = [px, py + j, int(delta[py, px, :3].argmax())]
        yy, xx = np.nonzero(change > 8 * unit)
        if xx.size:
            affected += len(xx)
            box = (int(xx.min()), j + int(yy.min()), int(xx.max()), j + int(yy.max()))
            if bounds is None:
                bounds = box
            else:
                bounds = tuple((min if u < 2 else max)(box[u], bounds[u]) for u in range(4))
        hist += np.bincount(delta[:, :, :3].ravel(), minlength=levels)
        ah += np.bincount(delta[:, :, 3].ravel(), minlength=levels)
        a /= unit
        b /= unit
        d = a - b
        exact += np.all(d == 0, axis=2).sum()
        color = d[:, :, :3]
        squares += (color * color).sum(dtype="f8")
        alpha += (d[:, :, 3] * d[:, :, 3]).sum(dtype="f8")

        ya = 0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]
        yb = 0.2126 * b[:, :, 0] + 0.7152 * b[:, :, 1] + 0.0722 * b[:, :, 2]

        def tiles(t):
            nx = w // 8
            ny = len(t) // 8
            return t[: ny * 8, : nx * 8].astype("f8").reshape(ny, 8, nx, 8)

        if len(ya) >= 8 and w >= 8:
            aa = tiles(ya)
            bb = tiles(yb)

            def mean(v):
                return v.mean((1, 3))

            ma = mean(aa)
            mb = mean(bb)
            ca = ma * ma
            cb = mb * mb
            ab = ma * mb
            v = mean(aa * aa) - ca + mean(bb * bb) - cb
            ss.append(
                (
                    (2 * ab + 6.5025)
                    * (2 * (mean(aa * bb) - ab) + 58.5225)
                    / ((ca + cb + 6.5025) * (v + 58.5225))
                ).flatten()
            )
            low.append((ma - mb).flatten())
        if j:
            yb = np.vstack((prev, yb))
            color = np.concatenate((tail, color))
        prev = yb[-1:]
        tail = color[-1:]
        for axis in (0, 1):
            mask = np.abs(np.diff(yb, axis=axis)) > 10
            if axis == 1 and j:
                mask[0] = False
            values = np.diff(color, axis=axis)[mask]
            edges.append((values * values).sum(dtype="f8"))
            edgecount.append(values.size)
    den = pixels * 3
    mse = squares / den
    if ss:
        vals = np.concatenate(ss)
    else:
        a0 = x[:, :, :3].astype("f8") @ np.array([0.2126, 0.7152, 0.0722]) / unit
        b0 = y[:, :, :3].astype("f8") @ np.array([0.2126, 0.7152, 0.0722]) / unit
        u = a0.mean()
        v = b0.mean()
        vals = [
            (2 * u * v + 6.5025)
            * (2 * ((a0 - u) * (b0 - v)).mean() + 58.5225)
            / ((u * u + v * v + 6.5025) * (a0.var() + b0.var() + 58.5225))
        ]
    q.update(
        dimensions=f"{w}x{h}",
        identical_pixels=float(exact / pixels),
        mse=float(mse),
        mae=float(hist @ np.arange(levels) / den / unit),
        ssim=float(np.mean(vals)),
        alpha_mse=float(alpha / pixels),
        ssim_p01=float(np.percentile(vals, 1)),
        psnr=10 * math.log10(255 * 255 / mse) if mse > 0 else None,
        diff999=int(hist.cumsum().searchsorted(0.999 * den)),
        maximum=int(np.flatnonzero(hist)[-1]),
        over8=float(hist[int(8 * unit) + 1 :].sum() / den),
        edge_mse=float(sum(edges) / sum(edgecount)) if sum(edgecount) else 0.0,
        mse8=float((np.concatenate(low) ** 2).mean()) if low else float(mse),
    )
    q.update(
        alpha_maximum=int(np.flatnonzero(ah)[-1]),
        alpha_changed=float(1.0 - ah[0] / pixels),
        bits=int(x.itemsize * 8),
        max_change_8bit=float(q["maximum"] / unit),
        over1=float(hist[int(unit) + 1 :].sum() / den),
        count_over8=int(hist[int(8 * unit) + 1 :].sum()),
        ssim_window=8 if ss else "global",
        pixels_over8=affected,
        over8_bounds=bounds,
        max_xy_channel=where if worst else None,
    )
    return q


def metrics(x, y):
    from fast_measure import compute

    result = compute(x, y)
    return numpy_metrics(x, y) if result is None else result


def pair(candidate, reference):
    from pair_reader import CheckedPairs

    return CheckedPairs(0).compare(candidate, reference)
