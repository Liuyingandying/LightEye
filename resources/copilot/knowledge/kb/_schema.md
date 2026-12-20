# KB 文件 schema（机器可读契约）

本目录下所有 YAML 文件共用同一套顶层结构，`knowledge/kb/__init__.py` 负责加载与校验。
任何一条规则/条目缺字段都会被加载器拒绝（fail fast），避免"看起来加载了其实字段是空的"。

## 1. `design_rules.yaml`

```yaml
schema_version: "1.0"
kind: design_rules
rules:
  - id: MAN-CT-001                 # 全局唯一，前缀 = 类别
    title: "最小中心厚度（按元件直径分档）"
    category: manufacturability     # geometric | chromatic | manufacturability | spec | convention | performance
    applies_to: [any]               # any | microscope_objective | telescope | photographic | cooke_triplet | ...
    predicate: "CT >= min_center_thickness(D)"   # 机器可读描述（见 §1.1）
    check: ct_vs_diameter           # 实现函数名，见 knowledge/checks.py 的 CHECKS 注册表
    params: {...}                   # 该 check 的静态参数（阈值表等）
    threshold:
      value: 0.50                   # 数值阈值（标量；分档阈值写在 params 里）
      unit: mm
      comparator: ">="
    severity: major                 # critical | major | minor | info
    rationale: "中文：为什么这条规则存在"
    source:
      kind: standard                # standard | textbook | handbook | paper | practice | inference
      ref: "光学设计手册 第二章 第三节 4（表 2—22）"
      detail: "正透镜边缘最小厚度 / 负透镜中心最小厚度"
      confidence: high              # high | medium | low
```

### 1.1 `predicate` 与 `check` 的分工

- `predicate` 是**给人看、给 LLM 看**的数学描述，不执行。
- `check` 是**给代码执行**的键，必须在 `knowledge/checks.py` 的 `CHECKS` 字典里注册。
  未注册的 `check` 会被加载器标记为 `unimplemented`，审查时计入 `skipped_rules`
  并在 `checked_rules` 之外单独报告——**绝不假装检查过**。

### 1.2 `source.kind` 的语义（项目硬要求）

| kind | 含义 | 允许的 `confidence` |
|---|---|---|
| `standard` | 国标/部标条文，可指到具体表号 | high |
| `handbook` | 手册/教材的具体章节或表号 | high |
| `textbook` | 经典教材的定性结论（无页码） | medium |
| `paper` | 专利/论文中的具体条件式 | medium |
| `practice` | 车间/工艺经验值，非标准 | medium |
| `inference` | 本项目的工程推断，**无外部出处** | low |

`kind: inference` 的条目在审查输出里 `source.kind` 一律写成 `inference`，
UI 上必须与有出处的结论区分显示。**不得**把 `inference` 写成 `textbook`。

## 2. `aberrations.yaml`

```yaml
schema_version: "1.0"
kind: aberrations
aberrations:
  - id: astigmatism
    name_cn: "像散"
    name_en: "Astigmatism"
    order: 3                       # 初级像差阶次（3 = 三级像差）
    field_dependence: "h^2"        # 随视场的幂次
    aperture_dependence: "rho^2"
    signatures:                    # 数据里能直接看到的指纹
      - observable: mtf_ts_separation
        description: "同一频率下 |MTF_T - MTF_S| 随视场增大"
        strength: strong           # strong | medium | weak
      - observable: fcd_t_minus_s
        description: "场曲图中 T 焦移与 S 焦移分离，差值随 h^2 增长"
        strength: strong
    causes: [...]                  # 可能成因（中文）
    remedies: [...]                # 候选对策（中文，可执行）
    related_rules: [GEO-AST-001]
    source: {kind: textbook, ref: "...", confidence: high}
```

## 3. `sources.md`

纯 Markdown 书目，每条给出：文献标识、版本/年份、本项目用它做什么、可信度备注。
`design_rules.yaml` / `aberrations.yaml` 里的 `source.ref` 必须能在这里找到对应条目
（`knowledge/checks.py --verify-sources` 会做这个交叉检查）。
