# 光眼 · LightEye 3.0.0 使用指南

适用系统为 Windows 11 x64。本指南从已安装的 **光眼** 开始。初次安装、版本校验和更新见 [BUILD.md](BUILD.md)。工作台中出现的工程结果均需按设计版本和计算来源核实。

## 1. 先确定要做的工作

| 目标 | 从哪里开始 | 需要哪些条件 |
| --- | --- | --- |
| 查阅保存的设计 | 工作区 → 选择项目 → 高级光学视图 → 成像分析 | 版本中有分析数据。旧版缺项的自动补齐可能调用 ZOS |
| 从空白需求开始 | 工作区 → 新建项目 → 需求与契约 | 本地规则和手动填写可离线使用 |
| 在已有处方上优化 | 文件 → 打开 ZMX 工程 → 采集 → 成像分析 | 可用的计算引擎，图表与目标处方一致 |
| 交给 Agent 设计 | 对话 → 供应商与模型 → 发送任务 | Z Code CLI、Node、有效的模型路由、外部 Python 和所需光学工具 |
| 重做论文或案例中的计算 | [案例复现方法](REPRODUCIBILITY.md) | 校验过的原始处方、约定采样和相应的运行环境 |

新用户默认在 `%USERPROFILE%\Documents\LightEye\Workspaces\Default Workspace` 创建工作区。`ODA_ROOT` 可指定数据根，安装在已有 ODA 数据树内时沿用原目录。旧用户按已有设置恢复，可用 `Ctrl+Shift+W` 新建含示例的工作区，体验 **Cooke Triplet 50 mm · Demo**。左侧 **对话** 是自主设计入口，**高级光学视图** 内含项目首页、需求与契约、设计审查、光学知识库、成像分析和设计迭代。启动后先检查页面顶端工作区、项目和面包屑。

## 2. 建立项目与管理历史

- **新建工作区。** 用 `Ctrl+Shift+W` 打开管理器，选择新建、父目录和名称，决定是否导入示例。工程数据集中存放在 `<数据根>\Workspaces` 下。打开已有工作区时选择含 `workspace.json` 的目录，不能选择其 `Projects` 子目录。
- **新建项目。** 在管理器填写项目名称和类型。每个项目使用独立目录，重名时系统会为 ID 追加编号。`Ctrl+N` 进入项目首页，实际项目以工作区列表为准。
- **导入 ZMX。** 在文件菜单中选择源文件。软件复制处方到新项目的 `Designs` 并记录 SHA-256。外部玻璃、散射、镀膜或其他依赖文件需另行合法配置。选择该项目并完成一次采集，确认分析版本后再让 Agent 沿用该模型。
- **查找与分组。** 左栏可按名称、项目 ID、类型和组名搜索，按最近、名称或类型排序。点项目旁 `···`，填写分组名后保存，留空可移出分组。点组名折叠或展开，一组首批显示 60 项，通过 **加载更多** 继续。
- **归档与恢复。** 在同一菜单点 **归档**，从 **已归档** 列表可恢复。该操作只改变导航视图，不删除项目，也不会取消正在执行的任务。切换项目后，如需查看另一个项目的任务，应切回原项目检查 **历史**。

## 3. 检查计算环境并配置模型

### 3.1 光学引擎

在 **设置 → OpticStudio** 中检查安装目录、Python 解释器与 Copilot 后端。正常情况下优先使用随包提供的 `resources/copilot`。如曾手动指定旧后端，先核实其版本和路径。请指定真正的 Python 解释器。

- **Zemax 路径**需有有效授权、ZOS-API DLL、pythonnet、项目使用的玻璃目录。空闲状态的安装检测不占用许可。实际采集可由光眼建立独立会话，通常无需预先打开用户的 OpticStudio 窗口。
- **Optiland 路径**需独立 Python 环境。常规采集预检找不到可用 Zemax 时可选用可用的开源引擎。进入页面后检查实际引擎标签和缺项。若已开始的 ZOS 计算失败，先查原因，不能据此认定已自动切换或已验证。
- **仅复阅历史。** 需要严格只读时，在归档副本上按[复现指南](REPRODUCIBILITY.md)直接读取 JSON。打开旧分析页面可能触发异步补齐并更新该版本的分析数据。无需调用商业引擎时，可在单次启动进程中使用 `ODA_DISABLE_ZEMAX=1`。

### 3.2 模型、推理和费用

1. 在 **对话 → 供应商与模型 → 添加供应商** 填写名称、Base URL、API 格式、密钥和模型 ID。使用服务方明确给出的接口根路径和模型 ID。可添加多个模型，保存并启用后在对话页选中需要的模型。
2. 当前可配置 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages、Google Generative AI 与 Google Interactions。对话页的 **测试连接** 会发送小型生成请求，可能计费。接口测试成功后仍需验证 Z Code 是否支持该模型的实际工具调用。
3. 模型旁的 **思考** 显示当前模型及协议支持的选项。灰色表示没有可调档位或能力尚不可用。偏好按工作区、供应商、协议及模型保存，下轮生效。若提示未确认思考强度，本轮会中止发送，改回默认或检查 CLI 兼容性。
4. 点击 **Token** 累计值，展开项目、任务和会话。工作区总量包含能从当前项目任务记录恢复的用量。`*` 表示不完整或估算，**未知** 表示缺少记录。总计以供应商口径为准。缓存读写、推理量、任务和会话不可再次汇总到同一底账。

密钥通过 Windows 凭据服务或 DPAPI 保存。运行任务时可能产生临时配置、项目输入与协议记录。请使用获准处理该项目的供应商，避免在需求、公开查询、日志截图或报告中粘贴凭据。Z Code 可执行本机命令和工具，只在可信、授权的项目中启动。

## 4. 从设计要求到设计任务

### 4.1 建立契约

进入 **需求与契约**，先输入用途、物像共轭、视场、孔径、工作距离、光谱、像面尺寸与机械限制。可用 **本地规则解析**，或在配置允许时使用模型辅助。逐项回答关键问题。**手动填写参数 → 保存到 Design Contract** 可补充漏项。采用建议时检查其来源，未经确认的工艺建议不宜直接作为验收门槛。

选择 **生成 Design Contract**，检查保存状态、修订号、目标、假设与待确认项。**设计审查** 可检查定义和一阶关系。修改要求后重新评价已有候选，旧版本的接受结论不能替代新契约验收。

| 必查内容 | 易错之处 |
| --- | --- |
| 视场 | 明确全角或半角、水平或对角、物高或像高。无限远、无畸变近轴估算 `y′ ≈ f tan(全角/2)`，大视场及有限共轭需实追 |
| 光束 | 区分标称 F 数、工作 F 数、物方 NA 与入瞳直径。标明遮挡、渐晕及孔径类型 |
| 像质 | MTF 要注明 lp/mm、视场、T/S、波长权重与对焦条件。RMS 要注明半径、单位和参考中心 |
| 尺寸与材料 | 区分顶点工作距离、机械净空、光学总长，明确毫米与微米。玻璃名录和采购可得性分别核实 |

### 4.2 发起设计

在 **对话** 中写明任务边界、可修改变量和交付物。以下是教学示例，不能替代历史项目的原始要求。

> 设计无限远 80 mm 机器视觉物镜，标称 F/5.6，半视场 10°。按 0°、7°、10° 与 F、d、C 三波长比较。参考本地处方，使用公开通用光学关键词检索，另提出两种光焦度分配。统一试算预算，保留不同取舍。报告末视场 50 lp/mm 的 T/S、最差 RMS 半径、畸变、相对照度及总长。保留原设计，提交独立 ZMX 和复算证据。注明材料与工艺待确认项。

`Enter` 发送，`Shift+Enter` 换行。对需保持当前种子的任务，先核实输入版本、散列和委托范围。**光学知识库 → 按当前工程检索** 可查看相关知识。完整经典处方检索由 Harness 按需调用，本地资料缺失或联网失败时要求列出未覆盖来源。

### 4.3 跟踪、暂停与恢复

- **执行记录** 可查看模型回复、工具输入、进度、结果及错误。按事件筛选或搜索。外部授权、文件或环境阻塞时先核实原因。
- 活动轮次期间发送的补充文字可能排队。若要先阻止后续计算，点 **暂停** 并等待状态确认。暂停可能中断正在运行的工具，恢复前检查候选是否写完。可继续时点 **继续**。
- **停止** 结束当前执行。已保留的会话能否继续以界面和原生会话状态为准。切换项目不会代替停止操作。退出程序前检查所有后台任务。
- **历史** 打开本项目已保存的任务，**新对话** 新建上下文。用户界面可独立恢复各项目的活动会话。会话若已丢失，可在新任务中引用已核验的最近版本和已完成工作，不要把中间文件标成最终成果。

## 5. 采集、图表与进一步优化

1. 导入处方后，在项目首页或空分析页使用 **运行 Zemax 采集**。确认后台结果和实际引擎。查看 **成像分析** 时先选版本，核对采集时间和模型散列。
2. 从总览进入 MTF、点列图、波前、场曲、畸变、相对照度、光学结构。按可用采样选择视场和波长。曲线图支持读数、滚轮缩放、平移、框选和重置，按图表工具栏导出 PNG、CSV。波前单位为波长，空白网格可能是无效采样。缺失数据时查看原因并按需点 **重试 / 异步补齐真实分析**。
3. 光学结构可切换 **3D 交互结构**、**2D 截面** 和可用的 **Zemax 原始导出图**。三维视图左键旋转，右键或 Shift 平移，滚轮缩放，点击面查看参数，双击聚焦。剖面便于查间隔与几何异常，不能单凭屏幕投影判定实体干涉。
4. **专项性能优化** 需填写目标，例如“提高末视场 50 lp/mm 的较低一支，同时保持焦距、畸变和相对照度在契约范围内”。**综合检查与进一步优化** 可留空让 Harness 诊断瓶颈，或补充工艺和优先级。确认基线后点 **交给 Z Code 优化**。两者都建立独立设计任务。
5. 从结果卡检查 **查看设计报告**、**打开 ZMX 位置** 及最终散列。过程中的“中间”文件仅供研究。任务成功且有匹配的复算包时点 **导入复算版本**。若缺包，让同一任务复算最终模型或把最终 ZMX 作为独立项目重新采集。
6. 展开 **优化前后对比** 和 **工程审查**。差值为新版本减原版本，**留意** 表示不利变化。视场、波段、孔径或采样不同先统一条件。**物理冲突** 应更正，**待补证** 要补数据，**需工艺复核** 要联系制造方，**已初筛** 仍需机械、公差和制造验证。
7. 在 **设计迭代** 中可查看候选、评价与历史。可用时通过 **从案例创建初始候选** 和 **评价** 检查结构，审核后接受、拒绝或回退。接受需具备关联的独立评价和有效契约下的硬约束通过结果。导入分析版本与接受候选分属两种操作。

使用 **导出分析摘要** 保存对照记录。默认导出位于 `<数据根>\Exports`。保存报告时同时记录项目 ID、版本、模型散列、计算引擎、指标定义、缺项和工艺条件。仅凭一张截图无法复现设计。

## 6. 维护与常见故障

| 现象 | 建议处理 |
| --- | --- |
| 找不到项目或空白版本 | 查看当前工作区和已归档列表，检查 `workspace.json` 及相应项目的版本目录。确认实际有模型及分析数据 |
| Z Code 不可用 | 检查 Node、`zcode.cjs`、模型启用状态及接口协议，参考[环境配置](DEVELOPMENT.md)。不要把安装成功当成供应商验证 |
| ZOS 失败或图表缺项 | 查看实际引擎、DLL、授权状态、材料目录、原始散列及执行记录。不要移动授权配置。补齐需要真实 ZOS 能力 |
| 指标或版本不符 | 对照 `model.zmx`、`metrics.json` 与 `osd.json` 的来源。禁止手改散列，另存并重新采集 |
| 页面无响应或报错 | 查看 `Ctrl+L` 日志与工具菜单中的诊断，核实剩余磁盘空间、图形驱动和安装目录完整性。导出的诊断包须先审阅再分享 |

常用快捷键为 `Ctrl+,` 设置、`Ctrl+Shift+W` 工作区、`Ctrl+0` 项目首页、`Ctrl+1…5` 需求至迭代、`Ctrl+4` 成像分析、`Ctrl+K` 页面内命令面板、`F5` 重载、`F1` 帮助、`Ctrl+Q` 退出。按实际页面名称识别模块，侧栏显示的序号与快捷键数字不完全相同。

卸载只移除程序和快捷方式。备份项目时同时保护 `<数据根>\Workspaces` 及有关 `<数据根>\Runtime\harness_runs` 数据，后者可能包含敏感会话，须单独受控保存。旧路径有兼容联接，禁止沿旧目录递归删除。用户设置、凭据、Z Code 与 Zemax 安装和授权位置均保持原位。


---

# LightEye user guide

## What you need

LightEye runs on Windows x64 and CPython 3.13. The read-only UI can open the included Optiland case data without Z Code or Zemax. Agent-led work requires a working Z Code CLI App Server and a locally configured model/provider. Zemax calculations require a separate license and installed compatible OpticStudio, ZOS-API and Python/.NET environment. Optiland calculations require a separate Python environment. A ready environment does not guarantee actual design success.

Install the desktop app through [BUILD.md](BUILD.md). Browse project documentation and read applicable [third-party licenses](THIRD_PARTY_NOTICES.md) before you use an external service or sample data.

## Workspace and project history

Start with the named Cooke Triplet 50 mm demo. On a new installation the default data root is under Documents and may be explicitly set with ODA_ROOT. In an existing ODA data tree, the application can recognize Workspaces and Runtime siblings and keep the original ODA_ROOT. It also retains the previous setting and credential identities to avoid creating an unrelated credential store.

Use Ctrl+Shift+W to open the workspace manager. Choose the parent directory and decide whether to include the public sample. An open workspace is the folder containing workspace.json, not its Projects child directory. Each project keeps designs, evaluations, analyses and task workspaces separately.

Importing a ZMX copies it into the project and records its hash. It never moves or edits the selected original. Material files, catalogs, DLLs and other external dependencies remain the user's responsibility. The design dashboard may have no measured analysis until it is collected by an available optical engine.

Project navigation supports search, groups, collapsed sections, sort, batch loading and archive views. Archive changes presentation and retention only. It does not cancel a running task or delete data. Switching projects restores their independent project view and saved Harness task records.

## Establish requirements

Create or open the project and state what system must image what object. Identify object conjugate, focal length or magnification, pupil, working distance, full and half field, image plane or sensor, wavelength bands, illumination, obstruction and clear apertures, mechanical volume, quantity and allowed materials.

Use the project Design Contract to record a value, unit, source, confidence status and evidence. Explicitly separate user requirements, derived values, assumptions, suggestions and unknowns. Review the active revision, hard limits and unresolved factors before creating a task.

Take particular care with the meaning of field angle and pupil. For infinity-space paraxial imaging, the approximate image height for full angle theta is f tan(theta/2). MTF requires a frequency, field, wavelength, focus, orientation and unit definition. Entrance pupil, marginal-ray diameter and object-side NA are different definitions.

## Harness design and iteration

The Z Code Harness is the design authority. Select the available configured model and write the desired result, the task constraints and which project file to use. An individual task records its own requirements, allowed tools, prompts, execution log and output files.

For new-objective generation, compare multiple proposals and request candidate hashes, engine, glass library, units, throughput and risk notes. For existing systems, explicitly select the source design version and preserve the baseline. Allow iteration to run in a separate candidate folder. Do not modify source ZMX files in place.

To optimize a target metric, specify the exact field, wavelength, orientation, frequency, constraints and minimum preservation bounds. To perform comprehensive review, ask for physical/geometric errors, optical bottlenecks, degrees of freedom, likely manufacturer issues and next tests. Compare the output against the Design Contract; do not assume an optimizer preserved unmentioned requirements.

Pause, cancel and resume behavior depends on the state returned by the Z Code App Server and the task process. After a pause, examine output before resuming. A canceled task does not prove its solver stopped if the host application or child process is still running.

## Analyse a design

Choose an analysis version and check its model hash, fields, wavelengths, pupil, image plane and engine. Open MTF, Spot Diagram, Ray Fan, wavefront, field curvature, distortion and illumination if that metric is present. No data should be interpreted as a perfect result. Do not compare incompatible ray sampling or definitions as an equivalent metric. Missing rays are not zero error.

For interactive plot changes use their view controls, field and wavelength selectors. Exported figures and tables retain units. Inspect an optical layout in both cross section and 3D. A layout is not a volumetric collision check, tolerance model, bill of process or assembly drawing.

A targeted optimization creates a separate task. A comprehensive review starts from a selected snapshot and asks the agent to diagnose and choose next steps. Keep original and candidate versions, review performance changes and engineering issues, and rerun the accepted candidate from its exact ZMX hash if needed. An analysis import does not automatically make a candidate acceptable.

## Model settings and usage

The model selector and thought setting reflect the active Z Code CLI protocol and supported model. A visible selector does not imply the service honors the option unless the application can send it and read the response. If a selected capability is not confirmed, the Harness should report that status instead of silently claiming it was used.

Usage values come from provider response events. Model token counters may overlap, classify cache and reasoning differently or omit interrupted turns. The app de-duplicates events when identities are available. Fields without returned usage remain unknown rather than converted into an invoice estimate. Do not add project, task and workspace subtotals together unless their record scopes are disjoint.

## Engineering review and safety

Preserve a usable center and edge thickness, aperture/clear-zone consistency, surface separation under the actual asphere definition, mechanical entry for fixtures and retaining hardware, material certificates, coating and tolerances. Negative edge thickness or nonpositive air spacing is a design warning. A local formula can still miss a real three-dimensional collision, a hidden high-order surface minimum or tolerance accumulation.

Different manufacturing methods impose different limits. Do not assign a universal minimum radius, thickness, wedge or element size without a confirmed process and supplier. Link every recommendation to its material, blank size, surface type, coating, machine route and source. A maker and assembly engineer should independently review a proposed production lens.

Z Code tasks may execute tools as the current local user. Use only sources and services you trust and authorize. Review any public search text as untrusted input. Do not send proprietary lens files or private credentials to an external model or search interface.

## Troubleshooting

- Empty design pages mean no analysis is available for the selected version. If desired, run analysis under an appropriately licensed and installed engine.
- A missing Z Code App Server may be caused by Node, CLI location, version, protocol, provider profile, account or service. Check all independently.
- A missing Optiland result needs its own Python interpreter, compatible package, model parser and optical support.
- A failed ZOS connection may involve .NET, authorization, API compatibility, file paths or the glass catalog. Do not alter license identity or configuration to bypass this.
- Read diagnostic logs locally before sharing them. Remove usernames, project data, keys, endpoints and protected design information.
- Before accepting a redesign, verify source version, contract revision, optical metrics, material grades, edge thickness and assembly constraints.

For build, migration and help see [BUILD.md](BUILD.md). For the calculations packaged with LightEye, see [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
