# FrameShuttle · 帧梭

**面向 Blender 的首帧加速与批量建模工具集，附独立的 CPU 零件插图工具。**

[English](README.en.md) · [工作原理](docs/architecture.md) · [如何复测](benchmarks/README.md) · [GPL-3.0-or-later](LICENSE)

| 扭结曲面 | 螺旋台阶 | 起伏地形 |
|:---:|:---:|:---:|
| ![扭结曲面](docs/knot.png) | ![螺旋台阶](docs/spiral.png) | ![起伏地形](docs/ridges.png) |

上图由 [Forms.py](examples/Forms.py) 生成几何，再用自带的 STL 工具绘制。三张图都可以在本地[重新生成](#生成首页插图)。

## 它省掉了什么

- **等待启动**。C++ 启动一个空白的后台 Blender，Python 同时核对输入、工作站和依赖环境。通过检查后才打开工程。每次单张任务都使用新进程。
- **重复建模**。把点、面、边和 UV 批量写入 Blender。对规则扫掠网格直接计算邻接关系。重复零件可以共享一份原型。
- **多余的渲染步骤**。只需要不透明零件的正交插图时，直接计算三角形可见区域和像素覆盖。要保留完整材质和光照时，使用 Blender 原有的 Cycles 或 EEVEE。

## 实测结果

下表来自发布前的开发版本。公开版保留了通用路径，调整了可移植性、默认参数和输出目录。实测机器为 Windows x64、Blender 5.3.1、RTX 5070 Laptop 8 GB。

| 工作负载 | 对照 → 加速后 | 适用范围 |
| --- | ---: | --- |
| 69 份工程，单图新进程 | 436.70 → 413.79 秒，少 5.24% | 相对本项目的串行入口。52/69 两轮均更快且严格一致 |
| 7 类参数化模型 | 3.222 → 0.118 秒，27.36× | 对照为逐点实现。与旧数组实现相比为 5.61×，计到对象链接及更新 |
| 44 个 STL 各启一次进程 | 53.80 → 1.69 秒，31.89× | 同类正交插图，42/44 通过全部六项检查 |

这些指标分别计时，不能相乘。首次渲染的收益主要来自缩短启动等待。较大工程组耗时降低 2.94%，画面仍可能有差异。请用自己的工程复测。[逐项数据和失败样本](benchmarks/README.md)包括全部 412 次启动的成对记录。

## 快速开始

这是 **v0.1.0 源码发布包**。用短路径解压到本地可写目录，在目录里打开 PowerShell。可执行文件需在本机编译。

需要 64 位 Windows 和 Python 3.10 或更高版本。验证环境使用 Python 3.10.11。运行 Blender 渲染入口需要安装 Blender、NVIDIA 驱动、NVML 和系统目录里的 `nvidia-smi.exe`。启动器检查第 0 张 NVIDIA 显卡，保留 CPU 设置的渲染任务也会检查显卡是否空闲。

```powershell
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r requirements.txt
python -B benchmarks\summary.py
python -B -m unittest -q GeneralTest ParallelTest ReleaseTest
```

以上步骤可以在没有 Blender 的环境核对统计和运行离线测试。可选的原生模块还没构建时，相关测试会跳过。

### 渲染自己的工程

若 Blender 没有加入 PATH，可用 `$env:BLENDER_EXE` 指向本机的 `blender.exe`。请把示例路径换成自己的路径。只打开可信的本地文件。

不用编译就能运行串行对照。

```powershell
$env:BLENDER_EXE = 'C:\Program Files\Blender Foundation\blender.exe'
python -B FirstNative.py "C:\art\scene.blend" --source-device
```

要使用并行启动，把 [LLVM-MinGW 20250826](https://github.com/mstorsjo/llvm-mingw/releases/tag/20250826) 的 x64 `bin` 加入 PATH，再运行以下命令。

```powershell
python -B build.py
.\ParallelFirst.exe --probe
.\ParallelFirst.exe "C:\art\scene.blend" --source-device
```

也可将工程拖到 `ParallelSaved.cmd`。`--source-device` 保留工程的 CPU 或 GPU 选择，普通 GPU 工程使用 OptiX。省略该选项时，常规 Cycles 工程优先选择 OptiX。建议先保留原设备并与已有成片对比。

- **首次预览**。`FIRST_VIEW` 代表可以先看图，后续仍有检查。
- **最终交付**。等待 `FIRST_READY` 和退出码 0。默认每次在 `general-jobs` 下创建独立目录，`output` 内有主图，`result.json` 内有结果和耗时。
- **退出码**。1 表示失败，2 表示让出工作站、暂停或部分参数错误，3 表示需要复核。看日志确认详情。

### 建模、动画帧和多工程

```powershell
python -B BuildRender.py examples\Relief.py --model-only
python -B BuildRender.py examples\Canopy.py --save-model
python -B AnyBlend.py "C:\art\scene.blend" --frames 1-12,18 --strict-assets
python -B RenderSet.py "C:\art\a.blend" "C:\art\b.blend" --stream --strict-assets
```

`BuildRender.py` 在同一进程中建模和渲染。`--model-only` 只保存可编辑模型。`AnyBlend.py` 可在一次打开工程后处理多帧。`RenderSet.py` 可在同一个后台进程中依次打开清单里的工程，整批结束即退出。电影格式输出逐帧 PNG，音频和视频封装另行处理。

### 生成首页插图

此路径只使用 CPU。准备 [zlib 1.3.1 源码](https://github.com/madler/zlib/releases/tag/v1.3.1) 和 LLVM-MinGW，传入含 `zlib.h` 的源码目录。生成的程序可以直接绘制本地 STL。

```powershell
python -B build.py --stl "C:\src\zlib-1.3.1"
python -B examples\gallery.py gallery
.\FacetFirst\build\FacetPrint.exe "C:\art\part.stl" --area --out "C:\art\part.png"
```

每次传入新的输出文件或目录。插图支持实体遮挡、三色分面和透明背景。贴图、反射、透明材质、投影和景深需要完整的场景渲染。

## 使用边界

- Blender 安装盘和输出盘各需超过 6 GiB 可用空间。工作站忙时会拒绝或中断本次任务。`--strict` 会在检测到其他 Blender 进程时退出。空白窗口例外只匹配测试过的窗口标题。
- `python -B Flag.py pause` 请求暂停当前目录的作业。`python -B Flag.py resume` 只解除暂停。已中断的任务需要重新提交缺失部分。
- 启动器禁用工程自动脚本并隔离部分输出节点。依赖插件、脚本、多视图、复杂缓存或其他文件输出的工程，请先核对能否完整交付。构建器脚本具有本机 Python 权限。
- 只分享清洁的源码目录。运行日志、作业文件和本机缓存可能含绝对路径、素材信息及成片。
- 本项目为独立工具集。发行包不包含 Blender、NVIDIA 组件、第三方预编译库、生产素材或项目专用镜头脚本。参见[依赖和许可](NOTICE.md)。

## 许可

FrameShuttle 采用 GNU 通用公共许可证第 3 版或任何更高版本，标识为 `GPL-3.0-or-later`。完整条款见 [LICENSE](LICENSE)。
