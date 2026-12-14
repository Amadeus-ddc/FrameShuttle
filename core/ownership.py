# SPDX-License-Identifier: GPL-3.0-or-later
"""Own only processes launched by this run. Fail closed if registration is unavailable.
Uses a private, unnamed Windows Job object so an interrupted worker cannot leave samplers.
"""

import ctypes as c
import ctypes.wintypes as w
import subprocess as sp
from contextlib import contextmanager


class _Basic(c.Structure):
    _fields_ = [
        ("process_time", c.c_int64),
        ("job_time", c.c_int64),
        ("flags", w.DWORD),
        ("working_min", c.c_size_t),
        ("working_max", c.c_size_t),
        ("active", w.DWORD),
        ("affinity", c.c_size_t),
        ("priority", w.DWORD),
        ("scheduling", w.DWORD),
    ]


class _Extended(c.Structure):
    _fields_ = [
        ("basic", _Basic),
        ("io", c.c_uint64 * 6),
        ("process_limit", c.c_size_t),
        ("job_limit", c.c_size_t),
        ("process_peak", c.c_size_t),
        ("job_peak", c.c_size_t),
    ]


@contextmanager
def tree():
    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    api.CreateJobObjectW.restype = w.HANDLE
    api.CloseHandle.argtypes = (w.HANDLE,)
    api.SetInformationJobObject.argtypes = (w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
    api.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    handle = api.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        limit = _Extended()
        limit.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(handle, 9, c.byref(limit), c.sizeof(limit)):
            raise c.WinError(c.get_last_error())

        def start(*a, **kw):
            child = sp.Popen(*a, **kw)
            if not api.AssignProcessToJobObject(handle, w.HANDLE(int(child._handle))):
                error = c.get_last_error()
                if child.poll() is None:
                    child.terminate()
                    child.wait()
                    raise c.WinError(error)
            return child

        yield start
    finally:
        api.CloseHandle(handle)
