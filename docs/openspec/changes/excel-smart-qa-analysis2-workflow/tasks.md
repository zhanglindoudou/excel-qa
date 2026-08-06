## 1. 子 prompt 拆分

- [ ] 1.1 新增 `prompts/分析2.结构骨架.prompt.md`：输出说明书表级章节（整体说明/表清单与粒度/表关系/字段分类/统计口径/特殊数据处理），小输出
- [ ] 1.2 新增 `prompts/分析2.字段细节.prompt.md`：输出说明书字段级章节（字段说明与用户说法映射/指标计算规则/时间字段/业务词映射/SQL生成规则），依赖结构骨架，小输出
- [ ] 1.3 新增 `prompts/分析2.schema.prompt.md`：输出 tables（含约束）+ 清洗规则，小输出
- [ ] 1.4 新增 `prompts/分析2.chunk.prompt.md`：输出检索 Chunk[]（含实体/同义词），小输出

## 2. 合并脚本与校验复用

- [ ] 2.1 新增 `scripts/merge_analysis2.py`：将 4 个子步骤产物拼装为 analysis2.json（结构一致，含 jsonschema 自检；处理说明自动生成）
- [ ] 2.2 从 `validate_assets.py` 拆出校验复用函数（表级章节/字段级章节/schema 约束/Chunk 纯净性），供子步骤门禁
- [ ] 2.3 新增测试：合并结构正确（说明书 11 章节完整）、子步骤校验门禁、缺依赖顺序拦截、处理说明自动生成

## 3. SKILL 编排与端到端

- [ ] 3.1 更新 `SKILL.md` 阶段四：多步推进（结构骨架→字段细节→schema→Chunk，每步校验+修正循环）
- [ ] 3.2 LNG 样例分步跑通（4 子步骤生成→合并→渲染→一致性），说明书 11 章节完整无遗漏，下游无回归
- [ ] 3.3 全量测试 `python -m pytest tests/ -q` 全绿
- [ ] 3.4 代码审查（review_mode standard 最终轻量审查）
