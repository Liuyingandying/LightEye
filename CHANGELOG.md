# LightEye release history

## [3.0.0] — 2026-12-20

First public release as 光眼 · LightEye. The release separates the public project from private ODA history, includes the autonomous Harness workflow and adds a portable Windows source installer. Existing ODA workspace, protocol and credential IDs remain compatible.

早期 ODA 版本以下列历史记录为准。旧提交号与标签属于独立的内部历史库。

### 主要研发节点

| 日期 | 提交或基线 | 主要变化 |
| --- | --- | --- |
| 2026-11-07 | `ef9abe1`、`98f1c67`、`900b2fd`、`e31c023` | 接收 1.2.0 基线，统一版本检查，建立 Design Contract v2，修正旧资源覆盖问题并验证 1.3.0 |
| 2026-11-07 | `ec58959`、`87434ad`、`20be89f`、`097342a` | 知识库来源与去重，选择经典知识、通用模型和 Zemax 路线，编译可追溯任务提示 |
| 2026-11-07 至 11-08 | `f2cbd00`、`43f0b06`、`7425be6`、`05f95c7`、`cf12cfb` | 建立 Agent Gateway、权限边界实验、独立采集、项目数据包与资产保护 |
| 2026-11-08 | `f6954f5`、`f3c0d12`、`06d3575`、`57ba074` | 对比设计策略，建立原生优化参照，接入 Optiland 并统一双引擎评价 |
| 2026-11-08 | `f4e9ed5`、`a30217d`、`9ea87ef`、`bd61c04`、`191f013` | 多目标优化、反馈候选拒绝、评价函数绑定与工作台集成 |
| 2026-11-24 至 11-25 | `audit-baseline-2026.11.24` → `6401516`，`baseline-phase1-2026.11.25` → `b8f0649` | 审计并强化来源、契约修订绑定和初始候选可达性 |
| 2026-11-25 至 12-14 | `b22f74e`、`7a6aba3`、`4fa3a63`、`24c876d` | 收敛数据定义、打包资源与构建清单，从工作台取得一次真实 Zemax 判决 |

### 发布标签与提交

| 日期 | 标签 → 发布提交 | 主题 |
| --- | --- | --- |
| 2026-12-16 | `v2.0.0` → `92de66d`，`v2.0.1` → `86292e5` | Z Code Harness 对话、多供应商、持续交付与项目会话恢复 |
| 2026-12-17 | `v2.1.0` → `599386f`，`v2.1.1` → `f76fdb8`，`v2.1.2` → `eee9399` | 有限共轭内窥镜、毫米制归一、光学视图装载 |
| 2026-12-17 | `v2.1.3` → `593cb37`，`v2.1.4` → `941c411` | 原生会话暂停、授权环境恢复、开源后端和最新版本排序 |
| 2026-12-18 | `v2.2.0` → `95b378b`，`v2.2.1` → `ef075cb`，`v2.2.2` → `0dfef47` | 交互成像分析、真实采样补齐、执行记录、后台探测与主题同步 |
| 2026-12-19 | `v2.3.0` → `c38f0fd`，`v2.3.1` → `2c8980f` | 三源初始结构与持续优化、工程审查、用量统计、项目分组及 E 盘统一工作区 |

下列各条按原版本保留。默认路径和运行步骤以 3.0.0 的 [README](README.md) 和 [BUILD](BUILD.md) 为准。

---

## [2.3.1] — 2026-12-19

- 在光学系统设计课程目录下统一存放 ODA 项目、Z Code 任务、光学索引、图表导出、缓存与日志。恢复旧项目时只转换已知路径字段，保留原始会话和模型配置。
- 独立光学工具与桌面版共享数据目录。ZOS-API 需要纯英文输出路径时使用同一目录的 NTFS 短路径，进程级临时目录设置不影响其他应用。
- Windows 安装和更新使用独立程序目录，发布前校验备份，默认保留所有历史版本。卸载保留项目、运行记录和配置。发布前检查暂存范围和工作树，支持中文路径的快捷方式。

## [2.3.0] — 2026-12-19

- 为 Z Code 新增经典处方索引、公开资料检索与一阶光焦度分配工具。保留原始文件、来源、单位与散列，按任务读取。网络不可用时继续本地设计。
- 新增中心球面无限远系统的多色三维几何追迹、同预算试优化、正负扰动及 Pareto 比较。以项目工艺输入约束中心厚、边厚和空气间隔，独立保留物理冲突与未核实事项。最终决策由 Z Code 作出。
- 成像分析页提供专项优化与综合审查。按所选版本创建独立快照，可导入与交付散列一致的 ZOS 复算包，并对照基线检查性能变化。
- 对话工作台支持按工作区、模型和协议保存思考强度，使用 App Server 回读。用量按请求和轮次去重，分项目、任务、会话展示。未知与不完整数据单独标识。
- 项目导航支持分组、折叠、筛选、排序、归档和分批滚动浏览。归档只改变视图，保留原有任务和会话。

## [2.2.2] — 2026-12-18

### 修复

- 修复直接打开成像分析时首批图表与桌面深色主题不一致的问题。界面切换主题时重绘已挂载的图表，保留当前查看范围。

## [2.2.1] — 2026-12-18

### 修复

- 将光学引擎和 Zemax 运行状态检查移至后台。状态栏和页面读取同一份结果，避免 Optiland 启动较慢时阻塞任务恢复和图表操作。
- 合并并发刷新请求，探测完成后再计算缓存有效期。分析补齐只检查 Zemax，常规采集仅在需要开源引擎时检测 Optiland。
- 修复桌面桥接晚于对话页初始化时，启动后未自动恢复当前项目任务和执行记录的问题。

## [2.2.0] — 2026-12-18

### 成像分析与交互

- 增加按版本切换的成像总览和七个单项视图。MTF 保留完整频率采样，按系统区分物高、像高和视场角。场曲与畸变支持按实际采集波长切换。
- 支持二维图表的坐标读数、滚轮缩放、平移、框选、重置、独立放大与 PNG 和 CSV 导出。桌面导出写入下载目录中的 Optical Design Assistant 文件夹，重名文件自动编号。
- 采用真实网格绘制二维和三维波前，保留无效采样。光学结构提供等比例二维截面、交互 WebGL 透镜与光线、处方和可用的 Zemax 原始导出图。

### 数据采集与执行记录

- 增加 ZOS-API 相对照度、波前网格及分视场和波长的点列采样。修正批量追迹波长序号，识别需更新的旧采样。后台按需补齐缺失项，保护模型哈希，保留缓存、失败原因和手动重试。
- 对话页可打开执行记录，按时间回看模型回复、工具输入、进度、结果和错误。支持筛选、搜索、调整窗口和跟随最新，保留阅读位置。历史展示以本机保存的协议日志为准。
- 修复精简知识库索引缺失处方数组时的页面异常、成像分析切换时的重复事件和图形资源释放问题。缺少采样或验收条件时显示数据限制。

## [2.1.4] — 2026-12-17

主题：**修复新项目“版本目录排序导致新采集分析版本不被选为最新”的真实工作流缺陷**。

### 修复

- 真实内窥镜新项目实测发现：项目初始 Seed 位于 `versions/`，ODA 通过“运行 Zemax 采集”生成的最终设计分析包位于 `analyses/` 时，
  `ProjectDataAdapter._version_dirs()` 先按“analyses 优先于 versions”排序并以列表末尾作为最新版本，导致 UI 最新/成像分析页
  错误选中旧 Seed 而不是刚采集的最终设计。
- 改为按版本目录名（时间戳）升序排列（同名版本仍优先保留 `analyses/` 副本），使新采集的最终分析版本正确成为最新版本；
  新增 `tests/test_project_version_order_214.py` 回归测试。

---

## [2.1.3] — 2026-12-17

主题：**原生快速暂停/同会话恢复、Ansys 授权弹窗根因修复，以及无 Zemax 的 Optiland 开源设计后端**。

### 新增 / 重构

- **Z Code 原生 app-server 会话**：真实 Z Code CLI 任务改用常驻 `app-server --stdio` 协议
  （`session/create|resume|send|subscribe|stop`），暂停时立即调用原生 `session/stop` 中断当前模型请求或工具；
  3 秒兜底仅终止本任务进程树；暂停后保留会话，继续时在同一会话/工作区恢复，无需重新 create 会话。
  - 真实 CLI 实测：模型流式中断 0.14s，运行中 Bash 工具中断 0.07s，工具子进程确认终止，同会话继续成功。
  - Zemax 长优化支持 `ODA_PAUSE_FLAG` 协作式暂停标志；`zos_session.save_as` 改为临时文件 + `os.replace`
    原子写入，暂停/中断不会截断已保存的候选设计。
  - 新增 `tests/fake_app_server.py` 与 `tests/test_harness_fast_pause_213.py` 覆盖模型流式、脚本执行、重启恢复、卡死兜底。
- **Ansys 授权弹窗根因与修复**：
  - 六场景实测：直接启动 OpticStudio、双击 ZMX 打开、ODA 空启动、ODA 导入 ZMX、ZOS-API standalone、
    ODA/OpticStudio 并发；并复现授权弹窗与 `CONNECT_ERROR / 22-Invalid argument`。
  - 根因：Z Code Harness 的隔离 profile 把 `USERPROFILE/APPDATA/LOCALAPPDATA/TEMP` 改为临时目录，
    继承该环境的 ZOS-API/OpticStudio 进程启动 Ansys Licensing Client 时无法接入共享 `ansyscl` 代理，
    触发“Ansys 授权应用程序”窗口；另发现本地环境 `ANSYSLIC_DIR` 指向不存在路径（仅造成缺消息资源）。
  - 修复：ODA 向 Harness 子进程注入 `ODA_REAL_*` 真实用户路径；`zos_session` 在连接 ZOS-API/OpticStudio 前恢复
    真实用户环境（仅影响该子进程），隔离 profile 实测恢复正常 proxy + `zos_level1/2` checkout、无弹窗。
  - 新增 ODA 持久 ZOS-API ingest broker（`tools/zos_broker.py` + `app/zos_broker.py`）：同一 ODA 会话只保持
    一个 ODA 自有 standalone 会话，后续采集/评价复用（实测第二次 ingest 9.2s→1.68s）；不接管/不关闭用户独立
    OpticStudio，不在 ODA 启动时探测授权。
- **Optiland 开源兼容后端（无 Zemax/无商业许可可用）**：
  - 新增 `tools/optiland_backend.py`：真实结构创建/编辑、ZMX/JSON 导入导出、光线追迹、点列图、FFT/几何 MTF、
    畸变、波前/PSF、局部最小二乘优化，所有结果强制带 `engine=Optiland` 与 `provenance`（`zemax_verified=false`）。
  - 新增 `tools/optiland_bundle.py` 与 `app/optical_engines.py`：无 Zemax 时 ODA 采集/评价自动回退到 Optiland，
    生成兼容 `analyses/<version>/` 的 OSD/analyses/metrics/prescription 与 `engine.json`；Z Code 提示词/工具清单
    按真实引擎可用性选择路径，禁止把开源结果声称为 Zemax 验证。
  - ODA 启动、Zemax 不可用或 `ODA_DISABLE_ZEMAX=1` 时使用开源引擎；状态栏/对话结果卡显示实际引擎与来源；
    ODA 启动不触发任何 OpticStudio/Ansys 授权检查。

### 测试

- 新增 `tests/test_harness_fast_pause_213.py`、`tests/test_engine_compat_213.py`；
  离线全量测试、真实 Z Code CLI（本地 mock 模型）暂停测试、真实 ZOS-API broker 复用测试、
  隔离 profile 授权环境实测与 Optiland 真实设计流程测试均通过。

---

## [2.1.2] — 2026-12-17

主题：**修复高级光学视图（成像分析）永久停留在加载占位符的问题**。

### 修复

- `MainWindow._apply_full_payload()` 原先在 `activate_full_payload()` 已把 `_payload_is_lite` 置为 False 后又以
  `if not self._payload_is_lite: return` 提前返回，导致切换到旧版光学分析页时既未注入全量载荷也未重载页面，
  UI 永久显示“正在加载项目光学数据…”。现改为检查载荷有效性并正常注入脚本、上下文并重载当前页面，
  使成像分析等高级页面正确显示真实 Zemax 设计/分析数据。

### 测试

- 新增离线回归测试覆盖 full payload 切换后 `_apply_full_payload` 必须注入并重载；真实 GUI 验证成像分析页加载最终设计。

---

## [2.1.1] — 2026-12-17

主题：**毫米单位规范化与真实内窥镜设计工作流验证修复**。

### 修复

- **ZMX 镜头单位规范化**：发现初始 Seed 继承自 Zemax 示例的英寸（IN）镜头单位；`tools/sequential_opt_worker.py`
  在加载后、配置视场/波长/评价前自动把 `SystemData.Units.LensUnits` 规范为 Millimeters（不缩放数值），
  使 1.2×1.2 mm CCD 对应的 EFL/像高/光程/MTF 频率（lp/mm）全部在同一毫米单位系内真实计算；
  `zemax_metrics.json` 记录 `lens_units`。
- **OSD 单位元数据**：`resources/copilot/core/osd.py` 读取真实 `SystemData.Units.LensUnits` 写入
  `system.units`（`length`/`system`），不再无条件硬编码 mm。
- **Harness 提示补充**：初始提示中列出 `sequential_opt_worker.py` 的真实 ZOS-API 用法及单位规范说明。

### 测试

- 全量离线回归（pytest）通过；真实 OpticStudio GUI/API 验证毫米单位下 MTF 频率为 lp/mm、视场标签为 mm。

---

## [2.1.0] — 2026-12-17

主题：**内窥镜物镜真实设计工作流支撑与有限共轭 OSD 修复**。

### 新增

- **真实 ZOS-API 多阶段顺序优化工具** `tools/sequential_opt_worker.py`：面向 Z Code Harness 的顺序光学系统优化/评价脚本，
  封装 Zemax 默认 RMS Wavefront 评价函数（`SEQOptimizationWizard2`）、制造/几何约束（`CTGT/CTLT/MXSD/TTHI/REAY`）、
  真实 FFT-MTF 精修与 ZOS-API 指标/合同自检；不修改原始 Seed，输出 `final_design.zmx`、`zemax_metrics.json`、
  `opt_report.json`，并随安装包打包到 `_internal/tools/`。
- **合同与技能信息补全**：Harness 初始提示（`app/harness_prompt.py`）现在明确传递验收标准 `acceptance.criteria` / 方法、
  系统类型/共轭/应用、国产玻璃限制与工程假设；`app/harness_service.py` 的 Toolkit 增加新优化工具路径与真实使用示例。

### 修复

- **OSD 玻璃属性提取**：修复 2024 R1 `ILDERow` 无 `MaterialCatalogData` 导致 `glass` 缺少 catalog/nd/vd 的问题；
  改为读取 `MaterialCatalog` 并解析本机 AGF 目录（CDGM 等）的 `NM` 行，真实记录 `catalog/nd/vd`。
- **有限共轭几何统计**：`osd.read_geometry()` 排除第 0 面物面，修正有限物距系统的 `total_track_mm` 与
  `max_semi_diameter` 被物距/物高污染的问题。

### 测试

- 新增 `tests/test_endoscope_workflow_210.py`：覆盖 OSD 有限共轭几何、玻璃目录/nd/vd 提取、Harness 合同摘要
  验收/玻璃信息与新优化工具打包/CLI 入口。

---

## [2.0.1] — 2026-12-16

主题：**后台任务解耦、项目独立会话恢复、真实暂停/继续与统一任务状态**。

### 新增

- **真实任务暂停与继续**：对话工作台在停止按钮旁新增「暂停」；运行中点击暂停进入 `PAUSING`
  （界面显示「正在暂停…」），等待当前工具/Bash/OpticStudio 操作到达安全中断点，再安全中断
  Z Code CLI 并保留原生会话、工作区与已有设计成果；状态进入 `PAUSED`。点击「继续」（或直接发送
  指令）复用原 Session ID、同一工作目录与历史上下文，通过 `--resume` 从中断处继续，不重复已完成步骤。
  支持暂停状态下停止；按钮与状态统一为 运行中 / 正在暂停 / 已暂停 / 已完成 / 已停止 / 失败 / 已中断。
- **每个项目的独立活跃对话与 Session**：新增项目级 `Harness/active_session.json`，保存活跃任务、
  草稿、暂停状态和更新指针；切换项目即时恢复当前对话、输入草稿、执行进度和中间成果，接收后台任务
  新消息；只有用户主动「新对话」、切换历史会话时才会把原对话归档到历史，历史列表不再包含当前活跃对话。
- **项目切换 SPA 化与后台任务解耦**：项目切换不再重新加载 WebEngine 页面，而是通过
  `projectPayloadChanged` 原位更新轻量载荷/上下文；正在执行的 CLI/Zemax 任务与当前浏览项目解耦，
  切换项目不会中断或等待任务完成。切换路径避免全工作区重新扫描，并缓存全量光学载荷/CLI 解析/
  供应商密钥读取；产物扫描全部移入后台线程，主线程只读缓存，日志轮询采用自适应间隔。
- **状态栏与阻塞提示**：底部状态栏统一反映真实 Harness 任务状态（运行中 / 正在暂停… / 已暂停 /
  等待外部处理 / 已完成 / 已停止 / 失败），后台项目任务运行也会显示「后台运行中」；当检测到
  OpticStudio 授权/登录窗口或 CLI 输出授权阻塞提示时，在对话页显著显示阻塞原因并保留任务进度。
- **中间设计成果标记**：过程中的 ZMX 统一标记为「中间设计成果」；最终 ZMX 仅由任务实际交付结果
  `output/harness_result.json` 的 `candidate_zmx` 确定（不存在结果时不会把中间文件冒充最终成果）。

### 修复

- 修复切换项目后当前对话丢失/被归入历史的问题（活跃对话按项目保存并强制重绘聊天 DOM）。
- 修复切换项目时旧的异步状态回写串入新项目的问题（请求序号 + 项目校验 + 草稿写入按 project_id 定位）。
- 修复后台扫描线程在服务关闭后仍访问已销毁对象导致崩溃的竞态。
- 修复任务暂停/继续过程中状态栏仍显示空闲的问题。
- 优化首次发送任务时主线程的 CLI `--version` 探测、密钥读取与工作区扫描开销（缓存 + 启动预热）。

### 测试

- 新增 `tests/test_harness_pause_201.py`：覆盖运行中工具安全暂停点、暂停后同一 Session 继续、
  项目活跃对话/草稿隔离与服务实例恢复、新对话归档与历史会话激活、阻塞原因与状态汇总、
  中间/最终 ZMX 角色判定、桥接/UI/状态栏入口。
- 全量离线 pytest 通过（无真实模型/OpticStudio 调用）；真实 GUI/CLI 验证：项目切换不重新加载、
  切换期间后台任务持续执行、切回恢复对话与新消息、真实 Z Code CLI 暂停（显示正在暂停→已暂停）
  并以 `--resume` 原 Session 继续成功、后台完成消息恢复。

---

## [2.0.0] — 2026-12-16

主题：**ODA 2.0.0 — Z Code Harness 对话工作台、通用模型配置与一键交付**。

### 新增

- **Z Code Harness 主流程**：ODA 定位为专业光学设计工作台，需求/项目/会话/日志/结果可视化由 ODA 管理，
  理解、检索、脚本编写、Zemax/ZOS-API 修改与优化、反思与交付由 Z Code CLI 自主执行；
  每个设计任务保持一个连续 Z Code 会话与独立工作区（`Harness/<task_id>`），支持补充指令排队、
  停止与继续（`--resume`），原始输入/Seed 资产只读并校验 SHA256。
- **Harness 任务服务与桥接**：新增 `app/harness_service.py`、`app/harness_prompt.py` 与
  `tools/harness_optical_ops.py`；支持真实 CLI 轨迹（rollout/log）读取、任务结果
  `oda.harness_result/1` 扫描与完整性检查、任务恢复与断线重连。
- **精简对话工作台**：默认入口改为「对话」（`#/chat`），只保留用户指令、Z Code 真实回复、
  简洁执行状态与本次设计结果；旧工作流卡片/阶段提示拒绝候选列表移出主对话，保留在
  「高级光学视图」中按需访问。
- **按需历史与上下文隔离**：历史任务与项目候选仅在点击「历史」时加载；新任务不读取/不注入
  无关历史候选或失败案例；当前会话反馈由 Z Code 会话上下文保留。
- **通用 AI 供应商/多模型配置**：新增 `app/provider_store.py`；支持自定义供应商名称、Base URL、
  API 格式（OpenAI Chat Completions / OpenAI Responses / Anthropic Messages / Google Generative AI /
  Google Interactions）、API Key 与多模型列表；支持新增/编辑/删除/启用/禁用、模型切换与真实连接测试。
  密钥使用 keyring（失败回退 DPAPI），界面掩码展示，不写入 `providers.json`、日志、任务文件或连接测试结果；
  兼容迁移旧 `ai.provider/ai.model/ai.endpoint` 配置。
- **轻量启动与性能优化**：对话工作台使用轻量载荷（跳过重型分析/版本数据），完整光学数据后台加载，
  打开高级光学视图时才激活；Harness 产物扫描改为增量 stat 签名 + 后台线程；供应商连接测试异步执行；
  CLI stdout 原始 JSON 仅落盘，不再写入活动日志/状态轮询，长任务期间界面保持流畅。
- **一键构建、部署与长期交付机制**：新增 `tools/release_deploy.py`（及 `.cmd`），统一
  测试 → 构建安装包 → 关闭运行中 ODA → 备份旧安装 → 覆盖安装 → 更新桌面快捷方式 →
  通过快捷方式启动并校验版本/路径 → Git 提交/标签 → 构建与部署源清单校验；
  失败自动回滚到上一可用版本。交付规范写入 `AGENTS.md`。

### 改进

- **Phase 3.1.1 Guided Flow**：需求助手引导式问答与证据/假设来源追踪完善，失败重试保留草稿。
- **Phase 3.2 真实闭环**：真实 GUI → Design Contract → 真实 Z Code CLI Agent → ZOS-API/OpticStudio
  → 候选管理 → 独立 OpticStudio + Optiland 评价 → Supervisor 多轮 → 最终交付链路打通。
- **Phase 3.2.1 恢复与预算**：Workflow Budget v2 按任务状态机、超时/崩溃恢复、真实 CLI 调用证据、
  提示词检索过滤与审计、Agent merit 覆盖、Worker 证明与真实 OpticStudio GUI 检查。
- **界面布局与状态**：对话页无多余滚动条、顶栏操作单行排列、模型选择器首屏即加载、完成/停止状态清理，
  长错误堆栈缩略显示，避免重复状态消息。
- **版本一致性**：`app/config.py` 版本升级至 `2.0.0`（构建号 `2026.12.16`），同步更新
  `version_info.txt`、安装脚本与 UI 版本徽标；新增 `v2.0.0` 发布标签。

### 修复

- 修复 Provider 协议校验仅允许 `openai-chat-completions` 导致其他 CLI 实际支持协议无法用于
  Harness Profile 的问题；5 种协议现均可生成 Z Code personal provider 配置。
- 修复对话页首次加载时 QWebChannel 尚未就绪导致模型选择器显示「未配置」的问题；增加桥接就绪事件与重试。
- 修复连接测试使用 Python 默认 UA 被 Cloudflare 误拦截（如 403/1010）及错误响应可能回显密钥的问题；
  改用真实浏览器 UA 并在返回内容中脱敏 API Key。
- 修复任务输出原始 JSON 进入活动日志/每次轮询状态导致载荷膨胀的问题；修复失败/完成状态残留过期工具提示。
- 修复安装器/发布版本元数据同步与发布一致性检查（新增预构建源码门禁）。

### 测试

- 离线 pytest：`481 passed, 2 skipped, 3 deselected`（不调用真实模型或 OpticStudio）。
- 真实开发版 GUI 验证：界面输入/键盘/粘贴、供应商新增/编辑/连接测试/启用禁用/删除、
  模型切换与安全存储迁移、自定义 API 格式经真实 Z Code CLI 执行、真实 `Z Code`
  Harness 任务（5 次模型请求，`SUCCEEDED`）、历史任务按需加载。
- 部署验证：通过桌面快捷方式启动 2.0.0 安装版，核对 EXE 版本、运行路径、安装覆盖与用户数据保留。

---

## [1.3.0] — 2026-11-07

主题：**Phase 1 — Design Contract v2 与四种交互模式**。

### 新增

- **设计契约 v2**（`oda.requirement/2`）：每个参数带六类来源标注
  （user_specified / derived / assumed / suggested / measured / unknown）、证据与确认状态；
  明确区分硬性指标 / 可优化指标 / 自主假设 / 待确认条件 / 验收方式；
  新增 `app/design_contract.py` 与统一服务层 `app/contract_service.py`。
- **v1 → v2 迁移**：首次读取 v1 requirement.json 时内存迁移，首次 v2 保存时自动备份
  `requirement.v1.bak.json`；原始输入、历史、REV 全部保留。
- **四种交互模式**（Guided / Assignment / Learning / Expert）：读取同一份契约；
  Guided 一次只问一个最关键问题；Assignment 输出题目规定 / 项目历史确认 / 系统建议 /
  设计自由度四类分解；Learning 按 8 节参数化课程讲解一阶参数、LDE、MTF、Merit Function；
  Expert 提供批量编辑 + 单位/依赖校验。模式切换不改动参数与历史。
- **工程审查三级结果**（`resources/copilot/knowledge/feasibility.py`）：
  A 物理一致性（确定性公式：NA↔F/#、衍射截止、奈奎斯特、像圆覆盖、共轭关系、浸液极限）；
  B 工程实现风险；C 难度粗评（低/中/高/研究级，序数评级，不含伪概率）。
  每条结论带约束 / 依据 / 证据 / 尚未验证前提 / 下一步。
- **专业提示词生成**：按 Initial Design / Design Review / Optimization / Verification
  四阶段从契约编译，提示词中的数字全部可追溯到契约参数。
- **需求审查页**：A/B/C 三级结果 + 难度 + 总判定（初步可行 / 有关键风险 /
  存在已确认的约束冲突 / 信息不足），关键问题先行、依据按需展开。
- **桥接**：新增 `contractCall(method, payload)` 同步服务槽与 `contractSaved` 信号；
  前端删除重复解析逻辑（1.2 的"双真相源"风险 #6 关闭）。
- **知识层修复**：系统类型识别顺序修正（内窥镜不再被误判为显微物镜）；
  望远镜放大率不再取负；新增 CCD 靶面 / EPD / MTF / 畸变 / 总长 / 片数 / RMS Spot 提取。


## [1.2.0] — 2026-11-07

主题：**产品精修与核心体验修复** —— 真实性优先，最小必要修改。

### 新增

- **项目级需求状态**（`oda.requirement/1`）：`Projects/<id>/requirement.json` 保存用户原始输入、
  结构化参数、硬性约束、自主假设、待确认条件、修改历史与需求版本（REV，单调递增）。
  新增 `app/requirement.py`；桥接新增 `saveRequirement` / `aiParse` / `saveIterationRecord` 槽。
- **规则化参数解析**（本地，无模型）：从中文/英文需求文本提取 EFL、F/#、EPD、NA、放大率、
  视场（全/半视场语义）、波段、探测器、MTF、畸变、总长、片数、RMS Spot、工作距离、盖玻片；
  自动区分成像物镜 / 显微物镜（有限共轭）。解析结果全部标注来源。
- **真实 AI 需求解析**（可选）：`app/ai_client.py` 调用已有 Provider 设置（OpenAI-compatible），
  失败/超时自动回退规则解析并如实标注；API Key 走安全存储，绝不写入日志。
- **手动填写模式**：AI 未配置或规则未提取到参数时，可在结构化面板直接填写参数。
- **真实版本 3D Layout**：分析页 3D 导出改用每个版本自带的 `images/layout_3d.png`
  （适配器 base64 内嵌），任何项目的真实导出都能显示；无导出时显示诚实空块。
- 迭代计划保存到 `Projects/<id>/iterations/iteration_plan_*.json`，带保存反馈 toast。

### 修复（真实性）

- **修复：Design Assistant 预置 Cooke 示例**——不再把"50 mm F/5 全视场 20°"当成用户需求；
  空项目显示引导 + 示例按钮（示例只填充输入框，解析后才写入项目）。
- **修复：全视场/半视场像高计算**——全视场 20° 现在正确按半视场 10° 计算
  （h = EFL·tan(ω_half) = 8.82 mm @ EFL 50），不再错报 18.20 mm；有限共轭不使用角度公式。
- **修复：无需求时显示虚构分数**——没有有效需求输入时需求审查显示"尚未审查"，
  不显示 97/100 等分数；保留评分时公开定义（100 − 未达×12 − (待核验+未设定)×3），
  缺失/未设定数据一律记为待核验，**不计为通过**。
- **修复：所有项目共用 Cooke 目标**——`project_data.py` 的固定 targets 已删除；
  目标只来自本项目需求，未设定显示"未设定"，绝不借用其他项目阈值（pytest 断言）。
- **修复：诊断虚构置信度**——CONF 0.82/0.61 等假置信度删除；改为本地规则诊断
  （T/S 分离、场曲位移差、Spot 椭圆度、Airy 比），输出"证据 n 条 · 强度 强/中/弱"。
- **修复：Cooke 专属模板**——工程提示词、审查记录、迭代记录、分析摘要的标题/内容/
  文件名全部改为按当前项目与需求版本动态生成（`design_brief_<pid>_rev<n>.md` 等）。
- **修复：光路 SVG 硬编码 Cooke 几何**——zMax/yMax/光阑面/面标签范围/视场标签/aria
  全部从当前数据推导。
- **修复：数据说明弹窗固定 Cooke/显微文本**——按当前项目版本动态生成 REAL/SYNTH/MISSING。

### 修复（真实闭环，测试中发现的真实 bug）

- **修复：采集结果永远无法归档**——`_on_ingest_finished` 引用不存在的
  `ingest_runner.projects_dir` 属性，导致每次采集完成后弹出"导入失败"（1.1 起）。
- **修复：CLI 采集进程挂起不退出**——extension 模式不再调用 `CloseApplication()`
  （会挂起 pythonnet 且会关掉用户 GUI）；CLI 输出落盘后确定性退出（`os._exit`）。
- **修复：冻结版把 GUI EXE 写入 `zemax.python` 设置**——默认值不再用 `sys.executable`；
  Python 运行时校验名称，污染的设置自动回退检测。
- **修复：Copilot 环境检测不刷新 Zemax 安装**——惰性解析安装路径。
- **修复：payload 含 WindowsPath 无法注入**——knowledge_cases 的 version 改为可序列化索引。
- **修复：bridge `ingestFinished` 信号声明但从未发出**。

### 变更（UI 精修）

- 首页：需求输入为视觉中心，当前项目压缩为单行条；删除路径等重复信息。
- 面包屑改中文（首页 · 需求助手 / 需求助手 / 需求审查 / 光学知识库 / 成像分析 / 设计迭代）。
- 需求助手：AI 状态诚实提示（未配置→规则解析说明；已配置→真实调用说明）；REV 徽章实时；
  结构化面板每行可编辑；去装饰性"演示解析/REV 1.2"徽章。
- 需求审查：问题与建议优先，完整检查依据可展开/收起；判据列区分
  用户目标 / 工程建议阈值 / Zemax 实测（版本号）；一阶关系标注近轴公式与共轭假设。
- 分析页：指标条对照用户目标（未设定→"未设定"）；MTF 图目标线来自需求。

### 测试

- pytest 19 passed（新增需求持久化/目标派生/图像内嵌/AI 客户端 6 项）。
- Playwright 41 项全过：空项目无 Cooke 预置、100× 需求正确解析、像高 8.82 mm、
  项目目标隔离、三分辨率（1366/1440/1920）无溢出、迭代空态诚实。
- 桌面闭环 13/13：真实桥接 → requirement.json 落盘 → REV 单调 → 需求不串项目。
- **真实 Zemax 采集端到端 8/8**：启动 OpticStudio → 导入 ZMX → 桌面采集入口 →
  ZOS-API 真实分析 → analyses/ 归档 → payload/Layer 图像/指标全部真实。

---

## [1.1.0] — 2026-11-07

主题：**桌面 UX 与产品架构重构** —— Assistant-first + Workspace-centric。

### 新增

- **Assistant-first 首页（00 新建设计）**：欢迎标题、大需求输入框、示例需求一键填充、`新建光学设计` / `导入 ZMX 工程` 入口、当前项目卡片与最近项目网格；无项目时完全可用。
- **通用项目数据适配器** `app/project_data.py`（`ProjectDataAdapter`）：
  - 统一目录约定 `Projects/<id>/{project.json, designs/, analyses/, references/, iterations/, reports/}`，兼容旧 `versions/`；
  - 8 项职责：识别项目、加载元数据、识别 ZMX、加载分析结果、数据版本、模型哈希、陈旧检查、向 UI 传递统一结构（`schema: oda.project/1`）；
  - 输出统一 payload（项目信息 + availability + versions + 遗留工作台形状 data + knowledge_cases），五页全部由 payload 驱动。
- **真实 Zemax 采集入口**：`app/copilot.py`（环境检测 + QProcess 采集运行器），调用 `optical_design_copilot` 的 `core.cli ingest`；CLI 最小化新增 `--projects-dir` 标志（供桌面应用把结果直接写入工作区）。采集完成后结果归档到 `Projects/<id>/analyses/<vid>/` 并切换到成像分析页。
- **示例项目双载入**：Cooke Triplet 50 mm 与 Microscope 100×/0.90 各自作为独立项目通过适配器加载，互不借用数据。
- **设置中心新增 Copilot 后端分区**：Copilot 根目录选择、Python/ZOS-API 就绪状态展示。
- `CHANGELOG.md`（本文件）。

### 变更

- **左侧导航重构**：00 新建设计（首页）→ 项目区（最近项目 + 工作区）→ 光学模块 01–05（需求助手/设计审查/光学知识库/成像分析/设计迭代）→ 底部 设置/帮助/关于；模块自由切换、互不锁定。
- **顶部项目上下文条**：工作区 / 项目 / 页面面包屑 + 项目元信息（类型、状态、版本）。
- **原生状态栏最小化**：仅保留 工作区 · 项目 · Zemax · AI · 任务 五个真实状态芯片；版本与采集时间移入"关于/诊断"。
- **前端去 Cooke 静态绑定**：`app.js` 全部数据改为从 `window.ODA_PAYLOAD` 注入；需求审查、成像分析、设计迭代、知识库在无数据时显示诚实空状态（不画替代图形、不显示假 MTF/假 Spot/假波前）。
- **数据注入方式**：`QWebEngineScript`（MainWorld, DocumentCreation）注入 `ODA_CONTEXT`/`ODA_PAYLOAD`，替代按 data_bundle 分支加载。
- **视觉细节**：导航数值标签、4px 间距网格、聚焦态 2px Indigo 描边；数字增长动画移除（数据诚实性）。
- 交付文档（README / USER_GUIDE / TEST_REPORT / DELIVERY / BUILD）与截图更新至 1.1.0。

### 修复

- **修复：仅 `sample:cooke` 能进入工作台**——其余项目显示占位页。现在任何项目（含空白项目）都进入统一 Web 工作台，页面内容按 payload 真实渲染或显示空状态。
- **修复：`build.py` 资源复制用 1.0 归档覆盖 1.1 UI**——`resources/ui` 现为单一事实来源，仅在缺失时从归档播种；并新增持久迁移脚本 `tools/apply_v11_ui.py`。
- **修复：Web 状态栏在桌面模式下与原生状态栏重复**——桌面模式隐藏 Web 状态栏。
- **修复：首次加载偶发不触发**——`_web_started` 标志 + `about:blank` 判定问题。

### 数据诚实性

- 迭代候选只来自真实分析版本（拒绝 SYNTH C1–C6 占位数据）。
- 没有采集数据的项目：分析页/迭代页显示空状态与真实采集入口，不显示任何伪造图表。
- 空项目 payload `data = null`，跨项目数据泄漏有 pytest 断言（`test_adapter_no_cross_project_leak`）。

### 已知限制

- 真实采集需要 Zemax OpticStudio 运行且 ZOS-API 可用；未满足时按钮如实提示环境限制，不伪装成功。
- 新建项目的分析/迭代页在完成一次真实采集前为空状态（设计使然）。
- 安装包未做代码签名（SmartScreen 可能提示）；自动更新系统按需求未引入。

---

## [1.0.0] — 2026-11-06

主题：**桌面化** —— 从 Web 原型到独立 Windows 应用。

### 新增

- PySide6 原生外壳：主窗口、菜单（文件/视图/工具/帮助）、原生状态栏、启动 Splash、错误恢复。
- 设置中心（通用/AI/OpticStudio/工作区/关于）与真实生效项（主题、启动页、API Key keyring→DPAPI 安全存储）。
- 工作区管理器：创建/打开/切换/最近；项目导入 ZMX；工作区隔离目录。
- 后台任务、日志查看器、诊断包、关于页。
- Inno Setup 安装/卸载（用户级，卸载保留工作区数据），窗口几何与启动页记忆。
- PyInstaller one-dir 构建 + 冒烟测试模式（`--smoke-test`）。

### 数据

- Cooke Triplet 示例由 `optical_design_copilot` 真实 ZOS-API 采集管线产出（metrics/system/MTF/Spot/RayFan/Wavefront/FC/3D），无任何手填数据。
