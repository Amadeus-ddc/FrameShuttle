# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare flat, single-part floating point OpenEXR data in the original stored units.
No display conversion, clipping, metadata rewriting or output image creation is involved.
"""

from pathlib import Path
import math
import numpy as np


def binding():
    try:
        import OpenEXR as exr

        if not hasattr(exr, "File"):
            raise ImportError
    except ImportError as e:
        raise RuntimeError("浮点 EXR 验收需要 Python 的 OpenEXR 包。参阅新版用法。") from e
    return exr


def specification(doc, exr):
    if len(doc.parts) != 1 or doc.parts[0].type() != exr.scanlineimage:
        raise ValueError("仅核对单部分、普通扫描线 EXR。")
    h = doc.header()

    def pair(key):
        return tuple(int(v) for item in h[key] for v in item)

    data = pair("dataWindow")
    screen = pair("displayWindow")
    extent = (data[3] - data[1] + 1, data[2] - data[0] + 1)
    if min(extent) < 1 or max(extent) > 65536 or math.prod(extent) > 2**26:
        raise ValueError("EXR 数据窗口无效或超出单帧核验范围。")
    channels = h.get("channels", ())
    names = sorted(q.name for q in channels)
    if names not in (["B", "G", "R"], ["A", "B", "G", "R"]) or any(
        q.xSampling != 1 or q.ySampling != 1 for q in channels
    ):
        raise ValueError("EXR 仅核对全分辨率的 RGB 或 RGBA。")
    extras = tuple(
        (k, str(h[k]))
        for k in (
            "chromaticities",
            "adoptedNeutral",
            "whiteLuminance",
            "pixelAspectRatio",
            "view",
            "multiView",
            "colorSpace",
            "ocio:colorspace",
        )
        if k in h
    )
    return extent, data, screen, len(channels), extras


def decoded_exr(path):
    exr = binding()
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 2**31:
        raise ValueError("EXR 文件异常。")
    with exr.File(str(path), separate_channels=True, header_only=True) as doc:
        before = specification(doc, exr)
    with exr.File(str(path), separate_channels=True) as doc:
        if specification(doc, exr) != before:
            raise ValueError("EXR 头已变更。")
        nc = before[3]
        parts = [doc.channels()[k].pixels for k in "RGBA"[:nc]]
        tp = parts[0].dtype
        if tp not in (np.float16, np.float32) or not all(
            a.shape == before[0] and a.dtype == tp for a in parts
        ):
            raise ValueError("EXR 各通道必须同尺寸，统一采用半精度或单精度浮点。")
        pixels = np.empty((*before[0], 4), dtype=tp)
        if nc == 3:
            pixels[..., 3] = 1
        for i, p in enumerate(parts):
            if not np.isfinite(p).all():
                raise ValueError("EXR 有非有限数值，无法作出质量选择。")
            pixels[..., i] = p
        return pixels, ("EXR-" + "RGBA"[:nc] + str(8 * tp.itemsize) + "F", before)


def moments(a, b):
    if (
        a.shape != b.shape
        or a.dtype != b.dtype
        or a.ndim != 3
        or a.shape[2] != 4
        or a.dtype not in (np.float16, np.float32)
    ):
        raise ValueError("浮点数据格式不一致。")
    h, w = a.shape[:2]
    n = h * w
    if not n:
        raise ValueError("图像为空。")
    # 1.0 is the normalization level. Intensities are not clamped to this level.
    weights = np.array((0.2126, 0.7152, 0.0722))
    ss = []
    lows = []
    box = None
    where = None
    worst = apex = 0.0
    squares = absolute = asq = edge_sum = 0.0
    changed = equal = edges = affected = above1 = above8 = 0

    def block(x):
        nx = w // 8
        ny = len(x) // 8
        return x[: ny * 8, : nx * 8].reshape(ny, 8, nx, 8)

    def groups(x, y):
        ma = x.mean((1, 3), keepdims=True)
        mb = y.mean((1, 3), keepdims=True)
        dx = x - ma
        dy = y - mb
        luminance = (2 * ma * mb + 1.0e-4) / (ma * ma + mb * mb + 1.0e-4)
        co = (2 * (dx * dy).mean((1, 3)) + 0.0009) / (
            (dx * dx).mean((1, 3)) + (dy * dy).mean((1, 3)) + 0.0009
        )
        ss.append(luminance.ravel() * co.ravel())
        lows.append((ma - mb).ravel())

    height = max(8, min(128, (600000 // w) // 8 * 8))
    prev = tail = None
    for y in range(0, h, height):
        x = a[y : y + height].astype("f8")
        r = b[y : y + height].astype("f8")
        if not np.isfinite(x).all() or not np.isfinite(r).all():
            raise ValueError("无效的浮点颜色。")
        d = x - r
        alpha = d[..., 3]
        color = d[..., :3]
        abscolor = np.abs(color)
        squares += float(np.sum(color * color))
        absolute += float(np.sum(abscolor))
        asq += float(np.sum(alpha * alpha))
        changed += int(np.count_nonzero(alpha))
        apex = max(apex, float(np.max(np.abs(alpha))))
        equal += int(np.sum(np.all(d == 0, axis=2)))
        above1 += int(np.count_nonzero(abscolor > 1 / 255))
        above8 += int(np.count_nonzero(abscolor > 8 / 255))
        peak = abscolor.max(axis=2)
        index = int(peak.argmax())
        iy, ix = divmod(index, w)
        if peak[iy, ix] > worst:
            worst = float(peak[iy, ix])
            where = [ix, iy + y, int(abscolor[iy, ix].argmax())]
        clips = peak > 8 / 255
        if clips.any():
            affected += int(np.count_nonzero(clips))
            xx = np.flatnonzero(clips.any(axis=0))
            yy = np.flatnonzero(clips.any(axis=1))
            rect = (int(xx[0]), int(yy[0]) + y, int(xx[-1]), int(yy[-1]) + y)
            box = (
                rect
                if box is None
                else tuple((min if k < 2 else max)(v, box[k]) for k, v in enumerate(rect))
            )
        left = x[..., :3] @ weights
        right = r[..., :3] @ weights
        if min(left.shape) >= 8:
            groups(block(left), block(right))
        if y:
            right = np.concatenate((prev, right))
            color = np.concatenate((tail, color))
        prev = right[-1:].copy()
        tail = color[-1:].copy()
        for axis in (0, 1):
            mask = np.abs(np.diff(right, axis=axis)) > 10 / 255
            if axis == 1 and y:
                mask[0] = False
            vals = np.diff(color, axis=axis)[mask]
            edge_sum += float((vals * vals).sum())
            edges += vals.size
    global_only = not ss
    if global_only:
        x = a[..., :3].astype("f8") @ weights
        r = b[..., :3].astype("f8") @ weights
        groups(x.reshape(1, 1, 1, -1), r.reshape(1, 1, 1, -1))
    values = np.concatenate(ss)
    mse = squares / (3 * n)
    return dict(
        dimensions=f"{w}x{h}",
        bits=8 * a.itemsize,
        units="stored_float",
        nominal_white=1.0,
        identical_pixels=equal / n,
        maximum=worst,
        alpha_maximum=apex,
        alpha_changed=changed / n,
        alpha_mse=asq / n,
        mae=absolute / (3 * n),
        mse=mse,
        edge_mse=edge_sum / edges if edges else 0.0,
        mse8=mse if global_only else float((np.concatenate(lows) ** 2).mean()),
        ssim=float(values.mean()),
        ssim_p01=float(np.percentile(values, 1)),
        ssim_window="global" if global_only else 8,
        psnr=-10 * math.log10(mse) if mse else None,
        diff999=None,
        max_change_8bit=worst * 255,
        count_over8=above8,
        pixels_over8=affected,
        over8=above8 / (3 * n),
        over1=above1 / (3 * n),
        max_xy_channel=where,
        over8_bounds=box,
    )
