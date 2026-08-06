# excel-smart-qa Skill：安装与 Docker 环境适配指南

本指南说明如何安装 excel-smart-qa Skill，以及在 PostgreSQL + pgvector + MinIO 等环境就绪后如何适配接入。

## 1. 目录结构

```
excel-smart-qa/
├── SKILL.md                 # Skill 入口（opencode 自动识别，含五阶段编排说明）
├── requirements.txt         # Python 依赖（openpyxl/pandas/jsonschema/xlrd）
├── __init__.py
├── prompts/                 # LLM 提示词（独立可调参）
│   ├── 分析1.prompt.md      #   第一次分析（业务理解/逻辑模型/清洗方案）
│   ├── 分析2.prompt.md      #   第二次分析（说明书/Chunk/schema/索引）
│   └── 修正.prompt.md       #   修正循环
├── scripts/                 # Python 确定性程序（不直连 LLM）
│   ├── parse_excel.py       #   阶段一：结构解析
│   ├── validate_logical.py  #   阶段三：逻辑校验 + 表头修正应用
│   ├── render_assets.py     #   阶段四：资产生成渲染
│   ├── validate_assets.py   #   阶段五：一致性校验
│   ├── check_deps.py        #   依赖检查
│   ├── common.py            #   公共工具
│   └── make_samples.py      #   样例生成
├── templates/               # JSON Schema + 渲染模板
├── samples/                 # 样例 Excel
├── tests/                   # 测试（93 个用例）
├── work/                    # 中间产物（运行时生成，gitignore）
└── output/                  # 旧输出路径（已废弃，勿用）
```

## 2. 安装 Skill

### 方式 A：项目内安装（推荐）

Skill 是 **OpenCode 项目级 skill**——把 `excel-smart-qa/` 目录放入项目的 `.opencode/skills/` 下即被自动识别：

```bash
# 在项目根目录
mkdir -p .opencode/skills
cp -r excel-smart-qa .opencode/skills/
```

验证：OpenCode 会话中输入 `/` 应能看到 `excel-smart-qa` 命令（触发词：「Excel 问数」「数据知识资产」「Excel 说明书」等）。

### 方式 B：全局安装（多项目复用）

放入用户级 skill 目录：`~/.config/opencode/skills/excel-smart-qa/`（Windows: `C:\Users\<用户名>\.config\opencode\skills\excel-smart-qa\`）。

> 注意：全局安装时，输出路径 `data/knowledge-assets/` 会锚定到**当前工作仓库根**（脚本按 skill 位置自动解析仓库根），多项目下各自独立，不冲突。

### 2.1 安装 Python 依赖

```bash
cd .opencode/skills/excel-smart-qa
pip install -r requirements.txt        # openpyxl pandas jsonschema xlrd
python -m scripts.check_deps            # 验证依赖完整
```

### 2.2 运行测试（验证安装）

```bash
python -m pytest tests/ -q              # 预期 93 passed
```

### 2.3 使用

在 OpenCode 会话中提供 Excel 路径，Skill 自动执行五阶段流水线，资产输出到 `data/knowledge-assets/<数据集名>/`。

## 3. 环境适配：PostgreSQL + pgvector + MinIO

Skill 本身**只生产知识资产**（说明书/Chunk/schema/索引/报告），不含建库/入库/向量化/检索——这些是后续能力。你的环境（PostgreSQL/pgvector/MinIO）就绪后，适配工作分三步：

### 3.1 资产对接点（Skill 输出 → 你的环境）

```
data/knowledge-assets/<数据集名>/
├── database_schema.json     # → PostgreSQL 建表（CREATE TABLE IF NOT EXISTS，可直接执行）
├── database-spec.md         # → 给 LLM 的说明书（text-to-SQL 用）
├── database_metadata.json   # → 说明书 LLM 版（结构化，可入库）
├── assets-index.json        # → 资产索引（可入库/向量库）
├── chunks/<topic>/chunk.json # → pgvector 向量化 + 检索
└── 校验报告.md / 处理报告.md
```

### 3.2 适配步骤（在 Docker 环境中）

**Step 1：建表入库（PostgreSQL）**

`database_schema.json` 的 `create_sql` 字段是**可直接执行的建表语句**（含 `CREATE TABLE IF NOT EXISTS` + 完整约束）。入库脚本示例：

```python
import json, psycopg2

schema = json.load(open("data/knowledge-assets/<数据集名>/database_schema.json", encoding="utf-8"))
conn = psycopg2.connect("host=localhost dbname=lng user=postgres password=***")
cur = conn.cursor()

for table in schema["tables"]:
    cur.execute(table["create_sql"])          # 表不存在则创建
    # 按 columns[].源列 从 Excel 读取数据 → INSERT
conn.commit()
```

关键字段：
- `tables[].create_sql` — 建表语句（表不存在则创建）
- `tables[].columns[].源列` — 源 Excel 列 ↔ 库字段映射
- `清洗规则` — 入库时的数据清洗指令

**Step 2：Chunk 向量化（pgvector）**

`chunks/<topic>/chunk.json` 的 `内容` 字段用于 embedding：

```sql
-- 启用 pgvector
CREATE EXTENSION IF NOT EXISTS vector;

-- 建向量表
CREATE TABLE IF NOT EXISTS chunk_embeddings (
  id SERIAL PRIMARY KEY,
  dataset TEXT,
  topic TEXT,
  content TEXT,
  source_excel TEXT,
  spec_file TEXT,          -- 关联 database-spec.md（回溯用）
  embedding vector(1536)   -- 按你的 embedding 模型维度
);
```

```python
# 向量化入库
from openai import OpenAI  # 或你的 embedding 服务
client = OpenAI()

for chunk in chunks:
    emb = client.embeddings.create(model="text-embedding-3-small",
                                   input=chunk["内容"]).data[0].embedding
    cur.execute(
        "INSERT INTO chunk_embeddings (dataset, topic, content, source_excel, spec_file, embedding) "
        "VALUES (%s,%s,%s,%s,%s,%s)",
        (dataset, chunk["topic"], chunk["内容"], chunk["来源Excel"],
         chunk["关联说明书"], emb))
```

**Step 3：检索 → 回溯说明书 → text-to-SQL**

```
用户 query
  → pgvector 向量检索（相似度 > 阈值）
  → 命中 chunk → 经 chunk 元数据（来源Excel / 关联说明书）
  → 定位 database-spec.md（说明书）或 assets-index.json
  → LLM 依据说明书生成 SQL
  → 查 PostgreSQL → 返回结果
```

`assets-index.json` 是回溯枢纽：`来源Excel ↔ chunks ↔ 说明书 ↔ schema` 映射齐全，可存入单独索引表或向量库。

### 3.3 MinIO 的适配

MinIO（对象存储）适合存放**原始资产文件与中间产物**：

- 上传 `data/knowledge-assets/<数据集名>/` 全部文件到 MinIO bucket（如 `lng-assets/`）
- `assets-index.json` 记录的是文件名，入库时补 MinIO 对象路径（如 `s3://lng-assets/<数据集名>/database-spec.md`）
- 元数据进 PostgreSQL，文件本体进 MinIO，Chunk 进 pgvector——三端各司其职

```python
from minio import Minio
client = Minio("localhost:9000", access_key="minioadmin", secret_key="minioadmin", secure=False)
client.fput_object("lng-assets", f"{dataset}/database-spec.md", "data/knowledge-assets/.../database-spec.md")
```

### 3.4 Docker Compose 参考

```yaml
# docker-compose.yml（pgvector + minio 示例）
services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: knowledge
    ports: ["5432:5432"]
    volumes:
      - pgdata:/var/lib/postgresql/data

  minio:
    image: minio/minio:latest
    command: server /data --console-address ":9001"
    environment:
      MINIO_ROOT_USER: minioadmin
      MINIO_ROOT_PASSWORD: minioadmin
    ports:
      - "9000:9000"   # S3 API
      - "9001:9001"   # Console
    volumes:
      - miniodata:/data

volumes:
  pgdata:
  miniodata:
```

启动：`docker compose up -d`，然后用 3.2 的脚本入库。

## 4. 常见问题

| 问题 | 解决 |
|---|---|
| 依赖缺失 | `pip install -r requirements.txt`，`python -m scripts.check_deps` 验证 |
| 资产输出位置 | 默认仓库根 `data/knowledge-assets/`；`render_assets.py --output <路径>` 可覆盖 |
| 新数据集质量回归 | 更新 `tests/test_quality_regression.py` 的 QUERIES/SQL_CASES 为数据集专属问题 |
| 表头识别不准 | 升级后启发式自动识别（特征分+数据完整性）；仍不准时分析1 表头确认可修正 |
| schema 约束缺失 | LLM 未给长度/精度时程序回退默认（VARCHAR(255)/DECIMAL(18,2)）并记警告 |

## 5. 升级维护

- 提示词调参：`prompts/*.prompt.md` 独立编辑
- JSON Schema：`templates/schema_analysis*.json`
- 渲染模板：`templates/*.j2`
- 测试：`python -m pytest tests/ -q`（93 用例含质量回归）
