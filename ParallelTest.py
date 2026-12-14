# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checks. No Blender process, process scanner, GPU query, or network access."""

import os
import json
import sys
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.dont_write_bytecode = True
import ParallelGate as gate
import ParallelControl as controller
import ParallelReview as stats
import ParallelBenchmark as bench
import ParallelChoose as picker


class Temp(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="临时 & 并行 ")
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.home = self.root / "task"
        self.home.mkdir()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.home)
        self.request = self.home / "job.json"
        self.token = "abcdef123456abcdef123456"
        self.data = dict(
            id="task",
            pause=str(self.root / "PAUSE"),
            parallel_token=self.token,
            worker_pid=os.getpid(),
            directory=str(self.home),
            wait_admission=True,
            first_view=True,
            strict_assets=True,
            backend="optix",
            requested="optix",
            quality="source",
            frames="current",
        )
        self.request.write_text(json.dumps(self.data), "utf8")
        (self.home / "admitted").write_text(self.token, "ascii")

    def call(self, path=None):
        return gate.gate(path or self.request, self.token, self.root, timeout=0.002)

    def test_match(self):
        a, b = self.call()
        self.assertLessEqual(a, b)

    def test_no_admission(self):
        (self.home / "admitted").unlink()
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.call()

    def test_old_admission(self):
        (self.home / "admitted").write_text("0" * 24, "ascii")
        with self.assertRaisesRegex(RuntimeError, "Invalid admission"):
            self.call()

    def test_pause(self):
        (self.root / "PAUSE").touch()
        with self.assertRaisesRegex(RuntimeError, "Paused"):
            self.call()

    def test_missing_or_wrong_home(self):
        with self.assertRaisesRegex(RuntimeError, "identity"):
            self.call(self.root / "job.json")
        self.request.unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing"):
            self.call()

    def test_gated_settings(self):
        for k, v in [
            ("builder", {}),
            ("id", "bad"),
            ("strict_assets", False),
            ("backend", "smart"),
            ("requested", "other"),
            ("frames", "all"),
            ("quality", "balanced"),
            ("worker_pid", 123 - 1000),
            ("directory", "other"),
            ("first_view", False),
            ("wait_admission", False),
            ("pause", "other"),
        ]:
            with self.subTest(field=k):
                self.request.write_text(json.dumps(dict(self.data, **{k: v})), "utf8")
                with self.assertRaises(RuntimeError):
                    self.call()

    def test_cpu_selection(self):
        self.data.update(backend="source", requested="source")
        self.request.write_text(json.dumps(self.data), "utf8")
        self.call()

    def test_picker(self):
        p = self.home / "中文 & 1.blend"
        p.touch()
        self.assertEqual(picker.command(p, []), [picker.root / "ParallelFirst.exe", p])
        self.assertEqual(picker.command(p, ["--source-device"])[-1], "--source-device")
        for path, mode in [(p, ["--other"]), (self.request, []), (self.home / "x.blend", [])]:
            with self.assertRaises(ValueError):
                picker.command(path, mode)

    def test_untrusted_worker(self):
        with self.assertRaises(ValueError):
            controller.identity(Path("blender.exe"), self.home, os.getpid(), "a" * 24, False)

    def test_order(self):
        for n in (1, 2, 6, 11):
            q = bench.order(n)
            self.assertEqual(len(q), 4 * n)
            self.assertEqual([m[:2] for m in q[: 2 * n]], [m[:2] for m in q[2 * n :][::-1]])
            self.assertEqual(len(set(map(tuple, q))), 4 * n)


class Admit(unittest.TestCase):
    def previous(self, **patches):
        obs = dict(idle={7: 127}, history=[(0, 4.5)], last=1)
        obs.update(patches)
        controller.previous(SimpleNamespace(**obs), 7, 116444737270000000, 44000000, 1, 1)

    def test_still(self):
        self.previous()
        self.previous(last=None)
        controller.previous(SimpleNamespace(idle={}), 0, 0, 0, 0, 0)

    def test_pid_change(self):
        for d in ({7: 128}, {}, {8: 127}):
            with self.assertRaises(controller.guard.Busy):
                self.previous(idle=d)

    def test_input_and_work(self):
        with self.assertRaises(controller.guard.Busy):
            self.previous(last=2)
        with self.assertRaises(controller.guard.Busy):
            self.previous(history=[(1, 5.17)])

    def test_only_own(self):
        with patch.object(controller.guard.Guard, "detect", return_value=None):
            w = controller.Watch(Path.cwd() / "app.exe", False, 1002)
            with self.assertRaises(ValueError):
                w.detect(1003)
            w.detect(1002)


class Results(unittest.TestCase):
    def fixture(self):
        comp = dict(pixels=True, exact=True, metadata=True, max_color=0, max_alpha=0)
        a = dict(wall_s=2, view_s=1.5, ready_s=1.8, render_s=0.7, monitored_Wh=0.5)
        b = dict(wall_s=1.6, view_s=1.1, ready_s=1.4, render_s=0.7, monitored_Wh=0.4)
        return dict(
            key="k",
            source="x",
            repeats=dict(native=comp, parallel=comp),
            trials=[
                dict(
                    native=stats.metrics(dict(a, job="a%d" % i)),
                    parallel=stats.metrics(dict(b, job="b%d" % i)),
                    comparison=comp.copy(),
                )
                for i in (0, 1)
            ],
        )

    def test_totals(self):
        s = stats.aggregate([self.fixture()])
        self.assertEqual((s["strict"], s["starts"], s["wins"], s["simultaneous"]), (1, 4, 2, 1))
        self.assertAlmostEqual(s["wall_s"]["speed"], 1.25)

    def test_one_difference(self):
        d = self.fixture()
        d["trials"][0]["comparison"].update(exact=False, pixels=False, max_alpha=1)
        s = stats.aggregate([d])
        self.assertEqual(
            (s["strict"], s["strict_faster"], s["simultaneous"], s["faster"]), (0, 0, 0, 1)
        )

    def test_label(self):
        d = self.fixture()
        d["trials"][1]["comparison"].update(exact=False)
        with self.assertRaises(ValueError):
            stats.aggregate([d])

    def test_drop_unknown(self):
        d = self.fixture()
        d["trials"][1]["native"]["monitored_Wh"] = None
        s = stats.aggregate([d])
        self.assertEqual((s["energy_pairs"], s["energy_unknown"], s["simultaneous"]), (1, 1, 0))
        self.assertAlmostEqual(s["monitored_Wh"]["parallel"], 0.4)

    def test_invalid_clock(self):
        for x in [None, 0, -2, float("inf"), float("nan"), 1.3]:
            d = self.fixture()
            d["trials"][1]["native"]["wall_s"] = x
            with self.assertRaises(ValueError):
                stats.aggregate([d])

    def test_duplicate(self):
        d = self.fixture()
        with self.assertRaises(ValueError):
            stats.aggregate([d, d])
        d["trials"][1]["parallel"]["job"] = "a0"
        with self.assertRaises(ValueError):
            stats.aggregate([d])

    def test_wrong_pair_count(self):
        d = self.fixture()
        d["trials"].pop()
        with self.assertRaises(ValueError):
            stats.aggregate([d])


if __name__ == "__main__":
    unittest.main()
