## ADDED Requirements

### Requirement: 知识资产输出目录
系统 SHALL 将知识资产输出至项目级独立目录 `data/knowledge-assets/<数据集名>/`，而非 skill 代码目录内部；中间产物（结构描述、分析结果）保留在 skill 的 `work/` 目录。输出路径变化对依赖旧路径 `output/<数据集名>/` 的消费方为破坏性变更。

#### Scenario: 资产输出至独立目录
- **WHEN** 知识资产生成完成
- **THEN** 资产写入 `data/knowledge-assets/<数据集名>/`，skill 目录内不再出现 `output/` 资产目录

#### Scenario: 中间产物仍在 skill 内
- **WHEN** 流水线运行
- **THEN** 结构描述与分析结果等中间产物保留在 skill 的 `work/<数据集名>/` 下

### Requirement: 处理报告行数准确
系统 SHALL 在 `处理报告.md` 中记录表头修正后的有效数据行数，与应用表头修正后的实际数据一致，而非结构描述基于误判表头的原始统计。

#### Scenario: 处理报告反映修正后行数
- **WHEN** 表头行号经分析1 修正
- **THEN** 处理报告的总行数等于修正后的有效数据行数（如 49 而非含残留行的 51）

## MODIFIED Requirements

### Requirement: 数据库 schema 与入库材料输出
系统 SHALL 基于程序确认后的最终逻辑模型输出数据库 schema 与入库材料：表名、字段、类型、主键、外键、建表定义，以及源 Excel 列 ↔ 库字段 ↔ 类型/单位/清洗的入库映射，供后续建表与数据入库使用。schema 材料 SHALL 使后续入库程序能够按「表不存在则创建」的逻辑执行建表与数据入库。建表定义 SHALL 包含字段长度（VARCHAR）、数值精度与标度（DECIMAL）、索引标记，使 `create_sql` 为可直接执行的生产级建表语句。

#### Scenario: schema 与入库材料完整性
- **WHEN** 知识资产生成完成
- **THEN** 输出 `database_schema.json`，含每张表的建表定义与源列↔库字段映射，与最终逻辑模型一致

#### Scenario: 导入时表不存在则创建
- **WHEN** 后续入库程序依据 `database_schema.json` 向数据库导入数据
- **THEN** 对目标数据库中不存在的表，程序可按该 schema 的建表定义先创建表再导入数据

#### Scenario: 建表定义含字段约束
- **WHEN** 生成 `database_schema.json` 的建表定义
- **THEN** VARCHAR 字段包含长度、DECIMAL 字段包含精度与标度、主键与索引字段有明确标记
