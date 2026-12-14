# SPDX-License-Identifier: GPL-3.0-or-later
"""Process ownership and workstation checks. Only control the child we start."""

from __future__ import annotations
import contextlib
import ctypes as c
import ctypes.wintypes as wt
import os
import subprocess as sp
import time
import shutil
from pathlib import Path
import psutil

GB = 1024**3


class Busy(RuntimeError):
    pass


class Pause(Busy):
    pass


class _Last(c.Structure):
    _fields_ = [("size", wt.DWORD), ("time", wt.DWORD)]


class _Memory(c.Structure):
    _fields_ = [("size", wt.DWORD), ("level", wt.DWORD)] + [
        (s, c.c_uint64) for s in "total free limit left virtual space ext".split()
    ]


def remaining():
    m = _Memory()
    m.size = c.sizeof(m)
    if not c.windll.kernel32.GlobalMemoryStatusEx(c.byref(m)):
        raise c.WinError()
    return min(m.free, m.left)


def titles(pid):
    names = []
    user = c.windll.user32
    callback = c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def read(h, l):
        ix = wt.DWORD()
        user.GetWindowThreadProcessId(wt.HWND(h), c.byref(ix))
        if ix.value == pid and user.IsWindowVisible(wt.HWND(h)):
            q = c.create_unicode_buffer(2048)
            if user.GetWindowTextW(wt.HWND(h), q, len(q)) > 0:
                names.append(q.value)
        return True

    if not user.EnumWindows(callback(read), 0):
        raise c.WinError()
    return names


def input_time():
    e = _Last(c.sizeof(_Last), 0)
    if not c.windll.user32.GetLastInputInfo(c.byref(e)):
        raise c.WinError()
    return e.time


def foreground():
    ix = wt.DWORD()
    user = c.windll.user32
    user.GetForegroundWindow.restype = wt.HWND
    user.GetWindowThreadProcessId(wt.HWND(user.GetForegroundWindow()), c.byref(ix))
    return ix.value


def smi(*args):
    return (
        sp.check_output(
            [
                str(Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"),
                *args,
                "--format=csv,noheader,nounits",
                "-i",
                "0",
            ],
            timeout=9,
            creationflags=sp.CREATE_NO_WINDOW,
        )
        .decode("utf8", "replace")
        .strip()
    )


def device():
    try:
        import gpuquery

        return gpuquery.reader().device()
    except (OSError, AttributeError, ImportError):
        pass
    name, cap, total, used, util, temp = smi(
        "--query-gpu=name,compute_cap,memory.total,memory.used,utilization.gpu,temperature.gpu"
    ).split(",")
    return dict(
        name=name.strip(),
        sm=cap.strip(),
        total=int(total),
        used=int(used),
        util=int(util),
        temp=int(temp),
    )


def compute_processes():
    try:
        import gpuquery

        return gpuquery.reader().apps()
    except (OSError, AttributeError, ImportError):
        pass
    records = []
    for row in smi("--query-compute-apps=pid,process_name").splitlines():
        pid, sep, n = row.partition(",")
        if sep and pid.strip().isdigit():
            records.append((int(pid), Path(n.strip()).name))
    return records


def check_compute(allow):
    for pid, name in compute_processes():
        if pid in allow:
            continue
        if any(
            x in name.lower()
            for x in (
                "blender",
                "octane",
                "redshift",
                "vray",
                "houdini",
                "cycles",
                "maya.exe",
                "python.exe",
                "pythonw.exe",
                "ffmpeg.exe",
                "bench",
                "render",
                "cuda",
                "unreal",
                "optix",
            )
        ):
            raise Busy("检测到其他 GPU 任务，已让出显卡。")


class Guard:
    def __init__(self, exe, strict=False):
        self.exe = Path(exe).resolve()
        self.strict = strict
        self.idle = {}
        self.last = None
        self.history = []
        self.pressure = None
        self.lowest_disk = None
        self.lowest_memory = None
        self.checked = 0.0
        self.detect(first=True)

    def detect(self, own=0, first=False):
        # WDDM can expand the system commit file during a render even with D: output.
        if own:
            free = shutil.disk_usage(self.exe.anchor).free
            m = remaining()
            self.lowest_disk = free if self.lowest_disk is None else min(self.lowest_disk, free)
            self.lowest_memory = m if self.lowest_memory is None else min(self.lowest_memory, m)
            now = time.monotonic()
            # The page file can expand during a short allocation spike. If commit
            # remains low, release the job even if its output drive is different.
            if m < 0.75 * GB:
                if self.pressure is None:
                    self.pressure = now
            else:
                self.pressure = None
            if free < 1.25 * GB or (self.pressure and now - self.pressure > 1.5):
                raise Busy("系统盘空间或内存提交额度过低。已中断本次渲染。")
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").lower() == "awe-bench.exe":
                raise Busy("另一项 GPU 测试正在运行。")
            if proc.pid == own or (proc.info["name"] or "").lower() != "blender.exe":
                continue
            try:
                pid = proc.pid
                if self.strict or (not first and pid not in self.idle):
                    raise Busy("已有其他 Blender 进程。")
                args = proc.cmdline()
                if len(args) != 1 or Path(args[0]).resolve() != self.exe:
                    raise Busy("另一个 Blender 已加载任务。")
                names = titles(pid)
                if (names or first) and names != ["(Unsaved) — Blender 5.3.1"]:
                    raise Busy("另一个 Blender 窗口有项目或对话框。")
                if proc.memory_info().rss > 1300 * 1024**2:
                    raise Busy("另一个 Blender 正在使用内存。")
                if first and self.idle:
                    raise Busy("多个窗口处于使用中。")
                if first:
                    self.idle[pid] = proc.create_time()
                if self.idle[pid] != proc.create_time():
                    raise Busy("检测到新进程。")
                if foreground() == pid:
                    stamp = input_time()
                    if self.last is not None and self.last != stamp:
                        raise Busy("检测到你正在操作 Blender。")
                    self.last = stamp
                else:
                    self.last = None
                now = time.monotonic()
                used = sum(proc.cpu_times()[:2])
                self.history = [x for x in self.history if now - x[0] < 1.5]
                if self.history and used - self.history[0][1] > 0.45:
                    raise Busy("另一个 Blender 窗口正在工作。")
                self.history.append((now, used))
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                raise Busy("无法核实其他 Blender 进程是否空闲。")
        if time.monotonic() - self.checked > 1.8:
            check_compute({*self.idle, own})
            self.checked = time.monotonic()

    def preflight(self):
        if self.idle:
            elapsed = time.monotonic() - self.history[0][0] if self.history else 0.0
            if elapsed < 0.48:
                time.sleep(0.48 - elapsed)
            self.detect()
        info = device()
        if (
            info.get("free", info["total"] - info["used"]) < 4350
            or info["util"] > 25
            or info["temp"] > 83
        ):
            raise Busy("显卡正在使用或可用显存不足。")
        return info


@contextlib.contextmanager
def exclusive():
    # The v1 queue uses the same name.
    api = c.WinDLL("kernel32", use_last_error=True)
    create = api.CreateMutexW
    create.argtypes = (wt.LPVOID, wt.BOOL, wt.LPCWSTR)
    create.restype = wt.HANDLE
    api.CloseHandle.argtypes = (wt.HANDLE,)
    api.ReleaseMutex.argtypes = (wt.HANDLE,)
    c.set_last_error(0)
    h = create(None, True, r"Local\FrameShuttle_Workstation_v1")
    if not h:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        api.CloseHandle(h)
        raise Busy("已有FrameShuttle 在运行。")
    try:
        yield
    finally:
        api.ReleaseMutex(h)
        api.CloseHandle(h)
