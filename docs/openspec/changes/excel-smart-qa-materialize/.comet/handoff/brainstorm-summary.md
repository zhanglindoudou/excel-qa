# Brainstorm Summary

- Change: excel-smart-qa-materialize
- Date: 2026-08-06

## 已确认事实（来自 OpenSpec 交接包 + 用户澄清）

- 目标：database_schema.json 结构化数据 → PostgreSQL；资产文件 → MinIO；关联关系落库；全流程幂等
- 用户已确认：新建独立库（excel_qa），不写入 wenshu 业务库
- 用户已确认：支持多表入库（tables 数组全表）
- 用户已确认：每数据集一个 schema（抽屉式）——CREATE SCHEMA <dataset_id>，表在各 schema 下；元数据表 asset_* 放公共 schema；DROP SCHEMA CASCADE 一键清理
- **资产标注决策（用户授权专业判断）**：不加——落地信息（目标库/schema 名）由 materialize.py CLI 参数传入，渲染层不绑定部署环境；schema 名校验在落地时做；组织方式归 setup-guide.md 文档说明
- 规模预期：上千~上万个 Excel（每 Excel 2-3 表 = 2-3 万表），PostgreSQL 可支撑；抽屉式缓解备份/管理/撞名问题
- 高层决策（open design.md）：D1 `--engine sqlite|postgres`；D2 upload_assets.py；D3 asset_ 元数据表先删后插；D4 materialize.py
- 环境：wenshu-postgres pg17/pgvector :5432；wenshu-minio :9000
- 约束：SQLite 路径兼容；不动五阶段流水线解析逻辑；CLI 参数 + 环境变量

## 确认的技术方案

1. **独立库自动创建**：脚本连 postgres 维护库，pg_database 检查后 CREATE DATABASE excel_qa（幂等）
2. **多表入库**：重构 load() 循环 tables 数组，每表独立 建表→插入→回读统计
3. **幂等策略**：DROP TABLE IF EXISTS → CREATE → 重新插入（资产为准全量重建）
4. **MinIO bucket**：bucket_exists + make_bucket 自动创建（默认 excel-assets，可配）
5. **元数据表**（公共 schema）：asset_datasets/asset_tables/asset_files/asset_chunks，先删后插事务化
6. **抽屉式组织**：CREATE SCHEMA <dataset_id>（IF NOT EXISTS 幂等），表名不加前缀；schema 名合法性校验在落地时执行
7. **资产标注**：不加（见上）；渲染输出保持不变

## 取舍/风险

- 上万表备份变慢 → 抽屉式组织缓解；远期可归档老 schema
- schema 名与数据集名冲突/非法字符 → dataset_id 校验与规范化（落地时）
- DROP SCHEMA 级联风险 → 仅在明确数据集清理时使用，文档注明
- MinIO 对象覆盖 → 幂等语义下正确，minio-objects.json 记录结果

## 测试策略

- 单元测试：SQL 生成/参数解析/错误路径（mock 连接）
- 本地集成测试（环境已就绪）：真实连接 wenshu-postgres + MinIO 跑通 建库→建 schema→入库→上传→关联关系→幂等重跑
- 回归：既有 SQLite 测试套件不受影响

## Spec Patch

1. 新增场景：独立库与数据集 schema 不存在时自动创建
2. 新增场景：不同数据集生成同名表时不冲突（抽屉式隔离）
