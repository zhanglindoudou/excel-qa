---
name: excel-smart-qa
description: 将 Excel（.xlsx/.xls）转换为标准化数据知识资产（数据库说明书双份、检索 Chunk、建表 schema 与入库材料、对应关系索引、校验/处理报告）的 OpenCode Skill。触发词：Excel 问数、数据知识资产、Excel 说明书、检索 Chunk、入库材料、Excel 结构化、建表材料。
---

# Excel 智能问数（excel-smart-qa）

将 Excel 文件转换为标准化的**数据知识资产**，供后续智能问数（检索、Text-to-SQL、入库）消费。产物语言：中文。

## 输入输出

- **输入**：一个或多个 Excel 文件路径（`.xlsx` / `.xls`），或包含 Excel 的目录。
- **数据集标识（双字段，重要）**：每个数据集有两个标识，一一对应、由系统维护，**不得混淆**：
  - **uuid（程序标识）**：上传时生成（`uuid.uuid4().hex[:16]`，16 位小写 hex）。PG schema、MinIO 前缀、`work/` 目录、Chunk 的 dataset_id 等一切程序相关标识一律用它，脚本不再 normalize。
  - **数据集名称（展示名）**：中文名（默认取文件名去扩展名），仅用于说明书「数据集」标题、索引「数据集」字段、asset_datasets 展示名等展示类字段/文案。
  - 规则：查数据库/SQL/程序相关内容一律用 uuid；展示类名称字段一律填中文名；禁止从文件路径推断展示名。
- **输出**：每个 Excel 独立产出至 `data/knowledge-assets/<uuid>/`：
  - `database-spec.md`：数据库说明书（人读版）
  - `database_metadata.json`：数据库说明书（LLM 版，与 md 同源一致）
  - `database_schema.json`：建表定义（`CREATE TABLE IF NOT EXISTS`，支持表不存在则创建）+ 源列↔库字段↔类型/单位/清洗映射（**降级模式下不产出**——见「阶段四 · 降级模式」）
  - `assets-index.json`：来源 Excel ↔ Chunk ↔ 说明书 ↔ schema 对应关系索引
  - `chunks/<topic>/chunk.json`：检索 Chunk（仅 JSON，含来源 Excel 与关联说明书元数据）
  - `校验报告.md`、`处理报告.md`

## 运行环境（必读）

- 所有命令**以本 Skill 根目录为工作目录**执行（`scripts/`、`work/`、`config.json` 均相对它），不要 `cd` 到仓库根目录，否则 `ModuleNotFoundError: No module named 'scripts'`。
- **连接信息集中配置**：编辑本目录 `config.json`（模板 `config.example.json`，含密码不入版本库；换机部署复制模板改值即可），各落地/向量脚本自动读取，命令行可覆盖：

| 配置段 | 字段 | 说明 |
|---|---|---|
| `postgres` | host/port/user/password/database/maintenance_db | 默认 127.0.0.1:5432，库 excel_qa |
| `minio` | endpoint/access_key/secret_key/bucket | 默认 127.0.0.1:9000，桶 excel-assets |
| `embedding` | url/model/dim | 默认 http://localhost:8006，bge-m3，768 |

- 参数优先级：**CLI 参数 > 环境变量（PGHOST/PGPORT/PGUSER/PGPASSWORD、MINIO_ENDPOINT/MINIO_ACCESS_KEY/MINIO_SECRET_KEY/MINIO_BUCKET、EMBED_URL/EMBED_MODEL）> config.json > 内置默认**。

## 前置检查

```bash
python -m scripts.check_deps
```

依赖：`openpyxl`、`pandas`、`jsonschema`、`xlrd`（缺失时按提示 `pip install ...`）。

## 五阶段流水线（opencode 会话内编排）

> 流水线由本 Skill 在会话内推进：**确定性步骤调用 Python 脚本，LLM 分析步骤由会话模型承担**。Python 程序不直连 LLM。

对每个 Excel 文件 `<xlsx>`，程序标识 `<uuid>`（新数据集先执行 `python -c "import uuid; print(uuid.uuid4().hex[:16])"` 生成；同一数据集断点续跑必须复用原 uuid），展示名 `<展示名>`（中文名，默认取文件名去扩展名）。后续命令的 `--name`/`--dataset` 一律传 `<uuid>`，展示名走 `--dataset-name`/`--original-name`。

### 阶段一：客观结构解析（程序）

```bash
python -m scripts.parse_excel --input <xlsx> --outdir work --name <uuid> --original-name <展示名>
```

产出 `work/<uuid>/结构描述.json`（Sheet/表头/列/类型/画像/合并单元格，不推断业务含义）。断点续跑：文件已存在则跳过（也可直接复用已有结构描述）。

### 层级序号表（结构描述含 hierarchy 段）

- 序号列编码上下级关系的报表式 Excel（任意深度/格式变体/叶子行序号可为空），
  由 `scripts/hierarchy.py` 程序化识别（不依赖 LLM）
- 入库建模为两张表：**层级表**（`{sheet}_groups`，每个上级行一行）+ **明细表**
  （叶子行全部数据，含 `父级名称`/`路径` 下填列）
- 表名/列名/类型由程序草案固定（`hierarchy.draft`），分析2 只填字段说明/口径；
  说明书含「层级结构」章节（口径标注/合计校验/重名提示）
- 校验器强制 `HIER_*` 错误：表集合与草案不一致即失败

### 阶段二：LLM 分析1（会话模型）

1. 读取 `work/<uuid>/结构描述.json`，加载 `prompts/分析1.prompt.md` 并注入结构描述。
2. 会话模型按 `templates/schema_analysis1.json` 输出 JSON，**用写文件工具写入** `work/<uuid>/analysis1.json`（重写整个文件）。
3. 程序校验：文件存在 → `json.load` 成功 → `jsonschema.validate` 通过；任一失败计入修正轮次。

### 阶段三：程序校验与自动修正（程序 + LLM，上限 N 轮）

```bash
python -m scripts.validate_logical --structure work/<uuid>/结构描述.json --analysis work/<uuid>/analysis1.json --round <N>
```

- 校验项：引用闭合（列/Sheet/表存在）、字段类型一致、主键唯一、表关系闭合、清洗规则白名单、无依据推断检测。
- 有 error 级错误 → 加载 `prompts/修正.prompt.md` 注入错误清单 → 会话模型**重写整个 analysis1.json**（仅修正错误部分）→ 重新校验。
- **最多 3 轮**；超限输出失败状态与错误清单并终止。

### 阶段四：LLM 分析2 子工作流（4 步，会话模型 → 程序渲染）

读取确认后的 `结构描述.json` + `analysis1.json`，按 **4 步子工作流** 推进（每步 LLM 小输出 + 程序校验 + 修正循环 ≤3）。

**依赖关系**：A→B→C 串行（B 依赖 A 的表清单、C 依赖 B 的字段信息）；**Step D（检索 Chunk）仅依赖结构描述与分析1，与 A/B/C 产出无依赖，可与 C 并行或先行**（其 prompt 输入注入段只引用这两个文件）。C 修正耗尽时流水线**不终止**，进入降级模式继续产出其余资产（见下文）。

**Step A：说明书·结构骨架**
```bash
python -m scripts.validate_analysis2_parts --part structure --data work/<uuid>/analysis2-structure-part.json --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json
```

**Step B：说明书·字段细节**（依赖 Step A）
```bash
python -m scripts.validate_analysis2_parts --part fields --data work/<uuid>/analysis2-fields-part.json --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json
```

**Step C：schema/入库材料**（依赖字段信息）
```bash
python -m scripts.validate_analysis2_parts --part schema --data work/<uuid>/analysis2-schema-part.json --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json
```

**Step D：检索 Chunk**
```bash
python -m scripts.validate_analysis2_parts --part chunks --data work/<uuid>/analysis2-chunks-part.json --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json
```
> D 不依赖 A/B/C 产物，C 失败不影响 D。

每步流程：加载对应子 prompt（`prompts/分析2.结构骨架.prompt.md` / `分析2.字段细节.prompt.md` / `分析2.schema.prompt.md` / `分析2.chunk.prompt.md`）→ 会话模型写入 part 文件 → 程序校验 → 有 error 加载 `修正.prompt.md` 重写整个 part → 重新校验（**≤3 轮**）。**A→B→C 串行门禁：前序未通过不得进入下一步；Step D 独立，不阻塞。**

> part 文件统一命名 `analysis2-<part>-part.json`（与 `结构描述.json` 同目录）。四步全部完成后可一次校验（**降级模式下不要跑 `--all`**——schema part 必然失败，改用 `--part` 分别校验存活 part）：

```bash
python -m scripts.validate_analysis2_parts --all --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json
```

**合并**（全部通过后）：
```bash
python -m scripts.merge_analysis2 --structure work/<uuid>/analysis2-structure-part.json --fields work/<uuid>/analysis2-fields-part.json --schema work/<uuid>/analysis2-schema-part.json --chunks work/<uuid>/analysis2-chunks-part.json --name <uuid> --dataset-name <展示名> --out work/<uuid>/analysis2.json
```

### 降级模式（Step C 失败不终止流水线）

- **触发**：Step C（schema/入库材料）校验 3 轮耗尽仍未通过。流水线**不终止**：继续完成 Step D → 合并 → 渲染 → 校验，仅缺 schema 类资产。
- **合并**（降级合并，产物无「数据库schema与入库材料」键，处理说明标注降级）：
  ```bash
  python -m scripts.merge_analysis2 --structure work/<uuid>/analysis2-structure-part.json --fields work/<uuid>/analysis2-fields-part.json --chunks work/<uuid>/analysis2-chunks-part.json --name <uuid> --dataset-name <展示名> --skip-schema --out work/<uuid>/analysis2.json
  ```
- **渲染/校验自动识别降级**（无需额外参数）：不产出 `database_schema.json`、`assets-index.json` 无 schema 条目、处理报告/校验报告标注「降级模式」并跳过表关系/schema 一致性校验项（说明书/字段/指标/Chunk 校验不减弱）。
- **不可用能力**：入库（load_to_db）、落地（materialize）、向量化（vectorize_chunks）均依赖 `database_schema.json`，**降级数据集禁止执行**。
- **恢复路径**（复用原 uuid，断点续跑语义）：人工修复 `analysis2-schema-part.json` → `--part schema` 校验通过 → 全量合并（去掉 `--skip-schema`）→ `render_assets`（覆盖写自动补出 `database_schema.json` 并刷新处理报告）→ `validate_assets` → 可选入库/落地/向量化。

**程序渲染**（生成 6+N 资产，断点续跑）：
```bash
python -m scripts.render_assets --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json --analysis2 work/<uuid>/analysis2.json --name <uuid> --dataset-name <展示名>
```

### 阶段五：知识资产一致性校验（程序 + LLM，上限 N 轮）

```bash
python -m scripts.validate_assets --structure work/<uuid>/结构描述.json --analysis1 work/<uuid>/analysis1.json --analysis2 work/<uuid>/analysis2.json --chunks-dir data/knowledge-assets/<uuid>/chunks --out data/knowledge-assets/<uuid>/校验报告.md
```

- 校验项：字段真实存在、指标/维度来源、表关系一致、Chunk 与说明书一致、Chunk 纯净性（不含 schema 细节）。
- 降级数据集（analysis2 无 schema 键）：跳过表关系/schema 一致性校验项，校验报告标注「降级模式」；说明书字段/指标/Chunk 校验不减弱。
- 有 error → 加载 `prompts/修正.prompt.md` 注入错误清单 → 会话模型重写 analysis2 对应部分（仅修正错误，上限 N 轮）→ 重渲染。
- 通过后输出最终 `校验报告.md` 与 `处理报告.md`。

### 入库（可选，程序确定性执行，无 LLM）

按 `database_schema.json` 建表 + 从 Excel 读数据入库（示例 SQLite；换 PostgreSQL 改连接即可）。**降级数据集（缺 `database_schema.json`）不可执行本步骤**：

```bash
python -m scripts.load_to_db --schema data/knowledge-assets/<uuid>/database_schema.json --excel <xlsx> --db <output.db>
```

- 自动执行 `create_sql`（表不存在则创建）与 `索引语句`（独立 CREATE INDEX）
- 按 `columns[].源列` 映射读取 Excel 数据并 INSERT，类型自动适配（数字年份→字符串、字符串数值→数值）

### 落地（可选，程序确定性执行，无 LLM）

将知识资产落地到本地环境（PostgreSQL 独立库 excel_qa + MinIO）。**降级数据集（缺 `database_schema.json`）不可执行本步骤**：

```bash
# 一键落地（推荐）：入库 → MinIO 上传 → 关联关系保存（连接信息读 config.json）
python -m scripts.materialize --dataset <uuid> --dataset-name <展示名> --excel <xlsx>

# 部分重跑
python -m scripts.materialize --dataset <uuid> --dataset-name <展示名> --excel <xlsx> --only load --only upload

# 单步执行
python -m scripts.load_to_db --schema data/knowledge-assets/<uuid>/database_schema.json \
    --excel <xlsx> --engine postgres --dataset <uuid> --dataset-name <展示名>
python -m scripts.upload_assets --dataset <uuid>
python -m scripts.save_relationships --dataset <uuid> --dataset-name <展示名>
```

前置条件：PostgreSQL（目标库 excel_qa 自动创建，每数据集独立 schema）与 MinIO（bucket excel-assets 自动创建）。
连接凭据：CLI 参数优先，环境变量回退，config.json 兜底（见「运行环境」）。
幂等语义：表 DROP→CREATE→重插，元数据先删后插，MinIO 对象覆盖；重复执行结果一致。
清理：`DROP SCHEMA <dataset_id> CASCADE`（仅显式执行，会级联删除该数据集全部表）。

**落地后验证**（MinIO 容器内 mc 的 alias 凭据易失效——容器重启/重建后 `/tmp/.mc/config.json` 丢失或为空导致 `Access Denied`，先重建 alias 再验证）：

```bash
docker exec wenshu-minio mc alias set local http://minio:9000 minioadmin minioadmin123
docker exec wenshu-minio mc ls --recursive local/excel-assets/<uuid>/ | wc -l
docker exec wenshu-postgres psql -U wenshu -d excel_qa -c "SELECT count(*) FROM asset_files"
```

### 向量化入库（可选，程序确定性执行，无 LLM）

将 Chunk 资产向量化入 pgvector（excel_qa 库 `asset_chunk_vectors` 表，每行自带关联快照：业务表名 + MinIO 对象路径 + 来源 Excel）。**降级数据集（缺 `database_schema.json`）不可执行本步骤**：

```bash
# 向量化入库（embedding 服务默认 http://localhost:8006，模型 bge-m3，768 维，读 config.json）
python -m scripts.vectorize_chunks --dataset <uuid>
```

- 前置条件：embedding 服务可用（**POST** 探测：`curl -X POST http://localhost:8006/v1/embeddings -H 'Content-Type: application/json' -d '{"model":"bge-m3","input":"测试"}'`，注意 GET 返回 404 属正常）、excel_qa 库已启用 pgvector（脚本自动 `CREATE EXTENSION IF NOT EXISTS vector`）。
- 幂等语义：按 dataset_id 先删后插，重复执行结果一致；换 embedding 模型需重跑向量化（维度变化时脚本报错提示）。
- 常用参数：`--dim`（向量维度，默认 768）、`--embed-url`、`--model`。
- **检索（CLI/HTTP）已迁移至独立 Skill `excel-smart-qa-search`**（同仓库 `.opencode/skills/excel-smart-qa-search/`），本 Skill 不再包含检索代码。

## 使用说明

1. **触发**：会话中提及「Excel 问数 / 数据知识资产 / Excel 说明书」等触发词时应用本 Skill。
2. **断点续跑**：任一阶段产物已存在即跳过；重新执行不会重复生成。
3. **修正轮次**：阶段三/五各上限 N 轮，超限输出失败状态与错误清单，需人工介入。阶段四 Step C 超限走**降级模式**（见阶段四），不终止流水线；恢复补全后重渲染自动覆盖 `database_schema.json` 并刷新处理报告。
4. **调参入口**：`prompts/` 下三个提示词各自独立成文件，可单独调整；`templates/` 下为返回 JSON Schema 与渲染模板。
5. **范围边界**：本 Skill 生成知识资产（说明书/Chunk/schema/索引/报告）并入库落地（PostgreSQL/MinIO + pgvector 向量化）；向量检索（CLI/HTTP）与问答在独立 Skill `excel-smart-qa-search`；Text-to-SQL 为后续工作。
6. **质量回归**：`python -m pytest tests/` 覆盖解析/校验/渲染/入库全流程；检索相关测试与样例资产命中率验证已随检索代码迁移至 `excel-smart-qa-search`。
