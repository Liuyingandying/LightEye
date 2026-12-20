# `knowledge/` — 光学知识层

光眼的知识层读取处方、分析数据及来源索引。公开版自带 LE50 两种结构及 Optiland 追迹结果，保留历史课题的参考索引。历史资料未随软件分发。

### 资料路径与验证

- `sample-data/` 相对软件的 `resources/sample_data` 解析，适用于源码和安装版，LE50 的运行方法见根目录 REPRODUCIBILITY.md。
- `local-research/` 表示用户另行合法获得的资料。可在启动前用 PowerShell 设置 `$env:LIGHTEYE_RESEARCH_ROOT = "D:\MyResearch"`，将该前缀后的相对路径放在此目录内。不要把原始资料加入仓库。默认关闭，禁止通过当前工作目录隐式加载。
- `records.load_corpus()` 按 SHA-256 核验处方、指标和对应证据。仅内置示例的 JSON 按 Git 规则把 CRLF 统一成 LF，ZMX 和本机研究资料均按原始字节计算。缺少历史文件时，仅检索来源信息或历史经验摘要，历史验证等级保存在 `historical_verification` 或 `historical_evidence_level`。`asset_status` 为 `metadata_only` 或 `invalid` 的案例不能创建处方候选。提示词记录中的 `catalogue_record` 表示索引条目的摘要，`prescription` 表示可用处方的摘要。
- 自动选择仅使用本机验证通过的 ZMX，且要求至少具备数值追迹证据。`traced` 表示通过光学引擎获得了结果，工程验收和实物测量仍需另行进行。

## 1. 四个公开 API

```python
from knowledge import review, diagnose, promptgen, requirements

rv   = review.review(osd, analyses, metrics)                    # 设计审查
dg   = diagnose.diagnose(osd, analyses, metrics)                # 像差诊断
pr   = promptgen.next_round_prompt(osd, analyses, metrics, rv, dg)  # 下一轮优化提示词
spec = requirements.parse_requirements("100×/NA0.9 干式显微物镜，WD 1.2 mm")
txt  = requirements.design_prompt(spec)                         # 首轮设计提示词
```

命令行：

```bash
python -m knowledge.cli review   microscope_100x          # 默认 latest 版本
python -m knowledge.cli review   microscope_100x 20261104_214656_stage5_final
python -m knowledge.cli diagnose microscope_100x
python -m knowledge.cli prompt   microscope_100x
python -m knowledge.cli requirements "100倍干式显微物镜，NA 0.9，工作距离 1.2mm，可见光"
python -m knowledge.cli full     microscope_100x          # 审查 + 诊断 + 提示词
python -m knowledge.cli kb                                # 知识库自检
python -m knowledge.cli projects                          # 列出项目与版本
```

`review` / `diagnose` / `prompt` 会把 JSON 写进版本目录
（`review.json` / `diagnosis.json` / `prompt.json`），Workbench 与 MCP 直接读取。

`version_id` 可省略（取 `project.json["latest"]`），也接受**唯一前缀**
（例如 `stage5`）——因为 ingest 每次都会重新生成带时间戳的版本号。

---

## 2. 目录结构

```
knowledge/
├── __init__.py        惰性导出（避免与 kb 形成循环导入）
├── measure.py         所有派生测量（矢高、边缘厚度、MTF 探针、FCD、光扇统计…）
├── checks.py          规则检查函数注册表 CHECKS + 来源交叉校验
├── review.py          设计审查引擎
├── diagnose.py        像差诊断引擎
├── promptgen.py       下一轮优化提示词生成
├── requirements.py    自然语言需求解析 + 首轮设计提示词
├── cli.py             命令行
└── kb/
    ├── _schema.md     schema 说明
    ├── __init__.py    加载与校验（fail fast）
    ├── design_rules.yaml   29 条定量规则
    ├── aberrations.yaml    10 条像差条目
    └── sources.yaml        13 条书目
```

---

## 3. 规则库 schema

完整说明见 [`kb/_schema.md`](kb/_schema.md)。最小示例：

```yaml
- id: MAN-CT-001
  title: "元件中心厚度下限（按直径分档）"
  category: manufacturability          # geometric|chromatic|manufacturability|spec|convention|performance
  applies_to: [any]                    # any | microscope_objective | cooke_triplet | photographic | ...
  predicate: "CT >= ct_min(D)"         # 给人/LLM 看的数学描述，不执行
  check: center_thickness              # 给代码执行，必须注册在 checks.CHECKS
  params: {table: [[3,6,0.6],[6,10,0.8]], absolute_floor: 0.30}
  threshold: {value: 0.30, unit: mm, comparator: ">="}
  severity: major                      # critical|major|minor|info
  rationale: "为什么这条规则存在"
  source:
    kind: handbook                     # standard|handbook|textbook|paper|practice|inference
    ref: "光学设计手册（光学设计大作业用）第二章 第三节 4，表 2—22"
    confidence: high
```

### 3.1 `predicate` 与 `check` 的分工

- `predicate` 是**描述**，给人看、给 LLM 看，不执行。
- `check` 是**执行键**，必须在 `checks.CHECKS` 里注册。
  未注册的 `check` 会被加载器标记 `implemented: False`，审查时计入
  `skipped_rules` 并单独报告 —— **绝不假装检查过**。

### 3.2 检查函数的返回值

```python
{"value": <float|None>, "threshold": <float|None>, "unit": str,
 "passed": bool|None, "evidence": str, "detail": dict|None,
 "severity_override": str|None}
```

`passed=None` 表示**数据不支持这条检查**，审查引擎计为 skipped，不计为 passed。
这是本工具保持诚实的关键机制。

---

## 4. 来源政策（项目硬要求）

| `source.kind` | 含义 | 允许的 confidence |
|---|---|---|
| `standard` | 国标/部标条文，可指到表号 | high |
| `handbook` | 手册/教材的具体章节或表号 | high |
| `textbook` | 经典教材的定性结论（**不编页码**） | medium |
| `paper` | 专利/论文中的具体条件式 | medium |
| `practice` | 车间/工艺经验值，**不是标准** | medium |
| `inference` | 本项目的工程推断，**无外部出处** | low |

加载器会强制：

- `inference` 的条目**不能**标 `confidence: high`（直接抛 `KBError`）；
- `standard` / `handbook` / `textbook` / `paper` 必须给出 `ref`；
- `ref` 必须能在 `sources.yaml` 里解析到条目（`python -m knowledge.cli kb` 会检查）。

**绝不编造章节号。** 不确定页码时只写书名 + 主题，并把 confidence 降到 medium。

当前分布（`python -m knowledge.cli kb` 实测）：

```
规则 29 条 / 已实现 29 条 / 像差 10 条 / 书目 13 条 / 来源引用全部可解析
按来源类型：handbook 4 · inference 8 · paper 1 · practice 7 · standard 2 · textbook 7
```

---

## 5. 如何新增一条规则

1. **先确认能测。** 在 `measure.py` 里找到或新增一个派生量。
   如果数据里根本没有这个量，就不要写这条规则——写进 `skipped` 比编造好。
2. **写检查函数**，加进 `checks.CHECKS`：

   ```python
   def my_check(osd, analyses, metrics, params):
       ...
       return _res(value, threshold, unit, passed, "中文证据，含具体数值")
   ```

   - 数据不足时返回 `_skip("原因")`，不要返回 `passed=True`。
   - 证据字符串必须**包含实测数值**，因为审查输出直接引用它。
3. **在 `design_rules.yaml` 里加条目**，`check` 填函数名。
4. **在 `sources.yaml` 里加书目**（如果是新来源）。
5. **跑自检**：`python -m knowledge.cli kb`，确认 `implemented` 为 ✓、来源可解析。
6. **跑真实数据**：`python -m knowledge.cli review <project>`，
   确认新规则在真实处方上给出的数值合理（不是 0、不是 nan、不是全量误报）。

---

## 6. 审查评分模型

```
raw   = Σ weight(severity) / sqrt(检查数) × 10
score = 100 · exp(−raw / 60)
weight: critical 30 · major 12 · minor 4 · info 0
```

- 用 `sqrt(检查数)` 而不是 `检查数` 作除数：**系统性失效**（大量规则同时不满足，
  这正是"设计坏了"的样子）应比单个孤立问题罚得更重。
- 指数衰减保证分数**不会饱和到 0**，两个都很差的系统仍可比较。
- 任一 `critical` 直接把结论钉为 **不通过**，与分数无关。

结论分级：`critical>0 → 不通过`；`score≥85 且无 major → 通过`；
`score≥60 → 有条件通过`；否则 `不通过`。

---

## 7. 这套东西能判断什么、不能判断什么

### 能判断（有真实数据 + 有明确判据）

- **几何合法性**：口径跑出球面、边缘厚度为负、中心/边缘厚度低于国标分档值。
- **可加工性**：`|R|/D`、面倾角、半径范围、空气间隔、胶合件配对、胶合面 ΔCTE。
- **建模正确性**：重复视场、波长/主波长设置、光阑半口径与相邻面的一致性。
- **行业约定**：显微物镜倍率 `M = f_管镜/f_物镜`、盖玻片 0.17 mm。
- **像差预算**：像散/场曲（以像方焦深为尺度）、畸变、中频 MTF、点列图 vs 艾里斑、
  波前 RMS（Marechal）、圈入能量。
- **像差诊断**：从 T/S 分裂、FCD 曲线形状、光扇奇偶对称性、点列图长宽比、
  逐波长差异，给出**带数值的排序**。

### 不能判断（诚实清单）

1. **绝对成像质量**。本工具只做"是否达标"的规则判断，不做与竞品的对比，
   也不预测实际使用中的主观观感。
2. **公差与装配**。ΔCTE、偏心、倾斜这些是**敏感项提示**，不是 Monte-Carlo
   公差分析结果。真正的公差预算需要 Zemax 的公差工具。
3. **杂散光、透过率、镀膜、热分析**。数据契约里没有这些。
4. **非旋转对称面**（自由曲面、XY 多项式）的矢高与可加工性——按局部近似处理，
   结果不可信。
5. **横向色差的直接测量**。当前 `analyses.json` 的 spot 只保存每个视场
   第一个波长的参考坐标，无法直接比较不同波长的像高。诊断引擎会明确报告
   "该签名无法评估"，而不是猜。
6. **二级光谱的波前判据**。只有主波长的波前 RMS，无法据此判断 g 线残余；
   只能从玻璃对的 ΔPgF 做**处方级先验**判断。
7. **阈值本身的权威性**。`inference` 类阈值（中频 MTF 目标、像散/焦深预算、
   光阑口径比）是工程判断，**不是标准**。它们可以被 `requirements` 覆盖，
   也应当被有经验的工程师质疑。

### 已知的数据陷阱（`measure.py` 已防御）

| 陷阱 | 处理 |
|---|---|
| `analyses.spot.mean_radius_um` = 8.7e8（单位换算 bug） | 从不使用，一律从逐视场逐波长重算 |
| `metrics.first_order.real_fno` 实际是 PMAG | 从不当作 F 数 |
| `radius = 0.0` 表示**平面**（不是零半径球面） | `radius_of()` / `is_plane()` 统一处理 |
| 光阑面半口径 30 mm、管镜面 80 mm 不是抛光口径 | `mechanical_surfaces()` 按"超过上游最大值 3 倍"识别并排除 |
| 盖玻片两面的 `semi_diameter` 不同（0.1265 / 0.2772） | 元件口径取两面较小值 |
| `osd.surfaces[i].glass` 只有 `name`，没有 nd/vd | `GLASS_CATALOG` 内置目录值兜底 |

---

## 8. 实测输出（真实数据）

### 8.1 `microscope_100x` 审查结论

```
结论   : 不通过        评分 : 0.6/100
检查   : 评估 29 条，通过 13 条，未评估 0 条
严重性 : critical 2 / major 7 / minor 4
```

关键发现（全部由数据算出，非硬编码）：

| 规则 | 实测值 | 阈值 | 来源类型 |
|---|---|---|---|
| MAN-ET-002 边缘厚度为负 | **−1.2231 mm**（L7，面 12–13） | > 0 | handbook 表 2—22 |
| MAN-ET-001 边缘厚度下限 | −1.2231 mm | ≥ 0.40 mm | handbook 表 2—22 |
| MAN-CT-001 中心厚度下限 | 0.3502 mm（口径 3.964 mm） | ≥ 0.60 mm | handbook 表 2—22 |
| SPEC-FIELD-001 重复视场 | 视场 1、2 均为 (0, 0) | 无重复 | inference |
| SPEC-STOP-001 光阑口径 | 30.0 mm vs 相邻 2.1459 mm（比值 13.98） | ≤ 5 | inference |
| SPEC-CONV-001 倍率约定 | 200/2.2329 = 89.57× vs PMAG −100（−10.43%） | ±5% | standard |
| PERF-MTF-001 中频 MTF | **0.1652** @ 20.5 lp/mm | ≥ 0.20 | inference |
| MAN-CTE-001 胶合面 ΔCTE | 7.94×10⁻⁶ /K（S-FPL53 / N-KZFS11） | ≤ 1.5×10⁻⁶ | practice |
| MAN-RD-001 \|R\|/D | 0.530（面 8） | ≥ 1.20 | practice |
| MAN-SLOPE-001 面倾角 | 70.59°（面 8） | ≤ 55° | practice |

### 8.2 `cooke_triplet` 对比

| 版本 | 评分 | 结论 | 主要问题 |
|---|---|---|---|
| `..._baseline` | 20.2 | 不通过 | 中频 MTF 0.0023、RMS/艾里斑 4.82 |
| `..._optimized` | 3.8 | 不通过 | 边缘厚度 0.50 mm（< 0.80）、中心厚度 0.70 mm（< 1.00） |

优化版像质略有改善但引入了**可制造性退化**（F2 中心厚度 1.00 → 0.70 mm，
SK16 边缘厚度 1.00 → 0.50 mm）——这正是审查层存在的意义：优化器不会自己
报告"我为了 MTF 把零件做薄了"。

### 8.3 像散/场曲的归一化尺度（为什么不用像高、也不用焦深）

| 系统 | 物方 NA | 像方 NA′ | 像方 F/# | 艾里斑半径 r | 最大像散 | 像散 / r |
|---|---|---|---|---|---|---|
| `microscope_100x` | 0.90 | 0.0090 | 55.56 | 39.82 µm | 10.743 mm | **269.8** |
| `cooke_triplet` | 0.20（F/5） | 0.1000 | 5.00 | 3.355 µm | 0.281 mm | **83.7** |

（r = 1.22·λ·F/#_image，λ 取主波长；NA′ = NA / |PMAG|，无 NA 时取 1/(2F#)。）

绝对像散相差 **38 倍**（10.743 / 0.281），归一化后相差 **3.2 倍**（269.8 / 83.7）。
两个尺度都不能乱选，这是实际踩过的坑：

- **不能用像高归一化**：显微物镜像高 11 mm 由管镜决定，而约束成像的是物方视场
  0.11 mm。用像高会得到 10.743/11 = 0.98 这种"几乎等于 1"的荒谬比值。
- **不能用焦深归一化**：`DOF = λ/(2·NA′²)`，显微物镜像方 NA′ 只有 0.009，
  焦深长达 3.63 mm，10.7 mm 的像散只相当于 2.96 个焦深——**会"轻松通过"**。
  而 Cooke 的焦深只有 27.5 µm，0.28 mm 的像散反而是 10.2 个焦深。
  用焦深归一化会得出"Cooke 比显微物镜差 3.4 倍"的结论，与 MTF 证据矛盾。
- **正确做法：艾里斑半径**。Zemax 报告的焦移在像方，艾里斑半径也在像方，
  两者同尺度。像散达到 1 个艾里斑时 T/S 像面才真正分离。

`GEO-AST-001` / `GEO-FC-001` 因此统一以 `×Airy` 为单位，
预算按应用类给出（显微物镜 150、三片式/照相 60、望远 40）。

---

## 9. 已知限制与后续

- `review` 的 `recommendation` 是按规则 id 查表生成的，覆盖了当前 29 条规则；
  新增规则时**必须同时补 `review._recommendation_cn` 的表项**，否则会落到
  通用兜底文案。
- `diagnose` 的签名阈值（例如"odd > 0.5 × 轴上 RMS"）是工程判断，
  在 `diagnose.py` 的 `_sig_*` 函数里逐条注明，可被质疑和调整。
- `promptgen` 的候选变量选择基于"面在系统中的位置 + 主导像差"，
  不是 Zemax 的敏感度分析结果。真正的变量选择应结合公差/敏感度数据。

---

## 附录：三个必须记住的技术陷阱

这三条都是实际调试中踩出来的，写在这里避免重犯。

### 1. Zemax 的「无限半径」是 `0.0`

`ZOS-API` 对平面返回 `Radius = 0.0`（LDE 里显示 `Infinity`）。
直接存 0 会让所有基于 `|R|` 的检查在平板和探测器窗口上**报假阳性**：
矢高无解、`|R|/D = 0`、面倾角 90°。

**解决**：
- `core/osd.py` 的 `_radius()` 把平面归一化为 `inf`，并保留 `is_plane` 标记；
- `knowledge/measure.py` 的 `radius_of(s)` 是唯一正确的读取入口，
  **不要**再用 `_f(s.get("radius"), 0.0)`（它会把 `inf` 变成 `0.0`）。

### 2. 像方 NA 的焦深公式在显微物镜上失效

`DOF = λ/(2·NA'²)` 在 NA' = NA/|M| = 0.9/100 = 0.009 时给出 **3.6 m**，
于是 10.7 mm 的像散「轻松通过」—— 这是错的。

公式假设像差与 NA 在**同一空间**测量，但显微物镜的分辨率由**物方** NA 决定，
而 Zemax 报告的场曲焦移是**像方**的。

**解决**：改用**像方艾里斑半径**作为标尺：

```
r = 1.22 · λ · F/#_image,   F/#_image = 1/(2·NA')
像散 = |T − S| / r   （单位：× Airy）
```

实测：显微物镜 **269.8× Airy**（预算 150），Cooke **82.9× Airy**（预算 60）——
两者都是真实超标，而不是公式假象。

### 3. 图像面会被当成光学面

很多模型的图像面 `comment` 为空，只按 comment 排除会漏掉它，
导致对探测器平面报「口径跑出球面」。

**解决**：`measure.real_surfaces()` 按**索引**排除最后一个面，而不只依赖 comment。

---

## 附录：评分模型校准

```
raw   = Σ weight(severity) / sqrt(checked) × 10
score = 100 × exp(-raw / 60)
weight: critical=30, major=12, minor=4, info=0
```

| 情形（checked=20） | raw | score |
|---|---|---|
| 无问题 | 0 | 100 |
| 1 minor | 9 | 86 |
| 1 major | 27 | 64 |
| 1 major + 2 minor | 45 | 48 |
| 1 critical | 67 | 33 |
| 3 major + 5 minor | 125 | 12 |
| 1 crit + 3 maj + 5 min | 192 | 4 |

用 `sqrt(checked)` 而非 `checked` 作除数，是为了让**系统性失败**（很多规则同时
不满足，正是设计崩坏的样子）比**单个孤立问题**罚得更重。

有 `critical` 时结论一律为「不通过」，与分数无关 —— 分数是相对质量指标，
不是唯一的门禁。

---

## 附录：这个系统不能判断什么

必须诚实说明，否则会误导使用者：

- **公差分析** —— 完全没有评估。可制造性只是几何规则，不是公差预算。
- **杂散光 / 鬼像** —— 未评估。
- **热分析 / 无热化** —— 未评估。
- **实际加工能力** —— 可制造性判据是通用经验值（`practice`），
  不同厂家差异很大，必须与加工方确认。
- **替代设计师判断** —— 本系统给出证据和候选方案，最终决策仍由人做。
