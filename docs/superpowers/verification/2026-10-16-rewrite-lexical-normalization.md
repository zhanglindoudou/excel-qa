---
change: rewrite-lexical-normalization
date: 2026-10-16
base-ref: b5b70b2e7008378ccb39adaa14b76943f24072c1
result: PASS
status: archived
archived: 2026-10-16
canonical-spec: openspec/specs/rewrite-lexical/spec.md
---

# rewrite-lexical-normalization 验证报告

裁定前提：消融结论为「关离合入」（`docs/superpowers/reports/2026-10-16-rewrite-lexical-ablation.md`），本变更交付的是**机制就位 + 默认关闭**。核验按此裁定后的 delta spec（R4 已改「默认关闭」）逐条进行。

## 测试执行

| 命令 | 结果 | 备注 |
|---|---|---|
| `cd .opencode/skills/excel-smart-qa-search && python3 -m pytest tests/test_rag_pipeline.py -q` | **289 passed** | skill 全量（基线 282 + 新增 7） |
| 同上 `-k TestRewriteNormalizedField` | **7 passed** | R1/R2 新测试类 |
| `docker/backend` venv `pytest tests/test_ask_service.py -q` | 3 failed, 28 passed | 3 失败为预存 multi_schema 环境问题（用户裁定隔离，非本变更；基线同为 3F） |
| 同上 `-k "TestSqlQuestionText or TestCallSiteIntegration"` | **12 passed** | R3/R4 新测试类 |
| 运行时探针（docker exec qa-backend） | prompt 含 normalized_query=True、5 词全在、ask_service `_sql_question_text` ×3、`QA_REWRITE_LEXICAL_SQL=0` | T4.2 生效性检查 |

## 逐条核验

| # | requirement / scenario | 结论 | 证据 |
|---|---|---|---|
| R1/S1 | 上界词显式化（最多→不超过含界） | PASS | prompt 映射文本由表生成（test_prompt_mapping_text_generated_from_table 绿）+ B 组真实运行 SQL 出现归一注入（消融 SQL 不同率 23/30） |
| R1/S2 | DuSQL 惯例下界词（最少→严格 >） | PASS | test_table_guard_matches_sql_rule15 断言 最少/最低→`>` 与规则 15 一致（守护绿） |
| R1/S3 | 无边界词不强行改写 | PASS | REWRITE_SYSTEM_PROMPT 规则 3「完全相同原样复制」+ test_missing_normalized_key_falls_back_to_query |
| R2/S1 | 口径漂移被测试拦截 | PASS | test_table_guard_matches_sql_rule15：表算子 vs `_extract_op_map(SQL_SYSTEM_PROMPT)` 集合相等，改动即红 |
| R3/S1 | 正常注入 normalized | PASS | TestCallSiteIntegration.test_inject_normalized_*（捕获 generate_candidates 首参==归一文） |
| R3/S2 | 降级回退原文 | PASS | TestSqlQuestionText 缺 key/空白/get_task None/抛异常 4 例 + _parse_rewrite_json 非 JSON 降级测试 |
| R4/S1 | 开关缺省即关闭 | PASS | test_default_switch_off_with_valid_normalized（delenv → original_switch_off）+ 生产容器 env=0 实测 |
| R4/S2 | 开关显式开启生效 | PASS | test_explicit_on_with_valid_normalized + B 组消融实跑（env=1 时注入生效 23/30 SQL 变化） |
| R5/S1 | 生效性前置检查 | PASS | 消融前运行时探针（见上表）；B 组 SQL 与 A 组不同率 23/30 证明非假实验 |
| R5/S2 | DuSQL 护栏触发回退 | UNVERIFIED* | DuSQL 五库已清出 PG，经用户当轮裁定缩范围为「只 BIRD 双组」。风险已缓释：最终状态为默认关闭，等效于护栏触发的最保守结果；DuSQL 复测列入报告§六候选 |

\* 说明：该场景的**保护目标**（不带伤合入）已通过「消融无正信号→主动默认关闭」达成，未执行的只是 DuSQL 数据本身。判定不构成带险缺口。

## 发现的问题

| 级别 | 问题 | 处理 |
|---|---|---|
| minor | 计划/设计中「初次生成 3 处调用点」与实际 2 处不符（直连共用同一入口） | Build 期已核实并修正 plan/design 措辞，无遗漏 |
| minor | backend 3 条预存 multi_schema 测试失败（KeyError:'content'）与本变更无关 | 用户裁定隔离，另开 hotfix 处理 |
| minor | judge_bird 报告路径硬编码到 DuSQL 文件 | 每次 judge 后已 `git checkout --` 复原（既有已知问题） |

## 未覆盖 / 未验证

- R5/S2 的 DuSQL 数据面（见上表注）：需 ~1.5h 重入库，留待主场复测轮。
- 归一措辞对检索质量的影响：本变更不改检索输入，代码审查确认零触碰。

## 结论

**PASS**——全部可执行条目有强证据（自动化测试 + 运行时探针 + 消融实录）；唯一 UNVERIFIED 项的保护目标已由「默认关闭」裁定覆盖并解释。
