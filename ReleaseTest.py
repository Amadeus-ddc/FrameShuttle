# SPDX-License-Identifier: GPL-3.0-or-later
"""Public tree checks. Never start Blender, query a GPU, or touch an existing project."""

from __future__ import annotations
import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import ProfileSweep as sweeps
import ParallelBenchmark as bench
from AnyBlend import host
from CheckExact import marks


def module(file):
    spec = importlib.util.spec_from_file_location(file.stem, file)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


summary = module(ROOT / "benchmarks/summary.py")
forms = module(ROOT / "examples/Forms.py")
model = ROOT / "benchmarks/model"
reference = module(model / "sweep_reference.py")
cases = module(model / "sweep_cases.py")


class Records(unittest.TestCase):
    def test_published_values(self):
        data = summary.history()
        main = data["primary"]
        self.assertEqual(
            (main["cases"], main["starts"], main["faster"], main["strict"], main["both"]),
            (69, 276, 66, 53, 52),
        )
        self.assertEqual(data["total_starts"], 412)
        self.assertAlmostEqual(main["wall_s"]["saving"], 0.05244864857768)
        self.assertEqual(main["monitored_Wh"]["pairs"], 113)
        self.assertEqual(data["illustration"]["passed"], 42)
        self.assertEqual(round(data["model"]["vs_scalar"], 2), 27.36)
        self.assertEqual(round(data["model"]["vs_legacy"], 2), 5.61)

    def test_missing_or_duplicate_trial_rejected(self):
        data = summary.read("launch")[:48]
        for bad in (data[:-1], data + [data[0]], data[1:] + [dict(data[0], pair_exact="Unknown")]):
            with self.assertRaises(ValueError):
                summary.launch_summary(bad)
        rows = summary.read("model")
        with self.assertRaises(ValueError):
            summary.models(rows[:-1])

    def test_anonymous_columns(self):
        for name in ["launch", "illustration", "model"]:
            rows = summary.read(name)
            for row in rows:
                self.assertTrue(
                    all(
                        not any(x in value for x in ("\\", "/", ":", "@")) for value in row.values()
                    )
                )
                self.assertTrue(
                    all(not value.startswith(("=", "-", "+")) for value in row.values())
                )

    def test_plan_only_has_no_side_effects(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "case.blend"
            p.write_bytes(b"plan only")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(bench.main(["--plan", "--source-device", str(p)]), 0)
            self.assertEqual(list(p.parent.iterdir()), [p])


class Inputs(unittest.TestCase):
    def test_numpy_against_independent_reference(self):
        for args in (cases.arch(3, 45, 10), cases.coil(4, 100, 13), cases.trefoil(2, 101, 9)):
            gold = reference.build(**args)
            result = sweeps.sweep(backend="numpy", **args)
            np.testing.assert_allclose(gold.vertices, result.vertices, atol=1.0e-6, rtol=0)
            np.testing.assert_allclose(gold.uv, result.uv, atol=1.0e-6, rtol=0)
            for key in ("corners", "offsets", "smooth"):
                np.testing.assert_array_equal(getattr(result, key), getattr(gold, key))

    def test_stl_examples_and_overwrite_refusal(self):
        with tempfile.TemporaryDirectory() as td:
            for name, generate in forms.SHAPES.items():
                out = Path(td) / (name + ".stl")
                points, faces = generate()
                forms.export(out, points, faces)
                self.assertEqual(out.stat().st_size, 84 + 50 * len(faces))
                with self.assertRaises(ValueError):
                    forms.export(out, points, faces)

    def test_reject_out_of_scope_modes(self):
        with self.assertRaises(ValueError):
            host.launch("test.blend", ROOT, backend="unknown")

    def test_complete_frame_check(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            folder = root / "output"
            folder.mkdir()
            picture = folder / "0010.png"
            Image.new("RGBA", (20, 20), (50, 120, 70, 255)).save(picture)
            self.assertTrue(marks(picture))
            content = picture.read_bytes()
            task = dict(frames=[dict(frame=10, file=picture.name, bytes=len(content))])
            proof = host.proof(root, task, dict(selected=[10]))
            self.assertEqual(proof[picture.name]["sha256"], hashlib.sha256(content).hexdigest())
            with self.assertRaises(ValueError):
                host.proof(root, task, dict(selected=[9]))
            (folder / "extra").touch()
            with self.assertRaises(ValueError):
                host.proof(root, task, dict(selected=[10]))


class Controller(unittest.TestCase):
    def test_expected_direct_parent(self):
        from unittest.mock import Mock
        import ParallelControl as control

        me = Mock()
        owner = me.parent.return_value
        owner.pid = 750
        owner.exe.return_value = str(control.root / "ParallelFirst.exe")
        exe = Path(sys.executable).resolve()
        self.assertIs(control.launcher(me, 750, exe), owner)
        owner.exe.return_value = str(control.root / "wrong.exe")
        with self.assertRaises(ValueError):
            control.launcher(me, 750, exe)
        with self.assertRaises(ValueError):
            control.launcher(me, 750, control.root / "other.exe")

    def test_venv_forwarder_identity(self):
        from unittest.mock import Mock, patch
        import ParallelControl as control

        with tempfile.TemporaryDirectory() as t:
            prefix = Path(t).resolve()
            python = prefix / "Scripts/python.exe"
            (prefix / "pyvenv.cfg").touch()
            me = Mock()
            fwd = me.parent.return_value
            owner = fwd.parent.return_value
            owner.pid = 9001
            fwd.pid = 7700
            fwd.exe.return_value = str(python)
            owner.exe.return_value = str(control.root / "ParallelFirst.exe")
            me.exe.return_value = sys._base_executable
            fwd.cmdline.return_value = [str(python), *sys.orig_argv[1:]]
            with (
                patch.object(sys, "prefix", str(prefix)),
                patch.object(sys, "executable", str(python)),
            ):
                self.assertIs(control.launcher(me, 9001, python), owner)
                with self.assertRaises(ValueError):
                    control.launcher(me, 9002, python)
                fwd.cmdline.return_value.append("changed")
                with self.assertRaises(ValueError):
                    control.launcher(me, 9001, python)
                fwd.cmdline.return_value.pop()
                fwd.exe.return_value = str(prefix / "unknown.exe")
                with self.assertRaises(ValueError):
                    control.launcher(me, 9001, python)

    def test_current_python_environment(self):
        import ParallelControl as control

        if sys.platform == "win32" and sys.prefix != sys.base_prefix:
            me = control.psutil.Process()
            if me.parent() and Path(me.parent().exe()).resolve() == Path(sys.executable).resolve():
                self.assertTrue(
                    control.is_venv_redirector(me, me.parent(), Path(sys.executable).resolve())
                )
        self.assertFalse(control.is_venv_redirector(None, None, Path(sys.executable).resolve()))


class LocalBuild(unittest.TestCase):
    @unittest.skipUnless((ROOT / "ParallelFirst.exe").is_file(), "Optional launcher")
    def test_launcher_help_and_version_manifest(self):
        run = sp.run(
            [str(ROOT / "ParallelFirst.exe"), "--help"], stdout=sp.PIPE, check=True, timeout=15
        )
        self.assertIn(b"--source-device", run.stdout)
        self.assertIn("ParallelFirst.exe", bench.versions())

    @unittest.skipUnless((ROOT / "FacetFirst/build/FacetPrint.exe").is_file(), "Optional STL build")
    def test_stl_cli_and_api_agree(self):
        lib = ROOT / "FacetFirst/build"
        renderer = module(lib / "FacetFirst.py")
        with tempfile.TemporaryDirectory(prefix="stl check ") as td:
            temp = Path(td).resolve()
            shape = temp / "sample.stl"
            forms.export(shape, *forms.spiral())
            png = temp / "cli.png"
            api = temp / "api.png"
            flags = ("--area", "--size", "256", "192", "--threads", "1")
            run = sp.run(
                [str(lib / "FacetPrint.exe"), str(shape), *flags, "--out", str(png)],
                stdout=sp.PIPE,
                check=True,
                timeout=40,
            )
            self.assertIn(b"FACET_READY", run.stdout)
            stats = renderer.render(shape, api, *flags)
            self.assertEqual(stats["sha256"], hashlib.sha256(png.read_bytes()).hexdigest())
            with Image.open(png) as im:
                self.assertEqual(im.size, (256, 192))
                self.assertGreater(len(im.getcolors(maxcolors=256 * 192)), 3)
            self.assertEqual(png.read_bytes(), api.read_bytes())


if __name__ == "__main__":
    unittest.main()
