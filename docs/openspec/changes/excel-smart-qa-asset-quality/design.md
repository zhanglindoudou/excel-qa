## Context

现有 `excel-smart-qa` Skill 已能产出完整知识资产（见 proposal.md Why）。本次优化针对实际使用（LNG 数据解析）暴露的资产质量与交付路径问题。设计约束沿用既有架构：opencode + skill 编排、Python 确定性程序、LLM 两次分析由会话模型承担、JSON 中间产物交互。

## Goals / Non-Goals

**Goals:**
- 资产输出移出 skill 代码目录，交付路径清晰
- 建表 schema 达生产级（长度/精度/索引）
- 处理报告行数反映表头修正后的真实数据
- 表头误判由程序兜底，降低 LLM 依赖
- 质量回归测试可复用、防退化
- 纳入两笔未归档修改（d8a824a、017b5f5）为实施基线

**Non-Goals:**
- 不做数据库建库、数据入库、向量化、检索服务本体
- 不重写既有五阶段流水线架构
- 不引入新的第三方依赖

## Decisions

### D1: 资产输出目录定为 `data/knowledge-assets/<数据集名>/`
- **决策**：`render_assets.py` 的 `--output` 默认值改为 `data/knowledge-assets`；SKILL.md 路径约定同步更新；`.gitignore` 增加 `data/knowledge-assets/`
- **备选**：项目根 `output/`——与 skill 内部 `work/` 命名易混淆；`data/` 更贴合资产数据语义
- **备选**：保持 skill 内 `output/`——不满足用户"资产与代码分离"诉求，否决
- **影响**：BREAKING（旧路径 `output/<数据集名>/` 消费方需迁移）

### D2: schema 建表定义结构化增强
- **决策**：列定义新增 `长度`（VARCHAR）、`精度`/`标度`（DECIMAL）、`索引` 字段；`create_sql` 由 LLM 给出字段级约束（VARCHAR(n)、DECIMAL(p,s)），程序渲染为规范建表语句
- **备选**：程序按字段类型自动推断长度——类型↔长度映射易错，且丢失 LLM 的业务判断，否决
- **来源**：schema_analysis2.json 的 columns 增加可选约束字段（长度/精度/标度/索引），兼容旧输出

### D3: 处理报告行数应用表头修正
- **决策**：`render_assets.py` 渲染处理报告时调用 `corrected_total_rows(structure, analysis1)`（已实现于 validate_logical），而非直接读 structure.total_rows
- **备选**：单独重算——复用既有函数，避免逻辑重复

### D4: 表头启发式程序化兜底
- **决策**：`parse_excel.py` 的 `_header_heuristic` 增强：当存在多个疑似表头候选行时，优先选择「其后连续数据行完整（非空率高）」的行；结构描述新增 `header_candidates` 字段记录候选表头行（1-based），供分析1 确认
- **备选**：完全交给 LLM 修正——本次已证明可行但依赖人工判断，程序先兜底再 LLM 确认，双重保障
- **兼容**：`header_candidates` 为可选字段，既有结构描述无此字段时校验不报错

### D5: 质量回归测试（Chunk 命中率 + SQL 可达性）
- **决策**：新增 `tests/test_quality_regression.py`：内置典型 query 集合与业务问题集合，对已生成的资产（v2 样例）做命中率与 SQL 可达性断言（命中率 ≥ 既定阈值、缺字段 = 0）
- **备选**：独立脚本不入测试——无法进 pytest 回归，否决
- **来源**：knowledge-asset-validation delta spec 的 ADDED requirements

### D6: 纳入未归档修改为基线
- **决策**：`d8a824a`（表头修正修复）与 `017b5f5`（分析2 prompt 增强）已提交在分支，本 change 的任务从验证其正确性 + 补齐配套测试开始，不重复实现
- **注意**：两笔提交在本 change 分支基线（b7c0ba7）之后、本 change 之前，git 历史已含其内容；本 change 的 build 阶段任务聚焦增量（目录/ schema/报告/表头兜底/回归测试）

## Risks / Trade-offs

- [输出路径 BREAKING 影响旧消费方] → proposal 已标注，SKILL.md 更新使用说明
- [schema 字段约束依赖 LLM 正确给出长度/精度] → 程序校验兜底（缺失约束时回退默认长度/精度并记警告）
- [表头兜底误判（真实表头仍错）] → header_candidates 供分析1 确认，修正循环兜底
- [回归测试阈值主观] → 阈值设为保守值（命中率 ≥ 80%、缺字段 = 0），可后续调参

## Migration Plan

1. 先合并未归档修改（已提交，无需额外操作）
2. 改 `render_assets.py`（输出路径 + schema 约束渲染 + 处理报告行数）
3. 改 `parse_excel.py`（表头候选）
4. 改 SKILL.md 路径说明 + .gitignore
5. 新增质量回归测试
6. 重新生成 v2 样例资产验证

## Open Questions

- 输出路径是否需要在 SKILL.md 中提供用户可配置项（如环境变量/参数覆盖）——可在 build 阶段结合使用反馈确定，不影响本 change 架构
