# SPDX-License-Identifier: GPL-3.0-or-later
"""Parallel integrity checking for Python factory modules and their bytecode."""

from __future__ import annotations
import hashlib
import os
import stat
import concurrent.futures as futures


def ordinary(entry):
    return not (entry.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and stat.S_ISREG(
        entry.st_mode
    )


def verify(prefix, expected):
    """Reject a modified source, changed bytecode, unexpected file or redirection."""
    paths = []

    def visit(folder, base):
        with os.scandir(folder) as entries:
            for entry in entries:
                data = entry.stat(follow_symlinks=False)
                if data.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    return False
                path = base + entry.name
                if stat.S_ISDIR(data.st_mode):
                    if not visit(entry.path, path + os.sep):
                        return False
                elif path != "installed.json":
                    rule = expected.pop(path, None)
                    if not rule or not ordinary(data):
                        return False
                    paths.append((entry.path, rule, data.st_size))
        return True

    if not visit(str(prefix), "") or expected or not paths:
        return False

    def part(subset):
        for filename, rule, size in subset:
            source, sig, ns, count, code = rule
            entry = os.stat(source, follow_symlinks=False)
            if not ordinary(entry) or (entry.st_mtime_ns, entry.st_size) != (ns, count):
                return False
            for p, limit, goal in ((source, count, code), (filename, size, sig)):
                if limit < 0 or limit > 64 * 1024**2:
                    return False
                with open(p, "rb", buffering=0) as f:
                    data = f.read(limit + 1)
                if len(data) != limit or hashlib.sha256(data).hexdigest() != goal:
                    return False
        return True

    workers = min(4, len(paths))
    paths.sort(key=lambda r: -r[2])
    if workers == 1:
        return part(paths)
    with futures.ThreadPoolExecutor(workers - 1, thread_name_prefix="FactoryModules") as pool:
        partial = [pool.submit(part, paths[i::workers]) for i in range(1, workers)]
        return part(paths[::workers]) and all(t.result() for t in partial)
