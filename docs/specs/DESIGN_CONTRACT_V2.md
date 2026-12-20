# Design Contract v2 规范 · `oda.requirement/2`

> 状态：Phase 1 已实现（commit 见 git log；实现：`app/design_contract.py`、
> `app/contract_service.py`、`resources/copilot/knowledge/feasibility.py`）
> 存储位置：`Projects/<project_id>/requirement.json`（与 v1 同文件，schema 字段区分版本）

## 1. 定位

Design Contract 是一个项目唯一的需求真相源（single source of truth）：

- 四种交互模式（Guided / Assignment / Learning / Expert）读取**同一份契约**；
  模式只改变交互与指导方式，不改变物理真实性标准。
- 需求审查（A/B/C 三级）、工程提示词生成、后续 Phase 2/3 的设计代理输入，
  全部以本契约为准。
- **诚实性约束（不变）**：用户没有提出的指标不能变成硬约束；缺失信息必须
  显式标注（待确认），不得用编造数值填补；没有 requirement.json 的项目就是
  "没有需求输入"。

## 2. 顶层结构

```json
{
  "schema": "oda.requirement/2",
  "version": 12,                        // REV，服务端权威：每次保存 +1
  "mode": "guided",                     // guided | assignment | learning | expert
  "raw_inputs":   [ {"text": "…", "time": "…", "origin": "rules|ai|v1"} ],   // 保留全部原始输入
  "conversation": [ {"role": "assistant|user", "time": "…", "text": "…"} ],  // 澄清线程
  "system_class":  "endoscope",         // 规范键：telescope / microscope_objective /
                                        //   endoscope / camera_lens / imaging_objective /
                                        //   scan_lens / spectrograph / other
  "system_type":   "内窥镜物镜",          // 显示名（中文）
  "application":   "",                  // 应用场景（自由文本）
  "usage_purpose": "visual",            // visual | photographic | both | other | ""
  "conjugate":     "finite",            // infinite | finite | afocal | ""
  "parameters":   { … },                // 核心参数单元表（§3）
  "hard_constraints":       [ {"key","label","value","unit","source","evidence"} ],
  "optimizable":            [ {"key","label","value","unit"} ],   // 用户授权的设计自由度
  "confirmed_constraints":  [ {"label","value","origin","evidence"} ], // 项目历史确认的约束
  "assumptions":  [ {"key","label","value","unit","reason"} ],
  "pending":      [ {"key","question","why","priority"} ],
  "acceptance":   {"criteria": [ {"metric","target","unit","condition"} ], "method": "…"},
  "glass":   {"domestic_only": false, "notes": "", "source": "unknown"},
  "stop":    {"position": "", "notes": ""},
  "history": [ {"time","action","summary"} ],     // ≤80 条，保存即追加
  "provenance": {"parse_source": "rules|ai|manual", "parse_model": "", "ai_used": false},
  "created_at": "…", "updated_at": "…",
  "legacy_v1": { … }                    // 仅迁移项目：原始 v1 dict 完整内嵌
}
```

## 3. 参数单元（cell）

`parameters` 的键为规范参数名，值为带来源的 cell：

```json
"working_distance_mm": {
  "value": 15.0,
  "unit": "mm",
  "source": "user_specified",     // 六类来源，见 §4
  "evidence": "澄清回答",
  "confirmed": true,              // 用户显式确认
  "set_rev": 6                    // 最后写入的 REV
}
```

规范键（`DC.PARAM_UNITS` 定义单位）：`efl_mm, f_number, epd_mm, na, magnification,
field_mode, field_deg, object_height_mm, image_height_mm, working_distance_mm,
object_distance_mm, image_distance_mm, sensor, sensor_width_mm, sensor_height_mm,
sensor_diagonal_mm, pixel_pitch_um, immersion, cover_glass_mm, band, wavelengths_nm,
primary_wavelength_um, mtf_freq_lp_mm, mtf_min, distortion_max_pct, spot_rms_max_um,
relative_illumination_min_pct, track_max_mm, element_count_max, max_diameter_mm,
exit_pupil_mm, tube_lens_focal_mm`。

## 4. 参数来源（source）— 六类，必填

| source | 含义 | 能否当硬约束 |
|---|---|---|
| `user_specified` | 用户原文/澄清回答/手动填写（以用户复核为准） | ✅（confirmed 后） |
| `derived` | 由其他已确认参数按公式推出（标注公式） | ⚠️ 需用户确认 |
| `assumed` | 系统为补缺口而做的假设（标注理由） | ❌ 必须单列 |
| `suggested` | 系统建议值（Assignment 模式的"建议"桶） | ❌ 必须单列 |
| `measured` | 真实 Zemax 采集值 | ✅（作为现状，非需求） |
| `unknown` | 未提供 | —（进入待确认） |

**写入规则**：解析/回答永远不会覆盖 `user_specified` 且 `confirmed` 的已有值；
只有专家模式（`set_cells`，`overwrite_user=True`）可以显式修改。二次解析遇到
冲突时保留原值并记录差异。

## 5. v1 → v2 迁移（无损）

- 触发：`DC.load_contract` 读到 `schema: oda.requirement/1` 时内存迁移。
- 映射：`raw_input → raw_inputs[0]`；`structured.state extracted/confirmed/manual →
  user_specified`（提取自用户原文），`assumed → assumed`；hard/assumptions/pending/
  history/provenance/REV 原样保留；原 v1 dict 完整内嵌 `legacy_v1`。
- 落盘：首次 v2 保存时自动把原 v1 文件备份为 `requirement.v1.bak.json`
  （存在则不覆盖）。旧文件永不删除。
- 兼容：v2 保存时始终派生 v1 形状的 `structured` 视图（`DC.v2_to_structured`），
  1.2 的适配器 targets 推导（`structured_to_targets`）无需修改即可工作。

## 6. 服务层（`app/contract_service.py`）

无状态；每次调用携带当前契约 JSON。`dispatch(method, payload)` 分发：

| method | 输入 | 输出 | 副作用 |
|---|---|---|---|
| `parse` | text | 解析后契约 + notes | 写参数（遵守 §4 覆盖规则） |
| `applyAi` | ai JSON | 归一化后契约 | 同上（AI 结果以用户复核为准） |
| `nextQuestion` | — | 单个最关键问题 | 无 |
| `answer` | key/value/as | 更新后契约 | 写值 / 跳过转 pending |
| `setMode` | mode | 仅 mode 变化的契约 | 追加一条 conversation 记录 |
| `assignmentDigest` | — | 四桶分解 | 无 |
| `learning` | lesson_id | 课程列表 + 参数化正文 | 无 |
| `review` | — | feasibility A/B/C + verdict + difficulty | 无（pending 自愈） |
| `validate` | — | errors / warnings | 无 |
| `setCells` | cells[] | 更新后契约 | 专家批量写（可覆盖，需校验） |
| `prompt` | stage | md + json | 无 |

解析与计算统一走 Python 知识层（`knowledge.requirements` / `knowledge.feasibility`）；
**前端不再重复实现解析逻辑**（1.2 的"双真相源"风险 #6 已关闭）。

## 7. 可行性结论（knowledge.feasibility）

- A 物理一致性（确定性公式，10 项检查）：NA↔F/#（无限共轭空气）、EFL/F/#/EPD
  三方自洽、衍射截止 `νc = 2NA/λ`、传感器奈奎斯特、视场↔像高（含全/半语义、
  有限共轭 `|m|·物高`）、像圆≥对角线、共轭关系 `1/s'−1/s=1/f`、望远镜无焦、
  NA≥1 需浸液、WD>0。每条 finding 带 `{id, severity, constraint, basis,
  evidence, unverified[], next_step}`。
- B 工程实现风险：类别化启发式（干式高 NA、大视场、内窥镜小外径、总长比、
  片数下限、色差负担…）。
- C 难度：序数评级 低/中/高/研究级 + 加权构成 + 资源粗评。**不含任何
  未经校准的概率数字**。
- 总判定：`存在已确认的约束冲突`（A 级 critical）＞ `信息不足，需进一步确认`
  （类型未知）＞ `有关键风险`（A/B 级 high 或难度高/研究级）＞ `初步可行`。

## 8. 桥接（`app/bridge.py`）

`contractCall(method, payloadJson) -> str`（`@Slot(str, str, result=str)`）：
入参 `{"contract":…, "save":true, "action":…, "summary":…}`，出参统一
`{"ok", "error", "saved", "rev", …}`。save=true 时由 `MainWindow.contract_service_call`
落盘（REV 服务端 +1、history 追加、payload 刷新）。
已知坑（本 Phase 实测）：`@Slot(str, result=str)` 只声明 1 个参数，双参数槽必须
写 `@Slot(str, str, result=str)`；且 `qrc:///qtwebchannel/qwebchannel.js` 必须在
desktop.js 之前加载（1.2.0 缺失导致 `window.odaDesktop` 永远未初始化）。
