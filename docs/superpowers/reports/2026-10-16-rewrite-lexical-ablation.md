# 改写阶段边界词词汇归一化（normalized_query）消融报告

> 日期：2026-10-16。对应 SDD change `rewrite-lexical-normalization`。
> 数据：`scripts/eval/_scratch/judge_abA_off_keep.json` / `judge_abB_on_keep.json`。

## 一、假设与机制

11c/11d 消融证明「往 SQL system prompt 加结构规则推不动模型先验」。本变更试另一条路：**在改写阶段把边界词（最多/至多/最少/最低/至少）按规则 15 口径改写成显式含界表述**（「最多40」→「不超过40（含40）」、「最少40」→「高于40（不含40）」），SQL 生成消费该归一文——不命令模型改变习惯，而是把输入移进它的舒适区。

实现：skill 侧 `BOUNDARY_NORMALIZE_TABLE` 表驱动 prompt + `artifacts__normalized_query`；backend 侧 `_sql_question_text()` 薄函数消费（开关 `QA_REWRITE_LEXICAL_SQL` + 长度护栏 + 降级回退原文）。

## 二、实验设置

- 范围裁定：DuSQL 五库已清不在 PG，重入库成本高，经用户确认本轮**只跑 BIRD Mini-Dev 30 题双组**（superhero/toxicology/california_schools × 10）。
- A 组：`QA_REWRITE_LEXICAL_SQL=0`（注入关）；B 组：`=1`（开）。
- 生效性前置检查通过：重建容器后运行时探针确认 prompt 含新指令、ask_service 含消费函数、env 正确切换。
- **注意**：A 组实测 40%（12/30），低于历史基线 46.67%（14/30）——同代码同配置的两次独立全量跑差 2 题，说明本评测集的单跑噪声约 ±2 题（±6.7pp），任何小于此幅度的差异都不可作结论依据。

## 三、结果

| 组 | 配置 | 分数 |
|---|---|---|
| A | 注入关 | 40.00% (12/30) |
| B | 注入开 | 43.33% (13/30) |

逐题翻转：+2（superhero 力量英雄数、toxicology 氧原子均值）、−3（toxicology 键元素、california_schools enrollment/free meals 两题）。净 +1 题 = +3.3pp。

**生效性证据**：B 组 SQL 与 A 组不同率 23/30——注入真实改变了输出分布（区别于 11c/11d 假实验的 0/30 相同）。

## 四、机制分析（关键）

对 9 道含边界词的题逐一核对翻转原因：

- 两道翻错的题（enrollment over 500 → GROUP BY/HAVING 重写；free meals more than 10% → `num_ge1500 >= 1` 变 `>= 1500`）**错误都不在边界语义**：「over 500」两组都是 `> 500`，方向从未错。变的是聚合结构、JOIN 选择等与归一无关的部分。
- 翻对的 2 题同样无法归因于边界词处理改善。
- **看不到「词汇归一 → 阈值正确」的因果链。** 看到的仍是：输入文本一改，SQL 大面积重排，翻转近似随机重采样。结合 A 组自身就比历史基线低 2 题，+1 完全落在噪声带内。

## 五、裁定

**关离合入**（默认值 `"0"`，需显式开启）：

1. 无机制性正信号，+1 题 < 单跑噪声 ±2 题，不构成保留依据；
2. 与 11c/11d 教训同构：prompt/输入侧的轻量改动撼动不了这批错题的真实病根（聚合结构、JOIN 选择、列选择）；
3. 代码与测试全部就位（skill 契约 + backend 消费层 + 守护测试），零现网影响，未来若做 DuSQL 主场验证或扩样本想复测，置 `QA_REWRITE_LEXICAL_SQL=1` 即可，无需重新实现。

spec R4 已按裁定改为「默认关闭」（缺省即 original_switch_off，显式 "1" 启用），R5 判据以本报告为交付。

## 六、下一步建议（若要继续攻语义层）

1. **DuSQL 主场复测**（中文边界词才是这套归一的原生场景；但需 ~1.5h 重入库）——若 DuSQL 也无信号，可判死这条线。
2. 错题病根既然在**聚合结构/JOIN 选择**，对症的是 SQL 后置校验器或 few-shot 范例注入（针对结构而非词汇）。
3. 任何后续消融前，先用 A/A' 双跑估当次噪声带，再定最小可检测效应，避免再被 ±2 题抖动误导。
