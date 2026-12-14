# SPDX-License-Identifier: GPL-3.0-or-later
"""Blank process entry. No path to an external project before admission."""

import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent


def gate(request, nonce, root=ROOT, timeout=300.0):
    path = Path(request)
    folder = Path.cwd().resolve()
    if not (
        path == folder / "job.json"
        and path.resolve() == path
        and len(nonce) == 24
        and all(c in "0123456789abcdef" for c in nonce)
    ):
        raise RuntimeError("Invalid worker identity")
    start = time.perf_counter()
    while True:
        if (root / "PAUSE").exists():
            raise RuntimeError("Paused")
        admitted = folder / "admitted"
        if admitted.is_file():
            if admitted.resolve() != admitted or admitted.read_text("ascii") != nonce:
                raise RuntimeError("Invalid admission")
            break
        if time.perf_counter() - start >= timeout:
            raise RuntimeError("Admission timed out")
        time.sleep(0.004)
    if path.resolve() != path or not path.is_file():
        raise RuntimeError("Missing job")
    job = json.loads(path.read_text("utf8"))
    if not (
        job.get("parallel_token") == nonce
        and job.get("worker_pid") == os.getpid()
        and job.get("directory") == str(folder)
        and job.get("id") == folder.name
        and job.get("pause") == str(root / "PAUSE")
        and job.get("first_view") is True
        and job.get("wait_admission") is True
        and job.get("strict_assets") is True
        and job.get("backend") in ("optix", "source")
        and job.get("backend") == job.get("requested")
        and job.get("quality") == "source"
        and job.get("frames") == "current"
        and "builder" not in job
        and not (root / "PAUSE").exists()
    ):
        raise RuntimeError("Job does not meet the agreed first-image settings")
    return start, time.perf_counter()


def main():
    import bpy

    if not bpy.app.background or os.environ.get("FIRSTRENDER_CHILD") != "ANYBLEND1":
        raise RuntimeError("Requires a dedicated background worker")
    path, nonce = sys.argv[sys.argv.index("--") + 1 :]
    sys.path.insert(0, str(ROOT / "general"))
    import inside

    t, done = gate(path, nonce)
    print("PARALLEL_GATE", t, done, flush=True)
    inside.main(Path(path))


if __name__ == "__main__":
    main()
