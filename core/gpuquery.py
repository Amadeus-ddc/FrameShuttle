# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only, in-process NVML queries. No CUDA context and no library search in job directories."""

from __future__ import annotations
import ctypes as c
import atexit
import psutil

U = c.c_uint
U64 = c.c_uint64


class _Memory(c.Structure):
    _fields_ = [("version", U), ("total", U64), ("reserved", U64), ("free", U64), ("used", U64)]


class _Use(c.Structure):
    _fields_ = [("gpu", U), ("memory", U)]


class _Proc(c.Structure):
    _fields_ = [("pid", U), ("bytes", U64), ("gpu", U), ("ci", U)]


def check(status):
    if status:
        raise OSError("NVML error " + str(status))


class Reader:
    def __init__(self):
        if c.sizeof(c.c_void_p) != 8 or c.sizeof(_Proc) != 24 or c.sizeof(_Memory) != 40:
            raise OSError("Unsupported NVML ABI")
        self.lib = c.WinDLL("nvml.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        self.handle = c.c_void_p()
        check(self.lib.nvmlInit_v2())
        atexit.register(self.lib.nvmlShutdown)
        check(self.lib.nvmlDeviceGetHandleByIndex_v2(U(0), c.byref(self.handle)))
        name = c.create_string_buffer(256)
        a = c.c_int()
        b = c.c_int()
        check(self.lib.nvmlDeviceGetName(self.handle, name, U(len(name))))
        check(self.lib.nvmlDeviceGetCudaComputeCapability(self.handle, c.byref(a), c.byref(b)))
        self.name = name.value.decode("utf8", "replace")
        self.sm = "%d.%d" % (a.value, b.value)

    def device(self):
        mem = _Memory(c.sizeof(_Memory) | (2 << 24))
        use = _Use()
        temp = U()
        lib = self.lib
        d = self.handle
        check(lib.nvmlDeviceGetMemoryInfo_v2(d, c.byref(mem)))
        check(lib.nvmlDeviceGetUtilizationRates(d, c.byref(use)))
        check(lib.nvmlDeviceGetTemperature(d, U(0), c.byref(temp)))
        if (
            mem.total <= 0
            or mem.total < mem.reserved
            or mem.total < mem.free
            or use.gpu > 100
            or temp.value > 200
        ):
            raise OSError("NVML returned invalid sensor data")
        return dict(
            name=self.name,
            sm=self.sm,
            total=mem.total >> 20,
            used=(mem.used + 1048575) >> 20,
            reserved=mem.reserved >> 20,
            free=mem.free >> 20,
            util=use.gpu,
            temp=temp.value,
        )

    def apps(self):
        n = U(256)
        data = (_Proc * n.value)()
        check(self.lib.nvmlDeviceGetComputeRunningProcesses_v3(self.handle, c.byref(n), data))
        if n.value > len(data):
            raise OSError("Too many GPU clients")
        out = []
        for i in range(n.value):
            pid = data[i].pid
            try:
                out.append((pid, psutil.Process(pid).name()))
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                raise OSError("GPU process not visible")
        return out


_current = None


def reader():
    global _current
    if _current is None:
        _current = Reader()
    return _current
