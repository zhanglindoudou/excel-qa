## 1. 依赖与配置

- [x] 1.1 requirements.txt 增加 psycopg（PostgreSQL 客户端）与 minio-py（MinIO 客户端）依赖
- [x] 1.2 新增落地脚本共享配置模块（scripts/common.py 扩展或新模块）：PostgreSQL/MinIO 连接参数解析（CLI 参数优先，支持环境变量回退）

## 2. PostgreSQL 入库（D1）

- [x] 2.1 load_to_db.py 增加 `--engine sqlite|postgres` 参数（默认 sqlite，现有行为不变）
- [x] 2.2 实现 postgres 分支：连接 wenshu 库，执行 database_schema.json 的 create_sql 与索引语句（DROP 目标表后重建，保证幂等）
- [x] 2.3 实现 postgres 分支数据写入：按 columns[].源列 从 Excel 读取并批量 INSERT，回读行数比对
- [x] 2.4 补充 postgres 分支测试：建表/入库/回读统计/重复执行幂等/连接失败非零退出

## 3. MinIO 上传（D2）

- [x] 3.1 新增 scripts/upload_assets.py：参数 --dataset/--bucket/--endpoint/--access-key/--secret-key，遍历 data/knowledge-assets/<数据集名>/（含 chunks/）上传
- [x] 3.2 输出 s3://<bucket>/<数据集名>/<相对路径> 映射写入资产目录 minio-objects.json
- [x] 3.3 补充上传测试：目录全量上传成功/已存在对象覆盖/连接失败非零退出

## 4. 关联关系保存（D3）

- [x] 4.1 新增 scripts/save_relationships.py：在 wenshu 库创建 asset_datasets/asset_tables/asset_files/asset_chunks 元数据表（asset_ 前缀隔离）
- [x] 4.2 实现关系写入：从 database_schema.json、入库统计输出、assets-index.json/minio-objects.json 汇总，按 dataset_id 先删后插保证幂等
- [x] 4.3 补充关系保存测试：完整关联索引生成/重复执行无重复记录

## 5. 落地入口与文档（D4）

- [x] 5.1 新增 scripts/materialize.py：串行执行 入库→上传→关联关系保存，任一失败非零退出，支持 --only <load|upload|relations> 部分重跑
- [x] 5.2 SKILL.md 增加"落地阶段"说明（PostgreSQL/MinIO 对接用法与前置条件）
- [x] 5.3 setup-guide.md 第 3 章更新为实际可用的落地能力说明（含凭据来源、幂等语义、回滚方式）
- [x] 5.4 端到端验证：pipeline_mileage 资产跑通 入库→上传→关联关系，回读一致、对象可访问、元数据完整

## 6. 验证

- [x] 6.1 运行既有测试套件确认无回归（SQLite 路径与流水线解析逻辑不受影响）
- [x] 6.2 新增测试全部通过（入库/上传/关系/幂等/失败路径）

## 7. 向量化脚本可用性（增量）

- [x] 7.1 vectorize_chunks.py 增加 `--assets-dir` 参数（默认 `data/knowledge-assets/<数据集名>`），与 materialize.py 行为一致，修复硬编码相对路径导致从任意工作目录运行时资产目录解析失败的问题
- [x] 7.2 补充/调整向量化测试：显式 assets-dir 与默认值两种路径均可正确读取资产目录
