# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests. Never starts Blender, changes user settings or reserves the GPU."""

import sys
import unittest
import tempfile
import math
import inspect

sys.dont_write_bytecode = True
from pathlib import Path
from types import SimpleNamespace as Bag

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "general"))
from features import parse_frames, atomic
import plan
import sampling
import host
import numpy as np
from PIL import Image


def scene():
    return Bag(
        name="任意 Ω",
        compositing_node_group=None,
        sequence_editor=None,
        render=Bag(
            engine="CYCLES",
            use_compositing=True,
            use_multiview=False,
            use_motion_blur=False,
            use_sequencer=True,
            image_settings=Bag(file_format="PNG", color_mode="RGB", compression=91),
            use_freestyle=False,
            use_render_cache=False,
            use_stamp=False,
            resolution_percentage=100,
            resolution_x=3001,
            resolution_y=1991,
            use_persistent_data=True,
        ),
        cycles=Bag(
            device="CPU",
            samples=288,
            denoiser="OPENIMAGEDENOISE",
            sampling_pattern="TABULATED_SOBOL",
            use_denoising=True,
            denoising_use_gpu=False,
            adaptive_min_samples=4,
            use_adaptive_sampling=True,
            adaptive_threshold=0.04,
            seed=31,
            use_auto_tile=True,
            tile_size=1024,
            shading_system=False,
            time_limit=0,
            use_sample_subset=False,
            use_guiding=False,
        ),
        view_layers=[
            Bag(
                use=True,
                use_pass_combined=True,
                use_pass_normal=True,
                cycles=Bag(use_denoising=True),
                aovs=[],
                material_override=None,
                lightgroups=[],
                samples=0,
                is_property_readonly=lambda k: False,
            )
        ],
    )


def job(volume=False, free=6681):
    return dict(
        has_volume=volume, gpu=dict(free=free, total=8192, used=8192 - free), memory_gib=10.0
    )


class Decisions(unittest.TestCase):
    def test_independent_of_project(self):
        a = scene()
        b = scene()
        b.name = "另一项目"
        b.frame_current = 987
        b.file = "a.blend"
        self.assertEqual(plan.apply(a, job(), 1), plan.apply(b, job(), 1))
        self.assertEqual(a.cycles.samples, 288)
        self.assertEqual(a.cycles.seed, 31)
        self.assertEqual(a.cycles.tile_size, 3001)
        self.assertEqual(a.render.image_settings.compression, 15)
        self.assertFalse(a.view_layers[0].use_pass_normal)
        self.assertFalse(
            set(inspect.signature(plan.decide).parameters)
            & {"file", "name", "source", "frame", "project", "folder", "hash"}
        )

    def test_portrait(self):
        s = scene()
        s.render.resolution_y = 4097
        self.assertEqual(plan.apply(s, job(free=8100), 1)["tile"], 4097)

    def test_motion_separate_preserves_depth(self):
        s = scene()
        s.render.use_motion_blur = True
        s.view_layers[0].use_pass_z = True
        self.assertTrue(plan.combined_target(s, drop_passes=False))
        self.assertFalse(plan.combined_target(s))
        result = plan.apply(s, job(), 1)
        self.assertEqual(result["dropped_passes"], [])
        self.assertTrue(s.view_layers[0].use_pass_z)
        self.assertTrue(s.view_layers[0].use_pass_normal)
        s.compositing_node_group = Bag(nodes=[object()])
        self.assertFalse(plan.combined_target(s, drop_passes=False))

    def test_grease_pencil_preserves_depth(self):
        for kind in ("GPENCIL", "GREASEPENCIL"):
            s = scene()
            s.objects = [Bag(type=kind)]
            s.view_layers[0].use_pass_z = True
            self.assertFalse(plan.combined_target(s, drop_passes=False))
            self.assertEqual(plan.apply(s, job(), 1)["dropped_passes"], [])
            self.assertTrue(s.view_layers[0].use_pass_z)

    def test_volume(self):
        self.assertEqual(plan.apply(scene(), job(True), 1)["tile"], 1024)
        self.assertEqual(plan.apply(scene(), dict(job(True), tiles="whole"), 1)["tile"], 3001)
        self.assertEqual(plan.apply(scene(), dict(job(), tiles="source"), 1)["tile"], 1024)

    def test_memory(self):
        for e in (job(free=1400), dict(job(), memory_gib=3.5)):
            v = plan.apply(scene(), e, 9)
            self.assertFalse(v["persist"] or v["use_gpu_oidn"])
            self.assertEqual(v["tile"], 1024)

    def test_sequence(self):
        s = scene()
        v = plan.apply(s, job(), 4)
        self.assertTrue(v["persist"])
        self.assertTrue(s.view_layers[0].use_pass_normal)
        self.assertFalse(plan.apply(scene(), dict(job(), no_persistent_data=True), 4)["persist"])

    def test_keep_channels(self):
        for k in ("use_freestyle", "use_render_cache", "use_stamp", "use_multiview"):
            s = scene()
            setattr(s.render, k, True)
            self.assertFalse(plan.combined_target(s))
        for k in (
            "aovs",
            "lightgroups",
            "use_pass_cryptomatte_object",
            "use_pass_cryptomatte_asset",
            "use_pass_cryptomatte_material",
            "material_override",
        ):
            s = scene()
            setattr(s.view_layers[0], k, [1])
            self.assertFalse(plan.combined_target(s))

    def test_nodes(self):
        s = scene()
        s.compositing_node_group = Bag(nodes=[1])
        self.assertFalse(plan.combined_target(s))
        s = scene()
        s.sequence_editor = Bag(strips=[1])
        self.assertFalse(plan.combined_target(s))
        s = scene()
        s.view_layers.append(scene().view_layers[0])
        self.assertFalse(plan.combined_target(s))
        for fmt in ("OPEN_EXR", "OPEN_EXR_MULTILAYER", "unknown"):
            s = scene()
            s.render.image_settings.file_format = fmt
            self.assertFalse(plan.combined_target(s))

    def test_sampling(self):
        s = scene()
        self.assertEqual(sampling.adjusted(s, "source", None), {})
        sampling.adjusted(s, "fine", None)
        self.assertEqual(s.cycles.samples, 576)
        self.assertEqual(s.cycles.adaptive_min_samples, 16)
        self.assertAlmostEqual(s.cycles.adaptive_threshold, 0.04 / math.sqrt(2))
        s = scene()
        sampling.adjusted(s, "final", None)
        self.assertEqual(s.cycles.samples, 864)
        s = scene()
        sampling.adjusted(s, "reference", 9918)
        self.assertEqual(
            (s.cycles.samples, s.cycles.use_adaptive_sampling, s.cycles.seed), (2304, False, 9918)
        )

    def test_balanced_sampling(self):
        for cap, denoise, budget in (
            (1, True, 2),
            (7, True, 14),
            (8, True, 10),
            (16, True, 20),
            (19, True, 24),
            (19, False, 38),
            (32, False, 64),
            (33, False, 42),
            (500, False, 625),
        ):
            s = scene()
            s.cycles.samples = cap
            s.cycles.use_denoising = denoise
            original = sampling.adjusted(s, "balanced", None)
            self.assertEqual(
                (original["samples"], s.cycles.samples, s.cycles.seed), (cap, budget, 31)
            )
            self.assertEqual(s.cycles.use_denoising, denoise)
            self.assertEqual(s.cycles.adaptive_min_samples, min(budget, 16))
            self.assertAlmostEqual(
                s.cycles.adaptive_threshold, 0.04 / math.sqrt(2 if budget == cap * 2 else 1.25)
            )

    def test_balanced_no_adaptive_override(self):
        s = scene()
        s.cycles.adaptive_min_samples = 0
        s.cycles.adaptive_threshold = 0
        sampling.adjusted(s, "balanced", None)
        self.assertEqual(
            (s.cycles.samples, s.cycles.adaptive_min_samples, s.cycles.adaptive_threshold),
            (360, 0, 0),
        )
        s = scene()
        s.cycles.time_limit = 1
        with self.assertRaises(ValueError):
            sampling.adjusted(s, "balanced", None)
        s = scene()
        s.cycles.use_adaptive_sampling = False
        sampling.adjusted(s, "balanced", None)
        self.assertEqual(
            (
                s.cycles.use_adaptive_sampling,
                s.cycles.adaptive_min_samples,
                s.cycles.adaptive_threshold,
            ),
            (False, 4, 0.04),
        )

    def test_reject_conflicts(self):
        for k in ("time_limit", "use_sample_subset"):
            s = scene()
            setattr(s.cycles, k, 1)
            with self.assertRaises(ValueError):
                sampling.adjusted(s, "fine", None)
        s = scene()
        s.view_layers[0].samples = 10
        with self.assertRaises(ValueError):
            sampling.adjusted(s, "final", None)

    def test_frame_lists(self):
        self.assertEqual(parse_frames("current", -1, 1, 3), [-1])
        self.assertEqual(parse_frames("all", 9, -2, 5, 2), [-2, 0, 2, 4])
        self.assertEqual(parse_frames("-2-2x2，3,0", 1, 1, 2), [-2, 0, 2, 3])
        for spec in ["1-4x0", "321ABC", "2-1", "1,", "99999999", "+33"]:
            with self.assertRaises(ValueError):
                parse_frames(spec, 1, 1, 5)


class SurfaceModel(unittest.TestCase):
    def test_generated_connectivity(self):
        import ProfileSweep as p

        t = np.arange(15) * np.pi * 2 / 15
        path = np.stack([np.cos(t), np.sin(t), 0.1 * np.sin(3 * t)], axis=1)
        for flags in (dict(closed=True), dict(caps=True), dict()):

            def collect(name, xyz, corners, offsets, _adjacency, **kwargs):
                edge, idx = _adjacency
                nxt = np.roll(corners, -1)
                nxt[offsets[1:] - 1] = corners[offsets[:-1]]
                self.assertTrue(np.array_equal(np.min(edge, axis=1)[idx], np.minimum(corners, nxt)))
                self.assertTrue(np.array_equal(np.max(edge, axis=1)[idx], np.maximum(corners, nxt)))
                self.assertEqual(len(kwargs["material_ids"]), len(offsets) - 1)
                return "connected"

            target = Bag(_mesh=collect)
            self.assertEqual(
                p.make_mesh(
                    target,
                    "Sweep",
                    path,
                    0.02,
                    sides=7,
                    materials=("A", "B"),
                    side_material=1,
                    backend="numpy",
                    **flags,
                ),
                "connected",
            )
        fallback = Bag(mesh=lambda label, *args, **kwargs: label)
        self.assertEqual(p.make_mesh(fallback, "Default", path, 0.03), "Default")

    def test_tube(self):
        import ProfileSweep as p

        path = np.array([[0.0, 0, 0], [0.0, 0, 1.0], [0.0, 0, 3.0]])
        m = p.sweep(path, 2, sides=12, up=(1.0, 0.0, 0.0), caps=True, backend="numpy")
        np.testing.assert_allclose(m.vertices[0], [2.0, 0.0, 0.0])
        self.assertEqual(m.offsets[-1], 120)
        self.assertEqual(len(m.smooth), 26)
        self.assertFalse(m.smooth[-1])
        self.assertEqual(m.uv.shape, (120, 2))

    def test_closed_transports(self):
        import ProfileSweep as p

        t = np.arange(211) * np.pi * 2.0 / 211
        x = np.stack((np.cos(t), np.sin(t), 0.11 * np.cos(3 * t)), axis=1)
        axis, u, v, d = p.frames(x, closed=True)
        np.testing.assert_allclose(np.cross(u, v), axis, atol=1e-12, rtol=1e-12)
        self.assertEqual(d.shape, (1, 212))
        self.assertEqual(d[0, -1], 1.0)
        self.assertRaises(ValueError, p.sweep, x, caps=True, closed=True)

    def test_sweep_invalid(self):
        import ProfileSweep as p

        for x in [np.zeros((2, 3)), np.array([[0, 0, 0], [1, 0, 0], [0, 0, 0]])]:
            self.assertRaises(ValueError, p.sweep, x, backend="numpy")
        self.assertRaises(ValueError, p.sweep, [[0, 0, 0], [1, 2, 3]], radius=-1)

    def test_bound_native(self):
        import ProfileSweep as p

        if not (ROOT / "general/bin/profile.dll").is_file() or sys.platform != "win32":
            self.skipTest("optional CPU implementation")
        y = np.linspace(0.0, 2.0, 154)
        x = np.array([np.stack((np.cos(2 * y + t), np.sin(y), y + t), axis=1) for t in range(11)])
        a = p.sweep(x, tilt=np.cos(3 * y), caps=True, backend="numpy")
        for workers in (1, 4):
            b = p.sweep(x, tilt=np.cos(3 * y), caps=True, backend="native", workers=workers)
            self.assertEqual(b.backend, "native")
            np.testing.assert_allclose(a.vertices, b.vertices, atol=1.0e-6)
            np.testing.assert_allclose(a.uv, b.uv, atol=1.0e-6)
            for field in ("offsets", "corners", "smooth"):
                np.testing.assert_array_equal(getattr(a, field), getattr(b, field))


class SetFlow(unittest.TestCase):
    def exercise(self, mode):
        import stream_set
        import threading
        import time
        import contextlib
        import io
        import assets
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as d:
            folder = Path(d).resolve()
            release = threading.Event()
            files = [folder / ("single " + str(i) + ".blend") for i in range(2)]
            for f in files:
                f.write_bytes(b"input-" + f.stem.encode())
            (folder / "output").mkdir()
            spec = dict(
                id=folder.name,
                source=str(files[0]),
                sha256=host.digest(files[0]),
                pause=str(folder / "STOP"),
                wait_admission=False,
                t0=time.perf_counter(),
                backend="auto",
                memory="normal",
                quality="source",
            )
            meta = {}

            def wait(test, observe):
                end = time.perf_counter() + 6
                while not test():
                    if time.perf_counter() > end:
                        raise AssertionError("missing stream signal")
                    observe()
                    time.sleep(0.005)

            def stage(cmd, label, monitor, observe):
                self.assertEqual(cmd[0].name, "series.py")
                batch = host.read(folder / "job.json")
                self.assertTrue(batch["streaming"])
                for seq, key in enumerate(batch["items"]):
                    item = folder / "output" / key
                    signal = item / "job.json"
                    wait(signal.is_file, observe)
                    task = host.read(signal)
                    self.assertEqual(task["sha256"], host.digest(files[seq]))
                    img = item / "output/scene.png"
                    Image.new("RGB", (4, 5), (12, 45, 77)).save(img)
                    deps = dict(
                        static=0,
                        packed=0,
                        items=[],
                        missing=[],
                        unverified=[],
                        metadata_sha256="0" * 64,
                    )
                    atomic(item / "dependencies.json", deps)
                    atomic(
                        item / "scene.json",
                        dict(open_s=0.0, selected=[1], dependencies=assets.summary(deps)),
                    )
                    atomic(
                        item / "worker.json",
                        dict(
                            backend="auto",
                            id=key,
                            frames=[dict(frame=1, file=img.name, bytes=img.stat().st_size)],
                        ),
                    )
                    atomic(
                        item / "finished.json",
                        dict(
                            id=key,
                            index=seq + 1,
                            child_s=0.0,
                            ready_s=time.perf_counter() - spec["t0"],
                        ),
                    )
                    wait((item / "result.json").is_file, observe)
                    if not seq:
                        self.assertFalse((folder / "output/0002/job.json").exists())
                        if mode == "late_source":
                            files[0].write_bytes(b"changed source")
                        if mode == "late_image":
                            img.write_bytes(b"changed image")
                        if mode == "interrupt":
                            raise host.guard.Busy("pause")
                        if mode == "changed":
                            files[1].write_bytes(b"written while waiting")
                        release.set()

            orig = stream_set.scan

            def blocking(src, stop):
                end = time.perf_counter() + 6
                while not release.wait(0.005):
                    if stop.is_set():
                        return None
                    if time.perf_counter() > end:
                        raise ValueError("input scheduling timeout")
                return orig(src, stop)

            with (
                patch.object(stream_set, "scan", blocking),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                try:
                    stream_set.launch(
                        spec, [stream_set.HERE / "inside.py"], stage, meta, folder, files, False
                    )
                except host.guard.Busy:
                    if mode != "interrupt":
                        raise
                    self.assertEqual(meta["verified_count"], 1)
                    return
                except (ValueError, OSError) as e:
                    if mode not in ("late_source", "late_image", "changed"):
                        raise
                    self.assertNotIn("timeout", str(e))
                    self.assertNotEqual(meta.get("status"), "complete")
                    return
            self.assertEqual(mode, "normal")
            self.assertEqual(meta["verified_count"], 2)
            self.assertEqual(meta["status"], "complete")
            self.assertGreaterEqual(meta["first_verified_s"], meta["first_item_s"])

    def test_early_receipt(self):
        self.exercise("normal")

    def test_partial_success(self):
        self.exercise("interrupt")

    def test_next_input_changes(self):
        self.exercise("changed")

    def test_late_source_changes(self):
        self.exercise("late_source")

    def test_late_output_changes(self):
        self.exercise("late_image")


class FactoryFiles(unittest.TestCase):
    def test_original_digest_and_manifest(self):
        import boot_verification as bv
        import os
        import hashlib
        import tempfile

        with tempfile.TemporaryDirectory() as sandbox:
            d = Path(sandbox).resolve()
            folder = d / "p"
            c = folder / "package"
            c.mkdir(parents=True)
            method = {}
            for i in range(9):
                source = d / ("s%d.py" % i)
                source.write_bytes(b"a=4")
                entry = c / ("s%d.pyc" % i)
                entry.write_bytes(b"bytecode")
                frag = source.stat()
                method[str(entry.relative_to(folder))] = [
                    str(source),
                    hashlib.sha256(b"bytecode").hexdigest(),
                    frag.st_mtime_ns,
                    3,
                    hashlib.sha256(b"a=4").hexdigest(),
                ]
            check = lambda: bv.verify(folder, dict(method))
            self.assertTrue(check())
            source.write_bytes(b"a=9")
            os.utime(source, ns=(frag.st_atime_ns, frag.st_mtime_ns))
            self.assertEqual(source.stat().st_mtime_ns, frag.st_mtime_ns)
            self.assertFalse(check())
            source.write_bytes(b"a=4")
            os.utime(source, ns=(frag.st_atime_ns, frag.st_mtime_ns))
            self.assertTrue(check())
            entry.write_bytes(b"changed!")
            self.assertFalse(check())
            entry.write_bytes(b"bytecode")
            self.assertTrue(check())
            extra = folder / "unlisted"
            extra.write_bytes(b"")
            self.assertFalse(check())
            extra.unlink()
            entry.unlink()
            self.assertFalse(check())


class FullImageMetrics(unittest.TestCase):
    def test_exact(self):
        import fast_measure
        import pixelcheck

        rng = np.random.default_rng(611)
        for h, w in [(8, 16), (15, 18), (128, 128), (129, 257), (257, 145), (72, 2051)]:
            a, b = rng.integers(0, 256, (2, h, w, 4), dtype=np.uint8)
            for candidate in (a, b, a[:, ::-1]):
                self.assertEqual(
                    pixelcheck.metrics(candidate, a), pixelcheck.numpy_metrics(candidate, a)
                )
            self.assertIsNone(fast_measure.compute(a.astype("u2"), b.astype("u2")))
            self.assertIsNone(fast_measure.compute(np.asfortranarray(a), b))
            if fast_measure.load() is not None:
                self.assertEqual(fast_measure.compute(a, b, 1), fast_measure.compute(a, b, 8))

    def test_maximum_choice(self):
        import pixelcheck

        a = np.zeros((24, 650, 4), dtype="u1")
        b = a.copy()
        b[1, 8, 0] = 55
        b[0, 600, 1:] = 55
        q = pixelcheck.metrics(a, b)
        self.assertEqual(q["max_xy_channel"], [600, 0, 1])
        self.assertEqual(q["over8_bounds"], (8, 0, 600, 1))
        self.assertEqual(q, pixelcheck.numpy_metrics(a, b))

    def test_store_and_digest(self):
        from pair_reader import CheckedPairs
        import pixelcheck
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files = []
            for i in range(3):
                p = root / ("%s.png" % i)
                Image.new("RGBA", (91, 162), (10, 12, 19 * i, 255)).save(p)
                files.append(p)
            s = CheckedPairs(2 * 91 * 162 * 4)
            for i in range(3):
                a, b = files[i], files[0]
                q = s.compare(a, b, host.digest(a), host.digest(b))
                self.assertEqual(q, pixelcheck.pair(a, b))
                self.assertLessEqual(s.used, s.limit)
            self.assertEqual(len(s.frames), 2)
            s.clear()
            self.assertFalse(s.frames)
            self.assertEqual(s.used, 0)


class LinearHDR(unittest.TestCase):
    def test_unbounded_values(self):
        from hdrcheck import moments

        a = np.zeros((258, 23, 4), np.float32)
        b = a.copy()
        b[:, :, 0] = a[:, :, 0] = 350.0
        b[128, 8, 0] = 351.0
        b[257, 22, 3] = -0.002
        b[257, 22, 1] = -7.5
        q = moments(b, a)
        self.assertEqual(q["maximum"], 7.5)
        self.assertEqual(q["pixels_over8"], 2)
        self.assertEqual(q["max_xy_channel"], [22, 257, 1])
        self.assertEqual(q["over8_bounds"], (8, 128, 22, 257))
        self.assertEqual(q["max_change_8bit"], 7.5 * 255)
        self.assertAlmostEqual(q["mse"], (1 + 7.5**2) / (258 * 23 * 3))
        self.assertGreater(q["alpha_maximum"], 0.0)
        self.assertEqual(q["units"], "stored_float")

    def test_flat_and_invalid(self):
        from hdrcheck import moments

        for t in ("f2", "f4"):
            a = np.ones((3, 5, 4), dtype=t)
            q = moments(a, a)
            self.assertEqual(q["ssim"], 1.0)
            self.assertEqual(q["identical_pixels"], 1.0)
            a[0, 1, 3] = np.inf
            with self.assertRaises(ValueError):
                moments(a, a)
        with self.assertRaises(ValueError):
            moments(a, np.zeros((3, 5, 4), "f2"))


class ProcessorTrace(unittest.TestCase):
    def test_gpu_label_is_not_a_render_observation(self):
        from processor_log import configuration, decision

        for engine, device, kind, enabled, override, out in [
            ("CYCLES", "GPU", "NONE", "source", False, "CPU_DEFAULT"),
            ("CYCLES", "CPU", "OPTIX", "source", False, "CPU"),
            ("CYCLES", "GPU", "OPTIX", "source", False, "PROJECT"),
            ("CYCLES", "GPU", "OPTIX", "adapter", True, "CUDA"),
            ("CYCLES", "GPU", "OPTIX", "adapter", False, "OPTIX"),
            ("BLENDER_EEVEE", None, None, "source", False, "BLENDER_EEVEE"),
        ]:
            config = configuration(engine, device, kind, enabled, override)
            self.assertEqual(config["selection"], out)
            self.assertEqual(
                decision({}, dict(backend="auto", frames=[dict(processor=config)])), out
            )
        self.assertEqual(decision({}, dict(backend="compile", frames=[])), "NO_RENDER")
        self.assertEqual(decision({}, dict(backend="independent", frames=[{}])), "INDEPENDENT")
        self.assertEqual(decision({}, dict(backend="auto", frames=[{}])), "UNVERIFIED")

    def test_board_power_alone(self):
        from processor_log import eligibility, usage

        for power, span, mode, ok in [
            (0, 1.0, "OPTIX", False),
            (None, 1.0, "OPTIX", False),
            (14, 0.71, "OPTIX", False),
            (21, 0.94, "CPU_DEFAULT", False),
            (47, 0.92, "PROJECT", False),
            (62, 0.89, "CUDA", True),
        ]:
            item = usage({"worker": dict(seconds=1.0, peak_utilization=power, sampled_s=span)})
            self.assertEqual(eligibility(mode, item), ok)
        self.assertEqual(usage({})["status"], "no_stage")


if __name__ == "__main__":
    unittest.main()
