# FrameShuttle

[中文](README.md) · [Benchmark data](benchmarks/README.md) · [License](LICENSE)

FrameShuttle is a Windows toolkit for Blender workflows. It overlaps startup with input checks, batches procedural geometry, and includes a separate CPU renderer for flat orthographic illustrations of STL parts. Blender still renders full scenes through Cycles or EEVEE.

| Swept knot | Spiral | Terrain |
|:--:|:--:|:--:|
| ![Knot](docs/knot.png) | ![Spiral](docs/spiral.png) | ![Terrain](docs/ridges.png) |

All three images come from [parametric examples](examples/Forms.py) and the CPU illustration tool.

## Results from the development build

| Task | Measurement | What was checked |
| --- | --- | --- |
| Launch a new process for one image | 436.70 s → 413.79 s across 69 files, 5.24% less time | 52 of 69 projects were faster with strict output agreement in both orders |
| Generate and link seven families of meshes | 27.36× over scalar generation, 5.61× over the older array implementation | Four trials per method per shape. Timings exclude the readback audit and rendering |
| Illustrate 44 STL files in separate processes | 53.80 s → 1.69 s, 31.89× | 42 of 44 met all six quality checks. Flat opaque surfaces only |

The launch baseline is this toolkit's sequential controller, `FirstNative.py`. Rendering and writing images took 258.54 s vs 258.29 s in the main study. Expect smaller gains on long renders. Only 10 of 22 larger scenes were faster with strict agreement in both orders. Some images varied even across baseline repeats.

The CSV files are historical measurements, stripped of paths and project identifiers. The public source adapts the development build for distribution. Run `python -B benchmarks\summary.py --json` to recompute statistics. The data includes 276 main launches and 136 supplementary launches with overlapping inputs.

## Start with a fresh source directory

Use a short writable path on a local drive. Native builds target Windows x64. The development machine used CPython 3.10.11, Blender 5.3.1 and an NVIDIA RTX 5070 Laptop GPU. Python in Blender is separate from the controller environment.

```powershell
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r requirements.txt
python -B -m unittest -q GeneralTest ParallelTest ReleaseTest
python -B benchmarks\summary.py
```

The tests run offline. Tests for optional native targets skip until those targets are built. To build, put [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw/releases/tag/20250826) on PATH. The build refuses to overwrite an existing target.

```powershell
python -B build.py --launcher --cpu
.\ParallelFirst.exe --probe
```

Set `BLENDER_EXE` to the absolute path of your Blender executable if needed. Rendering through Blender requires NVML and the Windows system copy of `nvidia-smi.exe`, even with CPU rendering selected. The launcher checks GPU 0 and requires more than 6 GiB of free space on each of the Blender and output drives. It yields to other projects and busy devices. Add `--strict` to reject any other Blender process.

## Render a trusted scene

```powershell
.\ParallelFirst.exe "C:\art\scene.blend" --source-device
python -B AnyBlend.py "C:\art\scene.blend" --frames 4-12,17 --strict-assets
python -B BuildRender.py examples\Relief.py --model-only
python -B RenderSet.py "C:\art\a.blend" "C:\art\b.blend" --stream --strict-assets
```

`--source-device` preserves the saved CPU/GPU choice. Compatible GPU scenes use OptiX. Without that flag the launcher prefers OptiX for ordinary Cycles scenes. Save the project at the desired frame before using the single-image launcher. For an alternative that requires no compiler, run `python -B FirstNative.py "C:\art\scene.blend" --source-device`.

`FIRST_VIEW` is provisional. For delivery require `FIRST_READY` and exit code 0. Inspect the independent job folder under `general-jobs`. A successful job verifies delivery integrity. Check visual fidelity against your reference before shipping.

Test your own file with `python -B ParallelBenchmark.py --plan "C:\art\scene.blend"`. Replace `--plan` with `--out "$env:TEMP"` to perform four real renders in alternating order. Use `--source-device` on the benchmark to keep both sides on the saved CPU/GPU policy.

Use `python -B Flag.py pause` to request a pause. The `resume` action clears that directory's flag. Resubmit unfinished work explicitly. Treat job folders, caches and logs as private. Only run trusted scenes and builder scripts. A builder has the permissions of the current user. Automatic scene scripts are disabled. Extra file output nodes are isolated, and video formats produce PNG frames without audio.

## Reproduce the gallery on CPU

Supply your own local [zlib 1.3.1 source tree](https://github.com/madler/zlib/releases/tag/v1.3.1). This route works without Blender or an NVIDIA GPU.

```powershell
python -B build.py --stl "C:\src\zlib-1.3.1"
python -B examples\gallery.py gallery
.\FacetFirst\build\FacetPrint.exe "C:\art\part.stl" --area --out "C:\art\new.png"
```

The illustrator computes visibility and pixel coverage directly from triangles. It cannot reproduce the materials, lighting, reflections, shadows or post-processing of a full scene.

FrameShuttle is distributed under the GNU General Public License, version 3 or any later version. See [LICENSE](LICENSE) and [dependency notes](NOTICE.md).
