# 消融结论存档：11c/11d SQL 结构规则（净负收益，已回退）

> 日期：2026-10-16。对应 SDD change `rank-and-distinct-sql-guidance`（未 verify，按消融结论关闭）。
> 基线数据：`scripts/eval/data/judge_bird_final.json`（A 组，勿删）。

## 一、背景

BIRD Mini-Dev 可信基线 **46.67%（30 题 14 对）**：superhero 8/10、toxicology 6对+1partial/10、california_schools 0/10。失败分布中入库/检索/空结果闸门全部清零，剩余全是语义层"结果错误"。

16 道错题先剔除 4 道"假错题"（金标行数超系统 `max_query_rows=500` 被截断误判；已在 `scripts/eval/_scratch/backend.env` 改 `MAX_QUERY_ROWS=20000`）。真语义问题 12 道，选定两类做修复：

- **A 类（3 题）缺 RANK() 窗口函数**：排名题只 ORDER BY，不产出名次列
- **B 类（3 题）聚合去重缺失 COUNT(DISTINCT)**：JOIN 放大后裸 COUNT(*) 虚高（碳占比 81.36% vs 金标 38.81%）

## 二、实验设计

在 `SQL_SYSTEM_PROMPT` 插入两条规则（备份于 `scripts/eval/_scratch/rag_pipeline.ablation_base.py`）：

- **11c** 展示型排名要给名次列（`RANK() OVER`，全量返回，不套用规则 9 的 LIMIT 1）
- **11d** JOIN 放大下的去重计数（`COUNT(DISTINCT 主键)`，比例分子分母各自 DISTINCT）

四组消融（A=无新规则 / B=只 11c / C=只 11d / D=两者），切换脚本 `scripts/eval/_scratch/ablate_rules.py <both|only_c|only_d|none>`，每组跑同 30 题 + judge。

## 三、结果

| 组 | 配置 | 分数 | SQL 与 A 相同率 |
|---|---|---|---|
| A | 无新规则 | **46.67%** (14/30) | — |
| B | 只 11c | 40.00% (12/30) | 0/30 全变 |
| C | 只 11d | 40.00% (12/30) | 0/30 全变 |
| D | 11c+11d | 40.00% (12/30) | 0/30 全变 |

决定性证据：

1. **B 组与 C 组的 SQL 逐字节完全相同（30/30）**——两个互不相干的规则各自把整个输出分布推到了同一处，说明看到的不是"规则生效"而是噪声主导 + 注意力扰动。
2. 三道 Rank 题在 B 组里**依然没用 RANK()**——规则进了 prompt，模型不遵守。
3. B 组（不含 11d）也出现了 `COUNT(DISTINCT`——那不是规则的功劳，模型本来就会。

## 四、结论

**往 system prompt 加这类结构性规则推不动模型的既有先验，且扰动注意力致整体退步（-6.67pp）。此路不通。**

已执行回退（2026-10-16）：

- `rag_pipeline.py` 撤掉 11c/11d，恢复基线 prompt
- 测试文件撤掉 TestDisplayRankRule（6 例）/ TestCountDistinctRule（8 例），回退后 skill 测试 282 passed
- `docker restart qa-backend` 后运行时验证：`has 11c: False | has 11d: False`
- 固化基线仍为 **46.67%**

change 产物（`openspec/changes/rank-and-distinct-sql-guidance/`、`docs/superpowers/plans/2026-10-15-...md`）保留作为"曾尝试且无效"的记录，本文件是其最终裁定；该 change 不走 verify/archive，直接视为关闭。

## 五、过程教训（已同步进交接文档第五节）

1. **uvicorn 长驻进程缓存 Python 模块**：前三轮消融全部无效（B/C/D SQL 逐字节相同），根因是改了 `rag_pipeline.py` 没重启容器。改代码后必做 `docker restart qa-backend` 并用 `docker exec ... python3 -c "import rag_pipeline; print(...)"` 验证真的加载了新内容。
2. **报基线数字前要确认测评口径与系统护栏一致**（500 行截断造成的 4 道假错题）。
3. **消融实验必须先证明"改动确实生效"再看效果**，否则得出的是噪声。

## 六、后续候选（语义层）

Prompt 抽象规则推不动，备选思路：

1. **few-shot 示例注入**——给具体 Q→SQL 范例而非抽象规则
2. **SQL 后置校验器**——确定性检测"排名题缺名次列"并触发重生成
3. **历史参考 SQL 闭环强化**（qa-pipeline.md §12 已有机制）
4. **扩样本**（当前 30 题每题 3.3pp）或**回中文主场 DuSQL**（原基线 80%）验证优化真实收益
