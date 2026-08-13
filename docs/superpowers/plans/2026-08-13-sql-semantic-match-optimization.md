# Text-to-SQL 语义匹配优化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 解决站名等文本实体词的口语化表达与库值命名差异导致的 Text-to-SQL 空结果(枚举注入 + 模糊匹配规则 + 空结果证据闸门与 LLM 重试)。

**Architecture:** 入库侧两级枚举上限打通(parse_excel 50→200、render_assets 2-20→2-200 且名称类字段纳入、截断标注);SQL 生成 prompt 增加分层匹配规则(标准值精确优先,兜底 ILIKE 核心关键词);执行 0 行时证据闸门(提取 WHERE 文本列 → 查 DISTINCT 真实值 → n-gram 重叠判断)决定是否一次 LLM 重试(L2 可配置更强模型)。问答不用 opencode。

**Tech Stack:** Python 3.12 / 两个 skill(parse_excel/render_assets/rag_pipeline)+ 后端 FastAPI / pytest。

## Global Constraints

- **skill 测试命令**(excel-smart-qa,parse/render 所在;必须清空 DB 相关 env 防干扰):
```bash
cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa
env -u PGHOST -u PGUSER -u PGPASSWORD -u PGDATABASE -u MINIO_ENDPOINT -u MINIO_ACCESS_KEY \
  -u MINIO_SECRET_KEY -u REDIS_URL -u WORK_DIR -u ASSETS_DIR \
  PYTHONPATH=/data/excel-smart-qa/docker/backend/.pylib:. \
  /data/excel-smart-qa/docker/backend/.venv/bin/python -m pytest tests/test_<文件> -q
```
- **search skill 测试命令**(rag_pipeline 所在):
```bash
cd /data/excel-smart-qa/.opencode/skills/excel-smart-qa-search
PYTHONPATH=/data/excel-smart-qa/docker/backend/.pylib:. \
  /data/excel-smart-qa/docker/backend/.venv/bin/python -m pytest tests/test_rag_pipeline.py -q
```
- **后端测试命令**(ask_service 接线):
```bash
cd /data/excel-smart-qa/docker/backend
MINIO_IP=$(docker inspect my_minio --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
SKILL_OLD=/data/excel-smart-qa/.opencode/skills/excel-smart-qa \
SKILL_SEARCH=/data/excel-smart-qa/.opencode/skills/excel-smart-qa-search \
PGHOST=localhost PGUSER=vector_admin PGPASSWORD='MySecurePassword123!' PGDATABASE=excel_qa \
MINIO_ENDPOINT=$MINIO_IP:9001 MINIO_ACCESS_KEY=superadmin MINIO_SECRET_KEY='137305zhang..' \
REDIS_URL=redis://localhost:6379/15 WORK_DIR=/tmp/qa_work ASSETS_DIR=/tmp/qa_assets \
PYTHONPATH=.pylib:. .venv/bin/python -m pytest tests/test_ask_service.py -q
```
- **已知基线**(与本次无关,回归时如实记录,不改断言):
  - excel-smart-qa skill: 179 passed / 9 failed(db_utils env fallback 需干净 env、E2E 需基础设施、prompt/validate 断言漂移);**本计划涉及文件基线: `test_parse_excel.py`+`test_render_assets.py` 干净 env 下 36/36 通过**
  - search skill: 99 passed / 3 failed(`fetchmany(200)` vs 代码 500、旧语义校验断言)——旧断言漂移
  - 后端: 132/2(ingest keyword 漂移)、前端 42/42
- **commit 信息**: 末尾带 `Co-Authored-By: Claude <noreply@anthropic.com>`
- **git add 纪律**: 当前工作区有未提交遗留改动,只精确 add 本任务文件;`.opencode/skills/*` 在 git 管理内
- 不新增依赖;每个任务先红后绿再 commit

---

### Task 1: parse_excel 枚举值上限 50→200

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/parse_excel.py`(约 194-196 行)
- Test: `.opencode/skills/excel-smart-qa/tests/test_parse_excel.py`

**Interfaces:**
- Consumes: 现有 `parse_excel.parse(path) -> {sheets: [{columns, fields: {列名: {枚举值, ...}}}]}`
- Produces: `MAX_PARSE_ENUM_VALUES = 200` 模块常量;字段画像「枚举值」上限 50→200
- 下游依赖: render_assets(Task 2)读取 structure 的「枚举值」

- [ ] **Step 1: 写失败测试**

在 `tests/test_parse_excel.py` 末尾追加(文件已 import openpyxl、pytest,有 `_single_col_xlsx` helper):

```python
def test_enum_values_above_50_injected(tmp_path):
    """51-200 个去重值: 枚举值完整注入(旧上限 50 会返回 None)。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i}" for i in range(55)])
    r = parse_excel.parse(str(p))
    enum = r["sheets"][0]["fields"]["站名"]["枚举值"]
    assert enum is not None
    assert len(enum) == 55


def test_enum_values_capped_at_200(tmp_path):
    """201+ 去重值: 截断为 200。"""
    p = tmp_path / "t.xlsx"
    _single_col_xlsx(p, "站名", [f"站{i}" for i in range(210)])
    r = parse_excel.parse(str(p))
    enum = r["sheets"][0]["fields"]["站名"]["枚举值"]
    assert len(enum) == 200
```

- [ ] **Step 2: 跑测试确认失败**

Run: excel-smart-qa skill 测试命令,文件 `tests/test_parse_excel.py`
Expected: 新 2 个测试 FAIL(枚举值为 None / 长度 50)

- [ ] **Step 3: 实现**

`parse_excel.py` 顶部常量区(其他常量附近)加:

```python
MAX_PARSE_ENUM_VALUES = 200  # 字段枚举值注入上限(与 render_assets 对齐;全列去重完整,仅截断)
```

194-196 行的「枚举值」改(**截断语义**: 去重值 >0 时返回截断到上限的列表;=0 时返回 None;原「>50 返回 None」的旧行为废弃):

```python
            "枚举值": sorted({_serialize(v) for v in nonempty_values}, key=str)[:MAX_PARSE_ENUM_VALUES]
            if len({_serialize(v) for v in nonempty_values}) > 0
            else None,
```

注意: 截断语义会改变下游 `ingest_service._is_business_entity_column` 的行为(51-200 去重列从「无枚举值被跳过」变为「有枚举值被识别为业务实体」)——这是设计意图方向(实体列应暴露枚举值),Task 6 会清理该函数与 validate_assets.py 的过时注释。

- [ ] **Step 4: 跑测试确认通过**

Run: excel-smart-qa skill 测试命令,`tests/test_parse_excel.py`
Expected: 全绿(18 旧 + 2 新 = 20)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa
git add .opencode/skills/excel-smart-qa/scripts/parse_excel.py \
        .opencode/skills/excel-smart-qa/tests/test_parse_excel.py
git commit -m "$(cat <<'EOF'
feat: parse_excel 字段枚举值上限 50→200(MAX_PARSE_ENUM_VALUES)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 2: render_assets 枚举扩展(名称类字段 + 上限 200 + 截断标注)

**Files:**
- Modify: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`

**Interfaces:**
- Consumes: Task 1 的 structure「枚举值」(≤200);现有 `_build_enum_map(structure, analysis2) -> dict[str, list]`、`_render_database_spec_md(analysis2, enum_map, dataset_name=None)`
- Produces:
  - `MAX_ENUM_VALUES = 200` 模块常量
  - `_build_enum_map` 返回 `tuple[dict[str, list], dict[str, int]]`: `(enum_map, totals)`——totals 为截断字段的真实总数(兼容性: 调用处与测试同步更新)
  - `_render_database_spec_md(analysis2, enum_map, totals=None, dataset_name=None)`: totals 非空时对截断字段标注「(取值:…,共N个,仅展示前200)」

- [ ] **Step 1: 写失败测试**

更新 `tests/test_render_assets.py`:

1. 修改 `test_build_enum_map_skips_noise_columns`(现在返回 tuple;「名称」不再跳过;31 值不再跳过):
   - 在 structure 的 columns/fields 增加「站名」列(值 ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"])
   - `enum_map, totals = _build_enum_map(structure, analysis2)`
   - 断言 `enum_map["station_name"] == ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]`
   - 「销售渠道」31 个值(原超长跳过用例)→ 现在注入 31 个(`assert "sales_channel" in enum_map`)
   - 保留: order_id/unit_price 不注入
2. 新增 `test_build_enum_map_truncates_at_200`:
   - 「站名」列 210 个去重值 → `len(enum_map["station_name"]) == 200`,`totals["station_name"] == 210`
3. 新增 `test_spec_md_truncation_marker`:
   - `_render_database_spec_md(analysis2, enum_map, totals={"station_name": 210})` → md 含「仅展示前200」与「共210个」

- [ ] **Step 2: 跑测试确认失败**

Run: excel-smart-qa skill 测试命令,`tests/test_render_assets.py`
Expected: FAIL(枚举跳过逻辑未改、返回非 tuple、无截断标注)

- [ ] **Step 3: 实现**

`render_assets.py` 改动:

```python
MAX_ENUM_VALUES = 200  # 说明书注入枚举值上限;超过截断并标注
```

`_build_enum_map` 改为(noise_cols 移除「名称」,上限用常量,返回 tuple):

```python
def _build_enum_map(structure, analysis2):
    """构建 字段名 → 枚举值列表 映射。

    返回 (enum_map, totals): enum_map 为 {字段名: [值...]}(截断到 MAX_ENUM_VALUES);
    totals 为 {字段名: 全量去重数}(仅截断字段有)——渲染时标注「共N个,仅展示前200」,
    让 LLM 知道取值可能不全,应走 ILIKE 兜底。
    实体类字段(站名/名称/公司等)纳入;仍跳过纯数字/日期/编号/ID 等噪音列。
    """
    noise_cols = ("ID", "编号", "日期", "备注", "时间", "价格", "金额",
                  "成本", "额度", "数量", "目标", "单位", "未命名列")  # 「名称」已移除
    col_enums = {}
    col_totals = {}
    for sheet in structure.get("sheets", []):
        for col in sheet.get("columns", []):
            cname = col["name"]
            if any(n in cname for n in noise_cols):
                continue
            enum = sheet.get("fields", {}).get(cname, {}).get("枚举值") or []
            biz = []
            for v in enum:
                s = str(v).strip()
                if not s or s.isdigit():
                    continue
                if len(s) >= 4 and s[:4].isdigit():
                    continue  # 日期/年份
                if s not in biz:
                    biz.append(s)
            if len(biz) > 1:
                col_enums[cname] = biz[:MAX_ENUM_VALUES]
                # 达到上限即可能被 parse 截断(parse 上限=200 与 render 相同,
                # 故用「>=」而非「>」): 总数用 fields 的 unique_count(无上限的全量去重数)
                if len(biz) >= MAX_ENUM_VALUES:
                    col_totals[cname] = (sheet.get("fields", {}).get(cname, {})
                                         .get("unique_count")) or len(biz)
    if not col_enums:
        return {}, {}
    field_enums = {}
    field_totals = {}
    for t in analysis2.get("数据库schema与入库材料", {}).get("tables", []):
        for c in t.get("columns", []):
            src = c.get("源列")
            if src in col_enums:
                field_enums.setdefault(c.get("字段名"), [])
                for v in col_enums[src]:
                    if v not in field_enums[c.get("字段名")]:
                        field_enums[c.get("字段名")].append(v)
                if src in col_totals:
                    field_totals[c.get("字段名")] = col_totals[src]
    return field_enums, field_totals
```

注意: 原代码 `if 1 < len(biz) <= 20` 改为 `if len(biz) > 1`(0/1 个值无枚举意义);「销售渠道」31 值从跳过变为注入——检查是否有其他测试断言 31 值跳过(有则同步更新)。

`_render_database_spec_md` 签名改为 `(analysis2, enum_map, totals=None, dataset_name=None)`,字段说明渲染段改为:

```python
        enums = enum_map.get(f["字段名"])
        if enums:
            total = (totals or {}).get(f["字段名"])
            if total:
                desc += f"（取值：{'、'.join(enums)}，共{total}个，仅展示前{MAX_ENUM_VALUES}个，可能不全）"
            else:
                desc += f"（取值：{'、'.join(enums)}）"
```

render 主流程调用处同步: `enum_map, totals = _build_enum_map(structure, analysis2)`,传入 `_render_database_spec_md(analysis2, enum_map, totals=totals, dataset_name=...)`(找到调用处逐一更新;`database_metadata.json` 若同样注入枚举值则保持现状不动,本次只改 md)。

- [ ] **Step 4: 跑测试确认通过**

Run: excel-smart-qa skill 测试命令,`tests/test_parse_excel.py tests/test_render_assets.py`
Expected: 全绿(36 基线 + 新测试)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa
git add .opencode/skills/excel-smart-qa/scripts/render_assets.py \
        .opencode/skills/excel-smart-qa/tests/test_render_assets.py
git commit -m "$(cat <<'EOF'
feat: render_assets 枚举注入扩展(名称类字段 + 上限200 + 截断标注)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 3: SQL 生成 prompt 分层匹配规则

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`(SQL_SYSTEM_PROMPT,约 604-645 行)
- Test: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`

**Interfaces:**
- Consumes: 现有 `SQL_SYSTEM_PROMPT` 常量(纯文本,无外部依赖)
- Produces: 强化后的规则 8(文本实体词分层匹配: 标准值精确优先,ILIKE 核心关键词兜底)

- [ ] **Step 1: 写失败测试**

在 `tests/test_rag_pipeline.py` 末尾追加:

```python
def test_sql_prompt_has_fuzzy_match_rules():
    """SQL_SYSTEM_PROMPT 必须包含文本实体词的分层匹配规则。"""
    prompt = rag_pipeline.SQL_SYSTEM_PROMPT
    assert "口语化" in prompt
    assert "ILIKE" in prompt
    assert "核心关键词" in prompt
    assert "禁止直接用用户原话" in prompt
    assert "仅展示前" in prompt  # 截断标注 → ILIKE 规则
```

- [ ] **Step 2: 跑测试确认失败**

Run: search skill 测试命令
Expected: FAIL(现有 prompt 无这些关键词)

- [ ] **Step 3: 实现**

`SQL_SYSTEM_PROMPT` 的规则 8 替换为(spec Part B 文本):

```
    "8. WHERE 中的文本实体词(站名/名称/公司名/产品名等)是用户口语化表达，与库内存储值"
    "存在命名差异（可能多了/少了「LNG/接收站/省/市」等词）：\n"
    "   a) 优先使用说明书「(取值:…)」段中的标准写法做精确匹配(= / IN)——精确匹配"
    "不被禁用，禁用的只是「用用户原话做精确匹配」(必然失败)\n"
    "   b) 用户说法与标准值不一致，或说明书未给出取值时：\n"
    "      - 禁止直接用用户原话做 = 或 IN 精确匹配\n"
    "      - 必须提取核心关键词（去掉「省/市/县/接收站/LNG/公司」等通用词），"
    "用 ILIKE '%关键词%' 模糊匹配；一个实体词拆成一个 ILIKE 条件，多个实体词用 OR 连接\n"
    "      - 禁止把完整用户短语塞进 ILIKE（如 '%新天唐山接收站%' 无法匹配"
    "「新天唐山LNG接收站」，必须用 '%新天唐山%'）\n"
    "   c) 说明书取值标注「仅展示前N」时，取值可能不全，一律走 ILIKE\n"
```

(注意保持现有相邻规则 9-12 不变;原有规则 8 内容整段替换。)

- [ ] **Step 4: 跑测试确认通过**

Run: search skill 测试命令
Expected: 新测试 PASS,既有 99 passed / 3 failed 基线不变(不新增失败)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py \
        .opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py
git commit -m "$(cat <<'EOF'
feat: SQL生成prompt增加文本实体词分层匹配规则(标准值精确优先,ILIKE核心关键词兜底)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 4: 空结果证据闸门(列提取 + DISTINCT 取值 + n-gram 重叠)

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`
- Test: `.opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py`

**Interfaces:**
- Consumes: 现有 `_TABLE_REF_RE`(FROM/JOIN 表引用)、`qualify_table_names`、psycopg 连接模式(execute_query 内)、`update_task`
- Produces:
  - `_extract_text_where_columns(sql: str) -> list[str]` — WHERE 中与字符串字面量比较的列名(排除纯数字/年份字面量)
  - `_fetch_distinct_values(col: str, tables: list[str], schema: str, pg_params: dict, limit: int = 50) -> list[str]` — 对 FROM 表依次尝试,异常跳过
  - `_has_entity_overlap(question: str, values: list[str], min_span: int = 3) -> bool` — n-gram 双向包含(跳过纯数字值、含省/市/县/年/月片段)
  - `gate_empty_result(sql, question, schema, tables, pg_params) -> tuple[bool, dict]` — `(should_retry, evidence: {col: [值]})`

- [ ] **Step 1: 写失败测试**

在 `tests/test_rag_pipeline.py` 末尾追加:

```python
class TestEmptyResultGate:
    def test_extract_text_where_columns(self):
        sql = ('SELECT * FROM t WHERE station_name IN (\'新天唐山接收站\', \'曹妃甸站\') '
               'AND year = \'2026\' AND num > 5 AND area BETWEEN 1 AND 2')
        cols = rag_pipeline._extract_text_where_columns(sql)
        assert cols == ["station_name"]  # year 纯数字字符串、num/area 数字比较排除

    def test_extract_text_where_columns_qualified(self):
        sql = 'SELECT * FROM "s"."t" WHERE "s"."station_name" = \'x\''
        assert rag_pipeline._extract_text_where_columns(sql) == ["station_name"]

    def test_extract_no_where(self):
        assert rag_pipeline._extract_text_where_columns("SELECT * FROM t") == []

    def test_fetch_distinct_values(self, monkeypatch):
        calls = []

        class FakeCur:
            def __init__(self):
                self._rows = []
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql):
                calls.append(sql)
                if "station_name" in sql:
                    self._rows = [("新天唐山LNG接收站",), ("中石油唐山曹妃甸LNG接收站",)]
            def fetchmany(self, n): return self._rows

        class FakeConn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return FakeCur()

        monkeypatch.setattr(rag_pipeline, "psycopg",
                            mock.Mock(connect=lambda **kw: FakeConn()))
        values = rag_pipeline._fetch_distinct_values("station_name", ["t"], "s", {})
        assert values == ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert any("station_name" in c for c in calls)

    def test_fetch_distinct_values_skips_errors(self, monkeypatch):
        def boom(**kw): raise Exception("no such column")
        monkeypatch.setattr(rag_pipeline, "psycopg", mock.Mock(connect=boom))
        assert rag_pipeline._fetch_distinct_values("nope", ["t"], "s", {}) == []

    def test_has_entity_overlap_hit(self):
        values = ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert rag_pipeline._has_entity_overlap("新天唐山接收站", values) is True

    def test_has_entity_overlap_year_miss(self):
        assert rag_pipeline._has_entity_overlap("2025年进口量", ["2026", "2027"]) is False

    def test_has_entity_overlap_generic_word_miss(self):
        values = ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
        assert rag_pipeline._has_entity_overlap("河北省接收站情况", values) is False

    def test_gate_no_text_cols(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline, "psycopg", mock.Mock())
        ok, ev = rag_pipeline.gate_empty_result(
            "SELECT * FROM t WHERE year = '2026'", "2026年数据", "s", ["t"], {})
        assert ok is False and ev == {}

    def test_gate_overlap_triggers_retry(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline, "psycopg",
                            mock.Mock(connect=lambda **kw: _FakeConn(["新天唐山LNG接收站"])))
        ok, ev = rag_pipeline.gate_empty_result(
            "SELECT * FROM t WHERE station_name = '新天唐山接收站'",
            "新天唐山接收站进口量", "s", ["t"], {})
        assert ok is True
        assert ev["station_name"] == ["新天唐山LNG接收站"]
```

辅助(放在测试文件顶部或类内):

```python
class _FakeConn:
    def __init__(self, rows): self._rows = rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self):
        return _FakeCur(self._rows)
class _FakeCur:
    def __init__(self, rows): self._rows = rows
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql): pass
    def fetchmany(self, n): return [(v,) for v in self._rows]
```

(测试写法以实现者实际运行通过为准;`_fetch_distinct_values` 的连接/游标上下文模式与 execute_query 一致即可,上述 mock 结构可调整。)

- [ ] **Step 2: 跑测试确认失败**

Run: search skill 测试命令
Expected: FAIL(`ModuleNotFoundError`/AttributeError——函数不存在)

- [ ] **Step 3: 实现**

在 `rag_pipeline.py` 的 `execute_query` 之后追加:

```python
# ── 空结果证据闸门 ────────────────────────────────────────────
# 执行 0 行 ≠ 无数据: 可能是用户口语化实体词与库值命名差异。
# 闸门: 查 WHERE 文本列的真实取值,与用户问题做 n-gram 重叠判断,
# 有证据才值得 LLM 重试(无证据时零额外 LLM 调用,诚实返回未找到)。

_WHERE_CLAUSE_RE = re.compile(
    r"WHERE\s+(?P<body>[\s\S]*?)(?=GROUP\s+BY|ORDER\s+BY|LIMIT\s|\Z)", re.IGNORECASE)
_TEXT_CMP_RE = re.compile(
    r'(?P<col>(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*)(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*))?)\s*'
    r'(?P<op>=|IN|ILIKE|LIKE)\s*'
    r'(?P<val>\'[^\']*\'|\([^)]*\)|"[^"]*")', re.IGNORECASE)


def _extract_text_where_columns(sql):
    """提取 WHERE 中与字符串字面量比较的列名(排除纯数字/年份字面量)。

    返回去重后的列名列表(去掉 "schema"."col" 限定的 schema 部分与引号)。
    """
    m = _WHERE_CLAUSE_RE.search(sql)
    if not m:
        return []
    cols = []
    for cm in _TEXT_CMP_RE.finditer(m.group("body")):
        val = cm.group("val").strip()
        if not (val.startswith("'") or val.startswith('"')):
            continue  # 数字/标识符比较
        inner = val[1:-1]
        if not inner:
            continue
        if inner.isdigit() or (len(inner) >= 4 and inner[:4].isdigit()):
            continue  # 纯数字 / 年份字符串
        col = cm.group("col").strip().strip('"')
        if "." in col:
            col = col.split(".")[-1].strip('"')
        if col and col not in cols:
            cols.append(col)
    return cols


def _fetch_distinct_values(col, tables, schema, pg_params, limit=50):
    """查某列真实取值: 对 FROM 表清单依次尝试 SELECT DISTINCT,异常跳过。

    返回取值列表(字符串化);列不存在/执行失败返回空列表。
    """
    if not tables or not schema:
        return []
    sql = (f'SELECT DISTINCT "{col}" FROM "{schema}"."{tables[0]}" '
           f'WHERE "{col}" IS NOT NULL LIMIT {limit}')
    try:
        with psycopg.connect(dbname=pg_params["database"], host=pg_params["host"],
                             port=pg_params["port"], user=pg_params["user"],
                             password=pg_params["password"], autocommit=True,
                             connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '10s'")
                cur.execute(sql)
                return [str(r[0]) for r in cur.fetchmany(limit)]
    except Exception:
        return []


_GENERIC_TERMS = ("省", "市", "县", "年", "月")


def _has_entity_overlap(question, values, min_span=3):
    """用户问题与真实取值是否存在实体级重叠(n-gram 双向包含)。

    规则: 取问题所有 ≥min_span 的连续片段(3/4-gram),任一片段是某取值的子串
    且片段不含通用词(省/市/县/年/月)→ 重叠。
    跳过纯数字取值(防 "2025" vs "2026" 的 "202" 误判)。
    """
    spans = {question[i:i + n] for n in (min_span, min_span + 1)
             for i in range(len(question) - n + 1)}
    spans = {s for s in spans
             if not any(g in s for g in _GENERIC_TERMS) and not s.isdigit()}
    for v in values:
        vs = str(v)
        if vs.isdigit():
            continue
        for s in spans:
            if s in vs:
                return True
    return False


def gate_empty_result(sql, question, schema, tables, pg_params):
    """执行返回 0 行后的证据闸门。

    Returns:
        tuple[bool, dict]: (should_retry, evidence)——should_retry=True 表示
        有命名差异证据(问题实体词与库值部分重叠),值得一次 LLM 重试;
        evidence 为 {列名: [真实取值...]} 供重试 prompt 注入。
    """
    evidence = {}
    for col in _extract_text_where_columns(sql):
        values = _fetch_distinct_values(col, tables, schema, pg_params)
        if values:
            evidence[col] = values
    if not evidence:
        return False, {}
    should_retry = any(_has_entity_overlap(question, values)
                       for values in evidence.values())
    return should_retry, evidence
```

注意: `_fetch_distinct_values` 先尝试 `tables[0]`(首个表);列在其它表时返回空 → 闸门判无证据(保守,可后续扩展为逐表尝试)。execute_query 的 import(psycopg/re)在文件头部已存在,确认后复用。

- [ ] **Step 4: 跑测试确认通过**

Run: search skill 测试命令
Expected: 新测试全 PASS,基线 99/3 不变

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py \
        .opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py
git commit -m "$(cat <<'EOF'
feat: 空结果证据闸门(WHERE文本列提取 + DISTINCT真实取值 + n-gram重叠判断)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 5: LLM 重试(证据注入)+ ask_service 接线 + L2 模型配置

**Files:**
- Modify: `.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`(新增 `regenerate_sql_with_values`)
- Modify: `docker/backend/app/ask_service.py`(单数据集 + 多数据集 0 行分支接线)
- Modify: `docker/backend/app/config.py`(L2 配置)
- Test: search skill `tests/test_rag_pipeline.py` + 后端 `tests/test_ask_service.py`

**Interfaces:**
- Consumes: Task 3 的 `SQL_SYSTEM_PROMPT`、Task 4 的 `gate_empty_result`;现有 `validate_select_sql`/`validate_sql_tables`、`execute_query`、`update_task`;`db_utils.call_chat`
- Produces:
  - `regenerate_sql_with_values(question, spec_content, sql, evidence, task_id, llm_cfg, schema=None, tables=None, retry_model=None) -> str | None`
  - `config.py` 新增 `retry_llm_model: str = ""`(env `LLM_RETRY_MODEL`,空 = 同模型)
  - ask_service 单/多数据集 0 行分支接入闸门 + 重试,meta 记录 `sql_retried_empty`

- [ ] **Step 1: 写失败测试**

search skill `tests/test_rag_pipeline.py` 追加:

```python
class TestRegenerateWithValues:
    def test_regenerate_returns_ilike_sql(self, monkeypatch):
        evidence = {"station_name": ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]}
        fake_sql = ("SELECT station_name, import_volume FROM \"s\".t "
                    "WHERE station_name ILIKE '%新天唐山%' OR station_name ILIKE '%唐山曹妃甸%'")
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda **kw: fake_sql)
        out = rag_pipeline.regenerate_sql_with_values(
            "新天唐山接收站进口量", "# spec", "SELECT 1 WHERE station_name = 'x'",
            evidence, "t1", {}, schema="s", tables=["t"])
        assert out is not None
        assert "ILIKE" in out

    def test_regenerate_rejects_invalid_sql(self, monkeypatch):
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat",
                            lambda **kw: "DELETE FROM t")
        out = rag_pipeline.regenerate_sql_with_values(
            "q", "", "SELECT 1", {"c": ["v"]}, "t1", {}, schema="s", tables=["t"])
        assert out is None

    def test_regenerate_prompt_contains_evidence(self, monkeypatch):
        captured = {}
        def fake_chat(**kw):
            captured["messages"] = kw["messages"]
            return "SELECT 1"
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
        rag_pipeline.regenerate_sql_with_values(
            "新天唐山接收站", "", "SELECT 1 WHERE station_name = 'x'",
            {"station_name": ["新天唐山LNG接收站"]}, "t1", {},
            schema="s", tables=["t"])
        user = captured["messages"][-1]["content"]
        assert "新天唐山LNG接收站" in user
        assert "空结果" in user
        assert "原样保留" in user  # 只放宽文本匹配的强约束

    def test_regenerate_uses_retry_model(self, monkeypatch):
        captured = {}
        def fake_chat(**kw):
            captured["model"] = kw.get("model")
            return "SELECT 1"
        monkeypatch.setattr(rag_pipeline.db_utils, "call_chat", fake_chat)
        rag_pipeline.regenerate_sql_with_values(
            "q", "", "SELECT 1", {"c": ["v"]}, "t1", {}, schema="s",
            tables=["t"], retry_model="deepseek-reasoner")
        assert captured["model"] == "deepseek-reasoner"
```

后端 `tests/test_ask_service.py` 追加(复用 `_patch_all` 模式):

```python
def test_run_ask_empty_rows_with_evidence_retries(monkeypatch):
    """0 行 + 闸门有证据 → 重试一次并返回重试结果。"""
    from unittest import mock
    import threading
    from app.task_store import TaskStore
    from app import ask_service

    def fake_gate(sql, question, schema, tables, pg_params):
        return True, {"station_name": ["新天唐山LNG接收站"]}

    fake_sql2 = "SELECT 1 WHERE station_name ILIKE '%新天唐山%'"
    rows2 = [("新天唐山LNG接收站", 22.73)]

    patches = _patch_all(rows=[])  # 首次 0 行
    patches += [
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", return_value=fake_sql2),
        mock.patch("scripts.rag_pipeline.execute_query",
                   side_effect=[(["col1"], []), (["col1"], rows2)]),
    ]
    store = TaskStore("redis://localhost:6379/15")
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        with _patching(patches):
            ask_service.run_ask("task-gate-1", "新天唐山接收站进口量", None, store)
    rec = store.get("task-gate-1")
    assert rec["status"] == "success"
    assert rec["artifacts"]["rows"] == [["新天唐山LNG接收站", 22.73]]
    assert rec["meta"].get("sql_retried_empty") is True


def test_run_ask_empty_rows_no_evidence_no_retry():
    """0 行 + 闸门无证据 → 直接未找到,不调重试。"""
    from unittest import mock
    from contextlib import ExitStack
    from app.task_store import TaskStore
    from app import ask_service

    def fake_gate(sql, question, schema, tables, pg_params):
        return False, {}

    regen = mock.Mock()
    patches = _patch_all(rows=[]) + [
        mock.patch("scripts.rag_pipeline.gate_empty_result", side_effect=fake_gate),
        mock.patch("scripts.rag_pipeline.regenerate_sql_with_values", regen),
    ]
    store = TaskStore("redis://localhost:6379/15")
    with mock.patch.object(store, "_broadcast", lambda rec: None):
        with ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            ask_service.run_ask("task-gate-2", "2025年数据", None, store)
    rec = store.get("task-gate-2")
    assert rec["artifacts"]["answer"].startswith("未找到相关数据")
    regen.assert_not_called()
```

(test_run_ask_* 的现有断言风格照抄: status/artifacts/meta;`_patch_all` 的 patch 展开用 ExitStack,若文件已有配对 helper 则优先复用。)

config 测试:`docker/backend/tests/test_config.py`?检查是否存在——若存在加 `retry_llm_model` 默认空断言;若不存在则跳过(代码审查看)。

- [ ] **Step 2: 跑测试确认失败**

Run: search skill + 后端 ask_service 测试命令
Expected: FAIL(函数不存在 / 0 行分支未接线)

- [ ] **Step 3: 实现**

**rag_pipeline.py** 追加(在 `execute_query` 后):

```python
def regenerate_sql_with_values(question, spec_content, sql, evidence, task_id,
                               llm_cfg, schema=None, tables=None,
                               retry_model=None):
    """空结果证据闸门触发后的 LLM 重试: 注入真实取值,强制只放宽文本匹配。

    返回通过校验的新 SQL;校验失败/LLM 异常返回 None(调用方回退「未找到」)。
    """
    update_task(task_id, stage="generating_sql")
    evidence_lines = []
    for col, values in (evidence or {}).items():
        evidence_lines.append(f"- {col} 的真实取值: {'、'.join(str(v) for v in values)}")
    retry_prompt = (
        f"用户问题：{question}\n\n"
        f"上次生成的 SQL 执行返回空结果：\n{sql}\n\n"
        f"以下字段的真实取值(可能不全)：\n" + "\n".join(evidence_lines) + "\n\n"
        f"请重新生成 SQL：只把文本匹配条件改为 ILIKE 核心关键词模糊匹配"
        f"(参照规则：提取核心关键词、去掉省/市/接收站/LNG 等通用词、"
        f"禁止把完整用户短语塞进 ILIKE)，其余 WHERE 条件必须原样保留，"
        f"禁止删除过滤条件返回全表。只输出 SQL。"
    )
    try:
        sql2 = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SQL_SYSTEM_PROMPT},
                {"role": "user", "content": retry_prompt},
            ],
            url=llm_cfg["url"], model=retry_model or llm_cfg["model"],
            temperature=0.2, max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        ).strip()
    except Exception as exc:
        update_task(task_id, meta__sql_retry_error=str(exc)[:200])
        return None
    if not sql2 or not validate_select_sql(sql2):
        return None
    ok, _ = validate_sql_tables(sql2, tables or [], schema)
    if not ok:
        return None
    return sql2
```

**config.py** 追加(settings 字段 + from_env):

```python
    # ── LLM 重试 ──
    retry_llm_model: str = Field(default="", description="空结果重试使用的模型名（默认同 LLM_MODEL）")
```
from_env 里:`retry_llm_model=_str("LLM_RETRY_MODEL", "")`。

**ask_service.py** 单数据集 0 行分支改为:

```python
            if not rows:
                logger.info("查询 0 行（无数据规则），进入证据闸门判断")
                # 证据闸门: 查 WHERE 文本列真实取值,判断是否命名差异
                should_retry, evidence = rag_pipeline.gate_empty_result(
                    sql, rewritten, schema, all_tables, pg_params)
                if should_retry:
                    sql2 = rag_pipeline.regenerate_sql_with_values(
                        rewritten, spec, sql, evidence, task_id, llm_cfg,
                        schema=schema, tables=all_tables,
                        retry_model=settings.retry_llm_model or None)
                    if sql2:
                        store.update(task_id, meta={"sql_retried_empty": True})
                        columns, rows = rag_pipeline.execute_query(
                            sql2, task_id, pg_params, tables=all_tables,
                            schema=schema, max_rows=settings.max_query_rows)
                        sql = sql2
                        logger.info("空结果重试成功 rows=%s", len(rows))
                if not rows:
                    store.update(task_id, stage="done", status="success",
                                 meta={"no_data": True},
                                 artifacts={"answer": "未找到相关数据：在已入库的数据集中没有检索到与问题匹配的数据。",
                                            "sql": sql, "columns": columns, "rows": [],
                                            "source_excel": best.get("source_excel"),
                                            "topic": best.get("topic"), "dataset_id": schema})
                    return
```

多数据集路径: 每个 schema 的 `execute_query` 后同样插入闸门+重试(将 rows 为空时执行同样的逻辑;失败保持原 all_results 记录)。

- [ ] **Step 4: 跑测试确认通过**

Run: search skill + 后端 ask_service 测试命令
Expected: 新测试全 PASS;既有基线不变(后端 132/2、search skill 99/3)

- [ ] **Step 5: 提交**

```bash
cd /data/excel-smart-qa
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py \
        .opencode/skills/excel-smart-qa-search/tests/test_rag_pipeline.py \
        docker/backend/app/ask_service.py docker/backend/app/config.py \
        docker/backend/tests/test_ask_service.py
git commit -m "$(cat <<'EOF'
feat: 空结果证据闸门接线 + LLM重试(证据注入/强约束) + LLM_RETRY_MODEL 配置

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

---

### Task 6: 过时注释清理 + 全量回归

**Files:**
- Modify: `docker/backend/app/ingest_service.py`(过时注释)
- Modify: `.opencode/skills/excel-smart-qa/scripts/validate_assets.py`(过时注释)

- [ ] **Step 0: 清理枚举上限相关过时注释(无行为改动,单 commit)**

`docker/backend/app/ingest_service.py` 约 794 行:

```python
    enum = field_profile.get("枚举值")
    if not enum:
        return False  # 唯一值 0(全空,已被上面拦截)或 parse 未产出枚举值;parse 已截断到 200,此处为防御性检查
```

(旧注释「>50 唯一值 → parse_excel 不会产出枚举值」已失效: parse 现在截断到 200。)

`.opencode/skills/excel-smart-qa/scripts/validate_assets.py` 约 158 行 docstring「枚举值(≤50 个)」→「枚举值(parse 截断到 MAX_PARSE_ENUM_VALUES)」——若该行存在 `len <= 50` 的自过滤逻辑,保留逻辑只改注释;若逻辑引用了 50 常量,改为 MAX_PARSE_ENUM_VALUES 语义(先读代码再决定,行为尽量不变)。

```bash
cd /data/excel-smart-qa
git add docker/backend/app/ingest_service.py \
        .opencode/skills/excel-smart-qa/scripts/validate_assets.py
git commit -m "$(cat <<'EOF'
chore: 清理枚举值上限变更后的过时注释(50→200)

Co-Authored-By: Claude <noreply@anthropic.com>
EOF
)"
```

- [ ] **Step 1: skill 测试**

Run: excel-smart-qa skill 全量(干净 env,9 个已知基线失败如实记录)+ search skill 全量(3 个已知基线失败)
Expected: 各自仅剩基线失败,无新增

- [ ] **Step 2: 后端全量**

Run: 后端标准命令 `tests/ -q`
Expected: 132 passed / 2 基线失败(ingest keyword 漂移),无新增

- [ ] **Step 3: 前端全量**

Run: `cd /data/excel-smart-qa/docker/frontend && npm test`
Expected: 42/42

- [ ] **Step 4: 汇总**

在完成报告中逐项列出测试结果与基线对照,失败项如实说明。

---

## Self-Review 记录

- **Spec 覆盖**: Part A(parse_excel 上限→Task 1;render 扩展+截断→Task 2)、Part B(prompt 规则→Task 3)、Part D(闸门→Task 4;重试+接线→Task 5;L2 配置→Task 5)、部署说明→Task 6 回归
- **占位符**: 无 TBD;所有步骤含具体代码
- **类型一致性**: `gate_empty_result -> tuple[bool, dict]`、`regenerate_sql_with_values -> str | None`、`_build_enum_map -> tuple[dict, dict]` 在 Task 间引用一致;`MAX_PARSE_ENUM_VALUES`/`MAX_ENUM_VALUES` 命名区分明确
- **已知风险**: Task 2 的 `_build_enum_map` 返回类型变化会波及现有调用/测试(计划已列);Task 4 的 mock 结构以实现者实测为准(已注明可调整)
