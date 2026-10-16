---
change: rewrite-lexical-normalization
role: technical-design
canonical_spec: openspec
date: 2026-10-16
status: archived
archived: 2026-10-16
canonical-spec: openspec/specs/rewrite-lexical/spec.md
---

# 改写阶段边界词词汇归一化 深度设计

对应规格：`openspec/changes/rewrite-lexical-normalization/specs/rewrite-lexical/spec.md`（下文以 R1–R5 引用）。

## 实现方案

### 数据流（新增部分加粗）

```
question ──► rewrite_query ──► LLM {query, entities, **normalized_query**}
                                   │
              artifacts__rewritten_query / rewrite_entities / **normalized_query**
                                   │
   检索/闸门/总结：仍用 rewritten（不变）
   SQL 生成：**_sql_question_text(question, task_id)** → normalized | original
```

### 1. 口径常量（单一事实源守护）

`rag_pipeline.py` 新增模块级常量 `BOUNDARY_NORMALIZE_TABLE`：

```python
BOUNDARY_NORMALIZE_TABLE = {
    "最多": ("不超过", "<="),   # (归一措辞前缀, 算子)
    "至多": ("不超过", "<="),
    "最少": ("高于", ">"),      # DuSQL 刻意偏离，非自然 ≥
    "最低": ("高于", ">"),
    "至少": ("不低于", ">="),
}
```

只收录**存在歧义或刻意偏离**的词；其余规则 15 词条（超过/少于…）本身已是无歧义方向词，不改写。守护测试复用既有 `_extract_op_map(SQL_SYSTEM_PROMPT)`：断言本表每个词的算子列与提取结果一致——改规则 15 不同步本表即红（R2）。

### 2. REWRITE_SYSTEM_PROMPT 扩展

输出 JSON 增第三字段，指令要点：

- `normalized_query`：在 query 文本基础上，把紧邻数字的边界词按内嵌映射表替换为显式含界表述：「最多 N」→「不超过 N（含 N）」、「最少 N」→「高于 N（不含 N）」；
- 只做词汇替换，不改变句意、不删条件、不重排结构；
- 问题中无可归一词时，`normalized_query` 原样复制 `query`；
- 现「否定与数值条件必须原样保留」条款继续生效（归一化是其唯一授权的例外，且仅限上表词）。

映射表文本由脚本从 `BOUNDARY_NORMALIZE_TABLE` 拼接生成（prompt 组装期 f-string），杜绝手抄漂移。

### 3. 解析与存储

`_parse_rewrite_json` 返回值扩为 `(query, entities, normalized)`：字段缺失/非字符串/空串 → `normalized = query`（降级语义内建）。`rewrite_query` 写 `artifacts__normalized_query`；降级路径（LLM 失败）写原文，与 rewritten 同值。

### 4. 消费点（ask_service）

```python
def _sql_question_text(question: str, task_id: str) -> tuple[str, str]:
    """返回 (送 SQL 的问题文本, 来源标记)。"""
    if os.environ.get("QA_REWRITE_LEXICAL_SQL", "1") != "1":
        return question, "original_switch_off"
    rec = rag_task_store.get_task(task_id) or {}
    norm = (rec.get("artifacts") or {}).get("normalized_query") or ""
    if not norm.strip() or len(norm) > max(len(question) * 3, 200):
        return question, "original_fallback"
    return norm, "normalized"
```

两处 `generate_candidates(question, ...)`（L233 多数据集 / L338 单数据集）改为先调该函数取文本传入，日志记 `sql_q_source`。**Build 期核实修正**：全仓初次 `generate_candidates` 仅这 2 处——直连路径（dataset 显式）与自动路由共用同一分支入口（跳过检索但复用同一条生成调用），不存在独立第三处；两接入点已覆盖全部初次生成入口。重试链（regenerate_*）沿用各自现有入参，不在本次改动面（它们已用 rewritten，属既有行为）。

### 5. 开关

`QA_REWRITE_LEXICAL_SQL`：**默认 `"0"`（Build 期消融裁定后由 "1" 改关，见 R5 与 `reports/2026-10-16-rewrite-lexical-ablation.md`）**；显式置 `"1"` 时启用注入。backend env 文件可控，消融即用此开关切组，无需改码。

## 技术风险矩阵

| 风险 | 触发条件 | 影响 | 缓解措施 | 验证方式 |
|---|---|---|---|---|
| 归一错误传导 SQL 变错 | LLM 把不该改的词改了/方向改反 | 单题答错 | 仅授权表内词汇替换；长度护栏；DuSQL ±1 题护栏 | 双基准消融逐题 diff |
| normalized 与 query 大段偏离（模型跑飞） | LLM 无视"只换词"约束 | SQL 焦点漂移 | `len ≤ max(3×原长, 200)` 护栏回退 original | 单测超长分支 |
| 口径二次漂移 | 改规则 15 忘同步 BOUNDARY_NORMALIZE_TABLE | 系统性方向错 | 表→prompt 单向生成 + 守护测试 | TestBoundarySync 常红即拦 |
| temp=0.1 下归一不稳定 | 同题两跑措辞略异 | 轻微噪声 | 词汇级转换确定性高；消融对比看整体分不看单跑 | A 组重复一致性抽查 |
| backend 缓存旧代码 | 改码未重启容器 | 消融全无效（已发生事故） | 探针脚本硬检 prompt 含新指令 + ask_service 函数存在 | R5 生效性前置检查 |
| 注入文本使检索/总结不一致 | — | 无 | 本方案不动检索/总结输入 | 代码审查 + 现有测试 |

## 测试策略

- **单元（skill pytest）**：
  - `_parse_rewrite_json` 三态：有字段/缺字段回退/非字符串回退（R1/R3）
  - `BOUNDARY_NORMALIZE_TABLE` vs `_extract_op_map(SQL_SYSTEM_PROMPT)` 逐词一致（R2）
  - prompt 组装：REWRITE_SYSTEM_PROMPT 含映射表文本与 normalized_query 字段说明（R1）
- **单元（backend pytest）**：`_sql_question_text` 四分支——开+有效 / 开关关 / 缺失 / 超长（R3/R4）
- **端到端消融（人工编排，判据见 R5）**：
  - DuSQL 全量（run_eval.py 5 库 × 10 题，locked 路由）A/B
  - BIRD Mini-Dev 30 题（run_eval_bird --per 10）A/B
  - judge 后逐题错题集 diff，报告落 `docs/superpowers/reports/`
- 难自动化项：归一措辞的自然度靠消融分数兜底，不做主观评审。

## 边界条件

| 输入/场景 | 期望行为 | 对应 spec 场景 |
|---|---|---|
| 问题无边界词 | normalized == query，注入无害 | R1-S3 |
| 「最少 40」「最低 40」 | 「高于 40（不含 40）」严格表述 | R1-S2 |
| 「最多 5 个」 | 「不超过 5 个（含 5）」 | R1-S1 |
| LLM 未输出 normalized_query | 回退 query 值，再经消费侧等价 original 处理 | R3-S2 |
| LLM 调用失败 | artifacts 全降级原文，链路等价变更前 | R3-S2 |
| normalized 超长（>max(3×原长,200)） | 消费侧回退 original | R3-S1 护栏 |
| 开关=0 | 恒 original，即使 artifacts 有值 | R4-S1 |
| 多比较词句（「不少于10且不超过50」） | 各词各按其表归一，不互换 | R2（表驱动） |
| 表外词（「大约」「接近」） | 不归一，原样通过 | R1-S3 |
| 任务记录丢失（task 过期） | get_task None → 回退 original | R3-S2 |

## 扩展性分析

- 未来加新边界词/新口径：只改 `BOUNDARY_NORMALIZE_TABLE` 一处，prompt 与守护测试自动跟随。
- 与 few-shot 注入（下一候选）正交：few-shot 挂 SQL prompt，本层挂问题文本，可叠加消融。
- 若真实用户场景要「最少→≥」：改表一处 + qa-pipeline.md §7.4b 决策记录同步，与规则 15 联动机制已具备。

## 关键技术决策记录

1. **新字段 normalized_query 而非直接喂 rewritten**：rewritten 是检索导向扩写（塞同义词、40–120 字），直接进 SQL 会稀释焦点；独立字段让 SQL 侧拿到"最小差异归一文"。放弃：复用 query（污染面大）。
2. **表驱动 prompt 生成而非手写映射**：v21 双份映射矛盾的教训（§7.4b），单向从常量生成消灭手抄漂移。代价：prompt 可读性略降，可接受。
3. **消费点在 ask_service 薄函数而非 rag_pipeline 内部**：SQL 生成函数签名不变、职责不膨胀；开关逻辑集中一处便于消融。放弃：generate_* 内部读 task（隐式依赖加深，测试面变大）。
4. **只归一 5 个歧义/偏离词，不做全词表**：规则 15 多数词（超过/少于）本身无歧义，重写它们只增加扰动风险无收益——11c/11d 的教训正是"多做多错"。
5. **重试链不动**：regenerate_* 已用 rewritten 是既有行为，动它会混淆消融信号；本次变更面严格限定初次生成。
