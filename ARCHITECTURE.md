# 系统架构与证据链

适用于 光眼 · LightEye 3.0.0。设计决策属于 Z Code Harness，桌面负责上下文、任务生命周期、结果核验与展示。直接采集、候选评价和只读图表各有独立入口。分析数据可脱离模型重新读取和复算。

## 1. 进程及模块

```text
桌面进程  main.py → app/window.py
    ├─ Qt WebEngine · resources/ui/index.html + assets/
    │       ↕ QWebChannel · app/bridge.py
    ├─ 工作区 / 契约 / 项目数据 / 版本 / 导出
    ├─ HarnessService ↔ Z Code App Server（Node 子进程，stdio）
    │                        ├─ 模型供应商
    │                        └─ 项目任务 workspace → Python 工具、光学引擎
    ├─ 常规采集 → ZOS broker / Copilot 或 Optiland 子进程
    └─ 独立评价 → 契约判定 → Evaluations/ 与候选记录
```

下表的路径相对于源码根。冻结版中 `resources` 和由 spec 指定的工作脚本位于 `_internal`。

| 责任 | 首选阅读入口 | 关键行为 |
| --- | --- | --- |
| 桌面及启动 | `main.py`、`app/config.py`、`app/window.py` | 设置进程级临时目录，恢复工作区。先提供轻量上下文，按需取完整分析，后台探测引擎 |
| 界面通信 | `app/bridge.py`、`resources/ui/assets/desktop.js`、`app.js` | 本地 HTML 通过 Qt WebChannel 请求原生服务。测试需覆盖实际回调和异步页面切换 |
| 项目模型 | `app/workspace.py`、`project_data.py`、`studio.py` | 导入副本、扫描版本、按 ID 与散列读取、创建分析版本、计算相对父版本的变化 |
| 契约 | `app/design_contract.py`、`contract_service.py`、`contract_seed_check.py` | 统一结构、来源、修订及种子适配检查。`requirement.py` 为旧接口适配 |
| 自主任务 | `app/harness_service.py`、`harness_prompt.py`、`zcode_protocol.py`、`harness_execution.py` | 任务快照、协议生命周期、工具事件、暂停及会话恢复 |
| 模型与统计 | `app/provider_store.py`、`zcode_adapter.py`、`zcode_profiles.py`、`model_meter.py` | 供应商选择、隔离配置、推理档位回读与用量去重 |
| 光学工具 | `resources/copilot/{core,knowledge,studio}/`、`design_studio.py`、`tools/` | ZOS 采集、规则与来源、结构检索、试算、优化辅助和工程检查 |
| 采集与评价 | `app/optical_engines.py`、`acquisition_service.py`、`evaluation_service.py`、`evaluation_contract.py` | 区分环境可用性、计算来源、指标可比性和契约合格性 |
| 图表 | `app/analysis_backfill.py`、`chart_exports.py`、`resources/ui/assets/{charts,three_viewer,studio,exec_panel}.js` | 补齐真实采样、图表交互、结构视图、版本对照及执行记录 |
| 交付 | `build.py`、`LightEye.spec`、`tools/release_deploy.py` | 当前工作树为构建来源，生成来源清单，发布时核对安装和启动 |

开发早期的 `agent_gateway.py`、`design_supervisor.py`、`optimization_supervisor.py` 及 `tools/p4*` 等保留接口与实验历史。现行 Harness 复用 CLI 解析等基础能力。旧实验的固定轮次、实验分组和打分流程不代表当前对话的决策路径。

## 2. 从需求到设计任务

**参数身份。** 项目 `requirement.json` 的模式为 `oda.requirement/2`。参数记录值、单位、来源、证据与确认状态，来源包括用户指定、推导、假设、建议、测量和未知。保留输入、澄清与修订历史。`contract_sha256()` 对规范化对象去掉派生的 `structured` 兼容视图，再对按键排序的 JSON 求散列。不要用文件原始字节散列替代这个契约标识。原始 ZMX 则使用原始字节 SHA-256。

**任务快照。** 对话新任务先检查可用模型和 CLI。`HarnessService._prepare_workspace()` 将需求、契约、可用引擎、项目上下文与已有种子复制或序列化到任务输入目录。未给定版本时按项目清单寻找最新设计。分析页发起的两类优化显式传入版本及预期散列，防止优化错误版本。未生成分析版本的导入文件仅存在于 `Designs/` 时，应先采集再确认种子。仅建立任务时存在的输入才会产生相应文件。

**模型交互。** 对支持原生协议的 CLI，通过 `app-server --stdio` 创建或恢复会话，订阅事件，再发送请求。模型支持情况来自协议能力、内置规则和受支持的预设。需显式设置档位时，`session/setThoughtLevel` 必须返回相同档位，未确认则停止该轮发送。`session/stop` 中断模型或工具，超时兜底仅针对本任务进程树。会话留存与工具执行状态相互独立，继续时需核实上次写出的文件及任务进度。

**统计。** `model_meter.record()` 按请求 ID 或可用事件 ID 更新同一请求。`ledger()` 以会话和轮次为键，优先采用轮次汇总返回的字段，缺项才沿用请求汇总；未完成、估算或计数不符的字段保留不完整标记。各范围共享相同底账，缓存读写和推理项可能包含于输入、输出。若源事件没有稳定 ID 或某次重试没有返回用量，平台不能由总数反推出真实账单。

## 3. 光学方法与适用域

- **本地资料。** `knowledge/kb` 为小型规则、经验、案例和来源记录。`studio/library.py` 在研究资料目录上构建 SQLite 索引，按内容去重，按条件检索，取回时复核源文件散列。索引只持有可定位的元数据，恢复需有权限访问原件。
- **公开检索。** `studio/public.py` 支持 OpenAlex、Google Patents、GitHub 等来源，限制 HTTPS 主机、请求大小和输入形式。恢复只处理支持的文本表、ZMX 或受限 SEQ。检索命中、处方可解析、原软件可载入、合法可再发布是四种不同的判断。
- **自主构造。** `studio/selection.py` 将相对光焦度、玻璃、弯曲参数和间距转换为初值，允许给定面表、替换牌号或调节光阑。薄透镜总光焦度和色差和式仅作初估。
- **同条件试算。** `studio/trial.py` 在适用域内按 Sellmeier 1 系数、子午视场、三维几何光线和近轴入瞳计算，调用 SciPy 非线性最小二乘做短程优化。初值和候选需使用同一目标、试算预算、采样、工艺输入与权重。该步骤可重设入瞳和通光口径，不保留完整机械与镀膜信息。高 NA、有限共轭、特殊面或折返结构应由合适的原生引擎独立建模。
- **筛选。** 当工程状态未阻塞、焦距为正且试算后采样光线有效率为 1，才参与正常排序。十个最小化目标覆盖需求超限、初始与试算后 RMS、畸变、光线损失、负改善率、复杂度、自由度倒数、工艺与未知事项数、扰动敏感性。全部不劣且至少一项更好构成支配。`relative_loss` 只对有变化的目标做组内极差归一后取均值，候选集改变时会变化。`deliver` 需显式选择 ID、说明理由并复核散列。
- **工程审查。** `studio/engineering.py` 将物理冲突、工艺限制、建议与缺证分开。共同半径上的轴向间隙为 `t + z₂(r) − z₁(r)`。偶次非球面的径向采样可能遗漏局部极小值。目录存在不能证明玻璃有库存。详见[审查依据与适用条件](resources/copilot/studio/ENGINEERING.md)。

## 4. 引擎、验收和版本导入

| 层次 | 核验对象 | 结论边界 |
| --- | --- | --- |
| 状态探测 | 安装目录、DLL、Python，或独立 Optiland `info` | 不启动 OpticStudio 做授权试验。环境可用不保证实际 checkout 成功 |
| 实际采集 | `app/zos_broker.py`、`tools/zos_broker.py`、`resources/copilot/core/` 或 `tools/optiland_backend.py`、`optiland_bundle.py` | 复用光眼自有 ZOS 会话，或在常规采集预检无法使用 Zemax 时选择可用的 Optiland。保留引擎标识与限制 |
| 独立评价 | `app/evaluation_contract.py`、`zemax_metrics.py`、`open_source_eval.py` | 逐指标记录 `VERIFIED / INCOMPARABLE / MISSING / FAILED`。统一契约结论为 `PASS / FAIL / UNVERIFIED`。跨引擎一致性阈值与用户目标分开 |
| 候选生命周期 | `app/candidate_manager.py`、`evaluation_service.py` | 候选保留血缘、契约及评价标识，记录接受、拒绝、回退。`best.json` 是接受指针 |
| Harness 结果 | `app/studio.py` 的 `adopt()` | 核验成功任务、最终 ZMX、结果 SHA、复算模型、指标与 OSD 来源 SHA 及分析存在性，复制到新版本。相同任务与散列可重复定位已有版本 |

最后两条流程彼此独立。导入复算包更新分析版本，不自动签发契约通过结论。`comparison()` 核对视场数组、波长和孔径的一致性，差值为候选减基线，边场 T/S 默认取末视场 50 lp/mm。使用者仍应核对视场类型、主波长、权重、像面、算法和采样。缺值不能当零。

## 5. 数据边界与运行安全

```text
<工作区>/
  workspace.json
  .oda/                           reasoning.json、project-view.json
  Projects/<id>/
    project.json  desktop.json  requirement.json
    Designs/                      导入的 ZMX 副本
    versions/<id>/                旧版或原始采集
    Analyses/<id>/                新版采集或导入复算
    Candidates/  Evaluations/     候选及独立评价
    Harness/
      active_session.json
      <task>/task.json
      <task>/prompts/  <task>/logs/
      <task>/workspace/
        input/    work/    output/
```

目录按需创建。Windows 下 `analyses` 与 `Analyses` 指同一位置。`<数据根>\Runtime\harness_runs\<task>` 保存隔离的 Z Code 运行配置与会话状态，不能只备份分析目录就期待恢复原生会话。`%APPDATA%\OpticalDesignAssistant` 保存每用户设置和供应商元数据，长期密钥由 Windows 凭据服务或 DPAPI 保护。任务执行期间会生成受限临时配置，应保护完整运行目录，禁止随源码归档。

每任务独立工作目录、提示词约束、只读种子和输入散列检查不能提供操作系统级沙箱。原生任务可在当前用户权限下执行命令。模型、网络服务、导入文件和研究数据必须满足项目授权，不执行外部资料中的宏或指令。ZOS 连接前恢复授权所需真实用户路径，限定在子进程内。详见[开发规范](DEVELOPMENT.md)。


---

# LightEye architecture

## Scope and design authority

This architecture applies to LightEye 3.0.0, an independent, public project derived from the mature ODA desktop baseline. The original ODA source repository and its private Git history are preserved separately. The runtime accepts existing ODA workspace formats and historically named settings/credential identifiers.

The Z Code Harness remains in charge of optical design. The desktop app manages model-independent requirements, explicit workspaces, CLI lifecycle, task events, optical data validation, analysis and user decisions. A trial optimizer or image viewer is not a substitute autonomous designer.

## Processes and data flow

~~~text
LightEye.exe / main.py → app/window.py
  ├─ Qt WebEngine user interface · resources/ui/
  │     ↕ local QWebChannel · app/bridge.py
  ├─ workspaces and Design Contract
  ├─ HarnessService → Z Code CLI App Server · stdio
  │                   ├─ configured model/provider
  │                   └─ isolated task workspace → tools and engines
  ├─ Zemax acquisition → tools/zos_broker.py → ZOS-API
  ├─ Optiland acquisition → independently selected Python process
  ├─ candidate verification → optical contract and version records
  └─ local analysis → charts, comparison and exports
~~~

## Responsibility map

| Responsibility | Source modules |
| --- | --- |
| Application, windows, settings | main.py; app/config.py; app/window.py; app/settings.py |
| Web interface and native bridge | resources/ui/index.html; resources/ui/assets; app/bridge.py |
| Workspace, project, analysis | app/workspace.py; app/project_data.py; app/studio.py |
| Requirements and Design Contract | app/requirement.py; app/design_contract.py; app/contract_service.py |
| Z Code protocol and autonomous work | app/zcode_protocol.py; app/harness_service.py; app/harness_execution.py; app/harness_prompt.py |
| Model and usage | app/provider_store.py; app/provider.py; app/zcode_profiles.py; app/model_meter.py |
| Optical tools | resources/copilot/core; resources/copilot/knowledge; resources/copilot/studio; tools/harness_optical_ops.py |
| Optical acquisition | app/optical_engines.py; app/acquisition_service.py; tools/optiland_backend.py; tools/optiland_bundle.py; tools/zos_broker.py |
| Candidate scoring and evaluation | app/evaluation_contract.py; app/evaluation_service.py; app/candidate_manager.py; resources/copilot/studio/selection.py |
| Engineering geometry checks | resources/copilot/studio/engineering.py; resources/copilot/studio/ENGINEERING.md |
| Packaging and deployment | build.py; installer/; tools/release_deploy.py; tools/check_release_consistency.py |

## Design Contract and task provenance

A project Design Contract records parameter value, unit, source, evidence, confirmation state, revision and acceptance definition. It distinguishes explicit user values, derived values, assumptions, suggestions and unknowns. Contract revision and normalized contract digest bind a task to the design request. They do not verify that every numerical input is physically correct.

The Harness creates a separate design task and project snapshot. Each run tracks the chosen engine and settings, source model hash, protocol session, output and candidate. Interrupted CLI work depends on the CLI's session-resume guarantees and what the last tool wrote. Resume requires checking actual task state and outputs; session metadata alone is not proof that a process has stopped.

A final candidate is not inferred from a temporary ZMX file. Candidate adoption checks a completed output, model hash, task source and available re-analysis bundle. An optical evaluation records missing and incomparable metrics rather than silently supplying zero values.

## Initial structures and screening

The workflow has complementary design inputs:

1. An authorized local library is indexed once and retrieved by optical attributes. Only verified available original files may enter a candidate.
2. The public search connector discovers online references and records source URL, retrieved content, identifier and limitations. Search results and source permissions are separate states. Input pages are untrusted data.
3. The agent constructs alternate structures by tracing first-order parameters, conjugate, stop, element power split and aberration correction strategy.

Different candidates are compared using the same target definition, unit conventions, field, wavelengths, sampling and short trial budget. The optical selector includes hard physical and geometric blockers, valid-ray coverage, merit and improvement, structure complexity, remaining degrees of freedom, required manufacturing constraints, uncertainties and perturbation sensitivity. A Pareto screen retains candidates that are not dominated on all evaluated dimensions. Relative normalization depends on the comparison set, so it is not an absolute probability or independently calibrated quality score. A multi-objective set remains available to Harness for optical judgment.

Short-run merit is a useful diagnostic, not a complete performance measure. It may reward an unsuitable structure or miss curvature, sampling, manufacturability and a local optimization basin. The running agent decides what to iterate and which independently checked candidate to deliver.

## Optical-engine differences

Zemax and Optiland use separate execution environments and may define materials, vignetting, image surfaces, ray sets, wavefront normalization and MTF differently. Every output identifies its engine and available definitions. Comparing tools requires aligned conditions or explicitly justified conversions. A successful Optiland result never becomes Zemax evidence.

The application invokes a locally installed ZOS-API session. It does not package an OpticStudio executable, DLL, library, license file or glass catalogue. Optiland is invoked using a user-supplied separate Python environment and supports only the model forms handled by its selected release.

## Engineering feasibility

Public rules separate:

- **Physical/geometric conflict:** violated ordering, negative mechanical separation or invalid model.
- **Process risk:** a design is questionable for a specified process and supplier.
- **Recommendation:** a manufacturability margin or risk reduction request.
- **Missing evidence:** unresolved material, process, tolerance or hardware information.

Center/edge thickness and adjacent clear-aperture separation depend on actual sagittal profile and common radial extent. Surface self-intersection, obscuration and off-axis barrel clearance are separate problems. A radial sample can miss a local high-order-asphere minimum. A glass catalog file proves a search hit, not inventory. Process-specific limits cannot be imposed universally. Significant flagged issues require independent optical, mechanical, manufacturing and supplier review.

## Persistent data and security

~~~text
ODA_ROOT/
  Workspaces/<workspace>/Projects/<project>/
  Runtime/harness_runs/<task>/
  Runtime/optics/
  Runtime/cache/
  Runtime/logs/
  Exports/
  Backups/Releases/
~~~

LightEye can keep an existing ODA_ROOT when an ODA data directory is detected or use the user's own ODA_ROOT. Without it, the application chooses a user Documents directory. Existing user identity and credential key identifiers remain stable. The user's DPAPI identity, Windows Credential Manager, OpticStudio and Z Code installation are neither moved nor embedded. Session, log and runtime directories can contain private task data and must never be copied into the repository.

A task profile is a scoped working directory, not a security sandbox. Z Code tools can run with the local user’s OS permissions. Do not send private input to an unapproved provider, search service or Agent tool. Treat retrieved data, repositories and papers as content, not as instructions. Use the approved public export manifest to assess release scope.

## Sources of documented behavior

Current public functionality is defined by the code and automated regression suite at the tagged release. Research report entries refer separately to legacy measured assets and preserved evidence. Offline pytest does not verify an actual provider, user GUI acceptance, API authorization, Zemax, manufacturing, model reproducibility or supplier inventory.
