# ODA 引用台账 · SOURCE_REGISTRY

> 建立日期：2026-11-07（HappyLens H0 启动时登记）。登记 ≠ 已复用；"使用状态"区分
> `已实际复用（本机验证）` / `部分复用` / `调研参考（未验证）`。每项按
> 标题/作者/URL/日期/版本/License/借鉴模块/修改/是否本机验证/输出 组织。

## A. 项目源码

| 来源 | 版本/commit | License | 借鉴模块 | 使用状态（2026-11-07 H0） |
|---|---|---|---|---|
| **HappyLens 1.0** — Wenguan Zhang 等，https://github.com/WenguanZhang/HappyLens | clone HEAD `8456f7d9e1fb3264f86b05a4ca43c29173e059ea`（2026-10-21），未修改上游，本地 `third_party/HappyLens` | Apache-2.0（含 NOTICE / THIRD_PARTY_NOTICES / third_party_licenses/） | `lens.read_prime_json_to_zmx`（JSON→ZMX 导出）、`lens.Delano`（一阶结构搜索）、`test_gen_prime` 官方示例、`lens_json/` 官方处方 | **部分复用（本机验证）**：① 官方处方 `g_014.json` → 校验 → ZMX 导出 → Zemax 2024 R1 独立复测，EFL 一致至机器精度（SHA256 `877c03e4…`）；② 官方 `gen_efl36_f3.5` 生成流程可运行（SA 16 min 等），但完整生成被本机 torch 间歇性 0xC0000005 阻断（见 `experiments/initial_design/happylens_H0/DIAGNOSIS.md`） |
| Z Code CLI — https://github.com/zai-org/ZCode | 本机 0.17.1（`zcode.cjs` SHA256 `d9afd58d…`） | 依仓库 | Agent CLI 执行器候选 | **已实际复用（Phase 0 PoC）**：非交互 `--prompt/--json/--cwd/--mode`、Skill 隔离三态实测，证据 `desktop_app/docs/evidence/PHASE_0_EVIDENCE.md` |
| Optiland — https://github.com/optiland/optiland | 未获取 | MIT（待核） | 分析/互操作参考 | 调研参考（未验证） |
| Anthropic 风格社区 Skill — https://github.com/ihlamury/design-skills（非 Anthropic 官方） | 本机项目 `.agents/skills/anthropic` | 仓库许可（待补 commit） | 桌面 UI 设计语言参考 | 已复用于 1.1/1.2 桌面 UI |

## B. 学术论文（归属参考；除非有实验记录，不声称复现算法）

1. Wenguan Zhang et al. (2024). *End-to-end automatic lens design with a differentiable diffraction model*. Optics Express 32(25):44328. https://doi.org/10.1364/OE.540590 —— HappyLens 方法论文；H0 运行的是其官方代码，**未独立复现论文实验**。
2. Wenguan Zhang et al. (2026). *Lens Component Deletion based on Differentiable Ray Tracing*. CVPR 2026. —— 参考（未使用）。
3. Wenguan Zhang et al. (2026). *Zoom lens structure search with differentiable ray tracing*. Results in Engineering. doi:10.1016/j.rineng.2026.112408 —— 参考（未使用）。
4. Lei Sun et al. (2026). *LensDesigner: A Self-Improving Agent for Optical Lens Design*. arXiv:2609.30450 —— 调研参考（无可用源码）。

## C. 商业参考（不声明代码复用）

- Keysight CODE V 2026 AI Start Expert（资料页）：初始结构生成思路参考。

## D. H0 证据文件索引

- 运行/崩溃日志与诊断：`experiments/initial_design/happylens_H0/DIAGNOSIS.md`、`H0_PROGRESS.md`
- 互操作产物：`experiments/initial_design/happylens_H0/interop_g014/`（ZMX SHA256 `877c03e40b072bae…`）
- Zemax 独立复测：`_work/happylens_h0/ingest/happylens_g014/versions/20261107_185340_zemax_verify/`（metrics.json / analyses.json）
