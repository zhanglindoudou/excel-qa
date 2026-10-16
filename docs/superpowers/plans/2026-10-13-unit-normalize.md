---
change: unit-normalize-consistency
design-doc: docs/superpowers/specs/2026-10-13-unit-normalize-design.md
base-ref: feb943139a00c2a0b52d1ab04151919f1f288694
status: archived
archived: 2026-10-16
canonical-spec: openspec/specs/unit-normalize/spec.md
---

# 带单位数值列入库标准化 实现计划

## 任务总览
| # | 任务 | 依赖 | 验收依据 |
|---|---|---|---|
| T1 | load_to_db._adapt_value 按值内单位(%/万/亿)折算标准数值 | - | spec R1-S1/S2/S3/S4 |
| T2 | 回滚开关 QA_UNIT_NORMALIZE_ON_LOAD | T1 | spec 全局回滚 |
| T3 | AI 分析 prompt：带单位列判 NUMERIC + 说明"已折算禁CAST" | T1 | spec R3-S1 |
| T4 | rag_pipeline：已标准化(numeric)列跳过 P3/P7 与剥皮 | T1 | spec R4-S1 |
| T5 | 重建受影响集入库+问答+judge，新旧两集消融验证 | T1..T4 | proposal 影响面 |

## T1: _adapt_value 单位折算
**目标**：写库前把 `'10%'`→0.1、`'5000万'`→50000000、`'288亿'`→28800000000。
**文件**：`.opencode/skills/excel-smart-qa/scripts/load_to_db.py`；测试 `tests/test_load_to_db_postgres.py`。
**接口**：`_adapt_value(v, field_name, field_type)` 不变签名；新增模块常量 `_UNIT_SCALE_ON_LOAD={'%':0.01,'万':1e4,'亿':1e8}` 与 `_TRAILING_UNIT=re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(%|万|亿)\s*$")`。仅当 field_type 为 DECIMAL/NUMERIC(非INT) 且值匹配 trailing unit 时乘 scale；INT+% 特例走 float 保留小数（避免截断）。无法解析数字沿用现有 None。天/米/度不缩放。
**测试**：先写失败断言 `_adapt_value('10%','x','NUMERIC')==0.1` 等，运行确认因未实现而 fail。
**验收**：pytest 绿；现有 15 测不回归。

## T2: 回滚开关
**目标**：`QA_UNIT_NORMALIZE_ON_LOAD=0` 时不折算，恢复旧"提前导数字"行为。
**文件**：load_to_db.py + 测试。
**测试**：env=0 时 `_adapt_value('10%','x','NUMERIC')==10.0`（旧行为）；默认=1 时 ==0.1。

## T3: AI 分析 prompt 类型判定
**目标**：分析阶段对 %/万/亿 带单位列输出字段类型 NUMERIC，说明改为"已折算标准数值，直接比较，禁 CAST/REGEXP_REPLACE"。
**文件**：定位 ingest 分析 prompt（backend/ingest_service.py 或 skill 内 prompt 模板）。
**验收**：prompt 文本含新指导；重跑分析产物该列为 NUMERIC。

## T4: rag_pipeline 标准化列跳过二次换算
**目标**：numeric 裸列不再被 P3/P7 命中；P3/P7 仅未标准化文本兜底。
**文件**：rag_pipeline.py + tests/test_rag_pipeline.py。
**测试**：构造 numeric 列场景，断言 `_p3/_p7` 返回 None 或 winner SQL 不含 REGEXP_REPLACE 且阈值用标准口径。

## T5: 端到端消融验证
**目标**：重建互联网企业+医院入库→问答→judge；对比 normalize on/off 净正收益零误伤。
**验收**：新集百分比/金额题转 correct；旧集不掉分。
