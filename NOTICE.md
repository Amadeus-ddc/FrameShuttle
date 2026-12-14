# 许可与依赖

FrameShuttle · 帧梭 v0.1.0

The FrameShuttle source, examples, documentation and included example illustrations are offered under the GNU General Public License, version 3 or any later version. This software is provided without warranty, including the implied warranties of merchantability or fitness for a particular purpose. See [LICENSE](LICENSE) for the full terms.

项目使用 `GPL-3.0-or-later`。仓库内的三张示例图由自带程序根据参数化几何生成。数值表保留开发版本的匿名测量值。测试用的第三方模型、完整 Blender 工程、系统二进制和驱动组件均未打包。

## 外部组件

- Blender 自带的 Python、bpy 和 NumPy 由使用者在本机安装。Blender 的许可说明见 [Blender FAQ](https://www.blender.org/support/faq/)。
- 外部 Python 环境使用 NumPy、Pillow 和 psutil，依赖清单见 [requirements.txt](requirements.txt)。部分高位深图像对照需要单独安装 FFmpeg。
- 并行启动器通过 Windows API 和 NVIDIA 运行时检查设备状态。GPU 渲染使用本机 Blender 提供的后端。此源码包不含 NVIDIA SDK、PTX、驱动或运行时库。
- 原生模块采用 [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw/releases/tag/20250826) 编译。STL 工具链接使用者提供的 [zlib 1.3.1](https://github.com/madler/zlib/releases/tag/v1.3.1)。发布自行编译的二进制前，请按实际链接和分发的组件另行核对相应许可、署名和源代码要求。
- 本工具独立开发，与 Blender Foundation 及 NVIDIA 无隶属关系。未附带两者的标志或产品安装包。
