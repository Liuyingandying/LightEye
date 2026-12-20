# 光眼 · LightEye

### 开源 AI 光学设计平台

> 我们相信，光学设计不应因昂贵的软件、复杂的工具和专业知识的壁垒而遥不可及。
>
> 我们希望借助人工智能与开放科学的力量，让更多人能够探索光学、理解光学，并创造属于自己的光学系统。
>
> 我们将持续开放自己的研发成果，邀请每一位怀抱好奇心的探索者，共同推动智能光学设计的发展。
>
> **For everyone who dreams in light.**
>
> **献给每一位追逐光的人。**

| 项目 | 光眼 · LightEye |
| --- | --- |
| 创作者 | [Liuyingandying](https://github.com/Liuyingandying) · [HyuN-wwy](https://github.com/HyuN-wwy) |
| 源码许可 | [Apache License 2.0](LICENSE) |
| 版本 | 3.0.0 · 2026-12-20 |

从一份成像要求出发，光眼把设计契约、初始处方、光线追迹结果和每次修改放在同一个项目里。Z Code Harness 主导设计，研究者可以沿着每一版处方核对像质变化和工程风险。

[English](README_EN.md) · [下载 Windows 版](https://github.com/Liuyingandying/LightEye/releases/tag/v3.0.0) · [使用指南](USER_GUIDE.md) · [研发报告 PDF](docs/report/LightEye_Research_Report.pdf) · [Word](docs/report/LightEye_Research_Report.docx) · [案例复现](REPRODUCIBILITY.md)

![光眼成像分析工作台](docs/media/workbench.png)

公开的 50 mm 三片式样例由 Optiland 计算。下图展示逐频读取 MTF、放大曲线、查看三色点列和畸变。场曲、波前网格和三维追迹数据缺失时，界面会标明缺项。

![光眼真实操作演示](docs/media/demo.gif)

## 能做什么

- **Agent 主导的自主设计。** Design Contract 记录指标单位、参数来源、假设与待核验条件。Harness 为每个任务提供独立目录、协议会话、事件记录、恢复、候选和设计交付。
- **互补式初始结构。** 根据任务调用有权使用的本地处方索引、互联网公开资料和自主计算生成候选。知识库缺失或断网时要求 Agent 如实报告边界并继续一阶设计。
- **同口径候选评价。** 在相同光线采样、预算及工艺输入下，综合指标偏差、有效光线、优化改善、结构自由度、工程冲突和敏感性。用 Pareto 比较保留不同取舍，最终由 Harness 结合工程审查作出选择。
- **专项优化与设计复核。** 从用户所选设计快照创建专属 Z Code 任务、保留原文件并对比优化前后指标。
- **双光学引擎。** 分别适配本机持证的 Ansys Zemax OpticStudio / ZOS-API，以及独立 CPython 环境下的 Optiland。分析结果明示计算引擎和缺项。
- **成像分析和可视化。** 结构、MTF、Spot Diagram、Ray Fan、wavefront、场曲、畸变和照度均从真实载荷显示。支持版本查看、对照和常用导出。
- **模型设置与使用量。** 从 Z Code App Server 协议发现支持能力、保存思考强度偏好、汇总有来源的真实 usage 事件，分别标记不完整或估算数据。
- **并行项目管理。** 项目、会话、任务和分析数据各自隔离，分组和归档不删除用户资产。

## 可复现的公开案例

| 系统 | 可以核验的结果 | 证据 |
| --- | --- | --- |
| LE50 Cooke 型三片物镜 | 50 mm、F/5，最差视场多色 RMS 光斑半径从 442.19 降到 26.55 μm | [初始 ZMX](resources/sample_data/cooke_triplet/versions/20261104_214627_baseline/model.zmx) · [优化 ZMX](resources/sample_data/cooke_triplet/versions/20261104_214644_optimized/model.zmx) · [SciPy 优化与 Optiland 复算](examples/README.md) |
| 80 mm 机器视觉物镜 | 三轮最差 RMS 为 13.4133、7.8600、7.2200 μm。综合优化后总长较专项版增加 3.06 mm | [历史仿真摘要](examples/mv80.csv) |
| 内窥镜物镜 | 三轮候选的 S4–S5 边缘间距均为负，存在表面相交 | [几何失效复核](examples/endoscope.csv) |

![LE50 优化结构及子午光路](resources/sample_data/cooke_triplet/versions/20261104_214644_optimized/images/layout_cross_section.png)

LE50 使用 10 mm 入瞳，半视场为 0°、14°、20°，波长为 480、550、650 nm。图示为 550 nm 子午光路。其余两例提供历史指标、模型散列及[复核脚本](docs/report/verify_results.py)，原始处方未获明确再分发许可。这些数值来自仿真和几何计算，尚无实物验收。

[处方台账](docs/data/README.md)覆盖 2,257 项历史资料，提供 299 份有再分发依据的处方、其余 1,958 项来源索引及[本地导入工具](tools/import_prescriptions.py)。独立创作的 LE50 另有[单独清单](resources/sample_data/manifest.csv)。

## 快速开始

在 Windows 安装 Python 3.13 x64 后，下载 [LightEye 3.0.0 Release 安装程序](https://github.com/Liuyingandying/LightEye/releases)并先核对 SHA-256。首次运行如需下载 Python 依赖，将先向用户说明并征求许可。光学引擎、Z Code CLI、模型供应商、玻璃资料目录和授权由使用者分别配置。

如从源码运行，打开仓库根目录的 PowerShell：

~~~powershell
py -3.13 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install --only-binary=:all: -r installer/requirements.txt
& $python -X utf8 main.py
~~~

没有配置模型也可以浏览案例和程序。执行真实 Zemax 项目需独立合法安装和授权 OpticStudio。运行 LE50 光学复算需单独安装 Optiland 并指定解释器。见[详细安装指南](BUILD.md)。

先打开 **Cooke Triplet 50 mm · Demo → 高级光学视图 → 成像分析**。需要自主设计时，安装 Node.js 和 Z Code，在 **对话 → 供应商与模型** 添加获授权的接口和模型。确认计费及数据范围后再发起任务。光眼保留原 Optical Design Assistant（ODA）的工作区、设置与协议标识。[版本历史](CHANGELOG.md)记录从 ODA 到光眼的演进。

## 系统构成

~~~mermaid
flowchart LR
  S[需求输入与 Design Contract] --> W[LightEye 桌面工作台]
  W <-->|本机 Qt WebChannel| D[项目数据与分析版本]
  W --> H[Z Code Harness]
  H <-->|Z Code App Server · stdio| A[Z Code Agent 主导设计与决策]
  A --> T[隔离任务目录与光学工具]
  T --> Z[本机持证 Zemax / ZOS-API]
  T --> O[Optiland 独立计算环境]
  Z --> V[候选复核 · 评价 · 工程审查]
  O --> V
  V --> D
~~~

参见[系统架构](ARCHITECTURE.md)、[工程判断边界](resources/copilot/studio/ENGINEERING.md)与[专业 Agent 工作流](resources/copilot/STUDIO.md)。

## 文档

| 指引 | 内容 |
| --- | --- |
| [README_EN.md](README_EN.md) | 英文项目简介与快速开始 |
| [USER_GUIDE.md](USER_GUIDE.md) | 用户交互、用量和光学分析 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Harness、数据、双引擎及设计筛选 |
| [DEVELOPMENT.md](DEVELOPMENT.md) | 环境、依赖与测试 |
| [BUILD.md](BUILD.md) | Windows 安装器、构建和部署 |
| [REPRODUCIBILITY.md](REPRODUCIBILITY.md) | LE50 案例真实引擎复算 |
| [来源和数据许可](docs/data/README.md) | 公开处方、索引、导入工具 |
| [正式研发报告](docs/report/LightEye_Research_Report.pdf) | PDF 及可编辑 DOCX |

## 共同创建与维护

光眼的共同创作者为 [**Liuyingandying**](https://github.com/Liuyingandying) · [**HyuN-wwy**](https://github.com/HyuN-wwy)。详见[创作者名单](AUTHORS.md)和[引用信息](CITATION.cff)。

期待光学设计专业人士、学生、研究者、软件工程师和人工智能研究者共同完善本项目。准备参与或提交代码前，请阅读[贡献说明](CONTRIBUTING.md)和[第三方权利说明](THIRD_PARTY_NOTICES.md)。

---

See [the English project page](README_EN.md).
