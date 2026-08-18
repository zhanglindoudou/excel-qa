# DuSQL 试点测评实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用 DuSQL 公开数据（5 库 ~50 题）对 excel-smart-qa 系统做端到端测评，产出正确率 + 失败环节分布 + 典型案例与修复方向。

**Architecture:** 一个独立评测工具集 `scripts/eval/`：下载 DuSQL 子集 → 库表转多 sheet Excel → 走系统真实 API（ingest/ask）全链路 → gold SQL 在本地 sqlite 执行 → DeepSeek LLM judge 判定 → 环节归因 → 生成 Markdown 报告。评测脚本不侵入系统代码，只通过 HTTP API 与系统交互。

**Tech Stack:** Python 3.10（宿主机）、openpyxl、sqlite3（stdlib）、pytest、requests（若宿主机缺则用 urllib）、DeepSeek API（OpenAI 兼容）。

**Spec:** `docs/superpowers/specs/2026-08-18-dusql-eval-design.md`

## Global Constraints

- 系统 API 基址：`http://172.20.0.30:8000`（qa-backend 容器，宿主机直达；`/api/health` 已验证返回 `{"status":"ok","version":"0.1.0"}`）
- 测评前系统已清空（PG/本地/MinIO/Redis），跑题不得向系统注入历史数据；题与结果不写入系统库
- 跑题一律 `POST /api/ask` **不带 dataset**（测完整 RAG 检索路径）
- LLM 判定用 DeepSeek：`https://api.deepseek.com`，模型 `deepseek-v4-flash`，temperature=0，API key 从 `docker exec qa-backend env | grep LLM_API_KEY` 取得，写入 `scripts/eval/.env`（不入库）
- judge 四分类：`correct` / `partial` / `wrong` / `unclear`；「部分正确」= 结果集为 gold 子集且无错误值
- 环境：宿主机 Python 3.10.14，openpyxl 3.1.5，sqlite3 内置，pytest 9.1.1，`python3` 位于 `/data/tianjin/searchapi/y/bin/python3`
- 下载渠道：OpenI 启智镜像 `https://openi.pcl.ac.cn/xiaoxiong/xiaox202302031742568`（已验证可达 HTTP 200）
- 测评数据文件（`scripts/eval/data/`）不入库（gitignore）
- 所有 commit 用仓库惯例：中文、`feat: ` / `docs: ` 前缀、附 Co-Authored-By

## 文件结构

```
scripts/eval/
  config.py            # 常量：API 基址、LLM 配置、5 库选择清单、路径
  .env                 # LLM_API_KEY（不入库）
  data/.gitkeep        # 下载与中间产物目录（整体 gitignore）
  fetch_dusql.py       # 下载 DuSQL + 探查格式 + 选 5 库导出（CSV + 题目/gold SQL JSON）
  convert_to_excel.py  # 库表 → 多 sheet xlsx（一表一 sheet）
  db_gold.py           # sqlite 装载表数据 + 执行 gold SQL 取结果集
  api_client.py        # ingest/ask API 封装（上传、轮询、超时重试）
  run_eval.py          # 编排：入库 5 库 → 跑题 50 → 汇总 eval_results.json
  judge.py             # LLM 判定 + 环节归因 + 生成 Markdown 报告
  tests/
    test_convert.py    # convert_to_excel 测试
    test_db_gold.py    # db_gold 测试
    test_api_client.py # api_client 测试（mock）
    test_judge.py      # judge 解析与归因测试
  data/                # 下载产物、sqlite、eval_results.json（gitignore）
```

---

### Task 1: 骨架与配置

**Files:**
- Create: `scripts/eval/config.py`
- Create: `scripts/eval/data/.gitkeep`
- Create: `scripts/eval/.gitignore`
- Create: `scripts/eval/.env.example`
- Create: `scripts/eval/__init__.py`

**Interfaces:**
- Produces: `config.BASE_URL = "http://172.20.0.30:8000"`、`config.EVAL_DIR = Path("scripts/eval/data")`、`config.SELECTED_DBS: list[str]`（5 库名，Task 2 探查后回填）、`config.LLM_URL` / `config.LLM_MODEL` / `config.LLM_API_KEY`（从 `.env` 读，缺省为空串）、`config.TASK_TIMEOUT = 300`

- [ ] **Step 1: 创建目录与文件**

```bash
mkdir -p scripts/eval/tests scripts/eval/data
```

`scripts/eval/config.py`:
```python
from pathlib import Path
import os

BASE_URL = os.environ.get("EVAL_BASE_URL", "http://172.20.0.30:8000")
EVAL_DIR = Path(__file__).parent / "data"
TASK_TIMEOUT = 300          # 单题/单库轮询超时（秒）
ASK_RETRIES = 1             # 超时重试次数

# LLM 判定配置（judge 用，与系统同款模型）
LLM_URL = os.environ.get("EVAL_LLM_URL", "https://api.deepseek.com")
LLM_MODEL = os.environ.get("EVAL_LLM_MODEL", "deepseek-v4-flash")

def load_env(path: Path | None = None) -> None:
    """读 .env 到 os.environ（简单 key=value 解析，忽略 # 注释与空行）。"""
    path = path or Path(__file__).parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

load_env()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")

# 选库清单：Task 2 探查 DuSQL 后回填为 5 个库名
SELECTED_DBS: list[str] = []
```

`scripts/eval/.env.example`:
```
# 从 qa-backend 容器获取：docker exec qa-backend env | grep LLM_API_KEY
LLM_API_KEY=
```

`scripts/eval/.gitignore`:
```
.env
data/*
!data/.gitkeep
__pycache__/
```

`scripts/eval/__init__.py`: 空文件。

- [ ] **Step 2: 写测试验证 config**

`scripts/eval/tests/test_config.py`:
```python
from scripts.eval import config

def test_constants():
    assert config.BASE_URL.startswith("http://")
    assert config.TASK_TIMEOUT == 300
    assert config.LLM_MODEL == "deepseek-v4-flash"

def test_load_env(tmp_path):
    (tmp_path / ".env").write_text("LLM_API_KEY=abc123\n# comment\n\nEMPTY=\n")
    config.load_env(tmp_path / ".env")
    assert os.environ.get("LLM_API_KEY") == "abc123"
```

Run: `python3 -m pytest scripts/eval/tests/test_config.py -v`
Expected: PASS

- [ ] **Step 3: 从 backend 取 LLM key 写入 .env**

```bash
docker exec qa-backend env | grep '^LLM_API_KEY=' >> scripts/eval/.env
grep -c '^LLM_API_KEY=' scripts/eval/.env   # 期望输出 1
```

- [ ] **Step 4: Commit**

```bash
git add scripts/eval/
git commit -m "feat: 评测骨架与配置 — API 基址/LLM 配置/.env 加载"
```

---

### Task 2: fetch_dusql — 下载、探查格式、选库导出

**Files:**
- Create: `scripts/eval/fetch_dusql.py`
- Create: `scripts/eval/tests/test_fetch_dusql.py`（对导出产物断言）
- Modify: `scripts/eval/config.py`（回填 `SELECTED_DBS`）

**Interfaces:**
- Consumes: `config.EVAL_DIR`
- Produces:
  - `fetch_dusql.download(url: str, dest_dir: Path) -> Path` — 下载文件，返回本地路径（支持 zip 解包）
  - `fetch_dusql.explore_format(data_dir: Path) -> dict` — 返回 `{"dbs": {库名: {"tables": {表名: 列名列表}, "questions": 题数}}}`（探查结果打印到 stdout 供人工确认）
  - `fetch_dusql.export_subset(data_dir: Path, selected: list[str], out_dir: Path) -> dict` — 导出选定库的 `out_dir/{库名}/tables/{表名}.csv`（utf-8-sig，首行列名）与 `out_dir/{库名}/questions.json`（`[{"question": str, "gold_sql": str}]`），返回每库题数
- `config.SELECTED_DBS` 回填为探查后选定的 5 个库名（2 简单 / 2 中等 / 1 复杂）

- [ ] **Step 1: 探查 OpenI 镜像文件列表**

```bash
curl -sL "https://openi.pcl.ac.cn/xiaoxiong/xiaox202302031742568" | grep -oE 'href="[^"]*download[^"]*"|href="[^"]*\.(zip|tar\.gz|json|csv)[^"]*"' | head -20
```

若页面结构无法直接解析，用 OpenI 的 API 或页面 HTML 中文件链接手工确认下载地址；把实际下载 URL 写入本任务的 Step 2。若镜像文件为「题目 JSON + 表数据分库目录」的标准 DuSQL 布局（库目录含每表 csv），按此布局实现；若为其他格式（如 sqlite 打包），`explore_format` 适配之并记录实际结构。

- [ ] **Step 2: 实现下载与探查**

`scripts/eval/fetch_dusql.py`（要点）:
```python
import json, shutil, urllib.request, zipfile
from pathlib import Path
from scripts.eval import config

DUSQL_URL = "<Step 1 确认的下载地址>"   # 例如 https://openi.pcl.ac.cn/.../DuSQL.zip

def download(url: str, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = url.split("/")[-1].split("?")[0]
    dest = dest_dir / name
    if not dest.exists():
        urllib.request.urlretrieve(url, dest)   # type: ignore
    if dest.suffix == ".zip":
        with zipfile.ZipFile(dest) as z:
            z.extractall(dest_dir / "dusql")
        return dest_dir / "dusql"
    return dest

def explore_format(data_dir: Path) -> dict:
    # 遍历 data_dir 下库目录：每个库目录含 tables/*.csv 与 questions.json（或等价文件）
    # 返回 {"dbs": {库名: {"tables": {表名: [列名...]}, "questions": 题数}}}
    ...

def export_subset(data_dir: Path, selected: list[str], out_dir: Path) -> dict:
    ...
```

`explore_format` 的具体字段名按 Step 1 探查到的真实布局实现；若标准 DuSQL 布局（库目录 + 每表 csv + 题目 json），直接按 `{"dbs": {库名: {"tables": {表名: [列名...]}, "questions": n}}}` 输出。

- [ ] **Step 3: 运行下载与探查，选定 5 库**

```bash
python3 -c "
from scripts.eval import fetch_dusql, config
root = fetch_dusql.download(fetch_dusql.DUSQL_URL, config.EVAL_DIR)
info = fetch_dusql.explore_format(root)
print(json.dumps(info, ensure_ascii=False, indent=1)[:3000])
"
```

人工按复杂度（单表简单聚合 2 库 / 2-3 表 JOIN 2 库 / 多表行列计算 1 库）从输出选定 5 个库名，回填到 `config.SELECTED_DBS`。

- [ ] **Step 4: 写导出测试**

`scripts/eval/tests/test_fetch_dusql.py`:
```python
import json
from scripts.eval import config, fetch_dusql

def test_export_subset_smoke():
    out = config.EVAL_DIR / "subset"
    stats = fetch_dusql.export_subset(config.EVAL_DIR / "dusql", config.SELECTED_DBS, out)
    assert len(stats) == 5                       # 5 个库
    for db, n in stats.items():
        assert n >= 5                            # 每库至少 5 题
        assert (out / db / "questions.json").exists()
        assert len(list((out / db / "tables").glob("*.csv"))) >= 1
```

Run: `python3 -m pytest scripts/eval/tests/test_fetch_dusql.py -v`
Expected: PASS（导出 5 库；断言统计：总题数 ~50、每库题数记录到 `config.EVAL_DIR / "subset" / "stats.json"`）

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/
git commit -m "feat: DuSQL 下载/探查/选库导出 — 5 库子集与题目集"
```

---

### Task 3: convert_to_excel — 库表转多 sheet Excel

**Files:**
- Create: `scripts/eval/convert_to_excel.py`
- Create: `scripts/eval/tests/test_convert.py`

**Interfaces:**
- Consumes: `export_subset` 产物 `data/subset/{库名}/tables/*.csv`、`config.SELECTED_DBS`
- Produces: `convert_to_excel.build_excel(db_name: str, tables_dir: Path, out_path: Path) -> int` — 每库 1 个 xlsx：每张表 1 个 sheet（sheet 名 = 表名，最多 31 字符，超长截断），首行 = 列名（来自 csv 头），后续行 = 数据行；返回写入行数（不含表头）

- [ ] **Step 1: 写失败测试**

`scripts/eval/tests/test_convert.py`:
```python
import csv
import openpyxl
from scripts.eval.convert_to_excel import build_excel

def test_build_excel(tmp_path):
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "orders.csv").write_text("id,amount\n1,100\n2,200\n", encoding="utf-8-sig")
    out = tmp_path / "db.xlsx"
    n = build_excel("orders_db", tdir, out)
    assert n == 2                       # 2 行数据
    wb = openpyxl.load_workbook(out)
    assert "orders" in wb.sheetnames
    rows = list(wb["orders"].iter_rows(values_only=True))
    assert rows[0] == ("id", "amount")
    assert rows[1] == (1, 100)          # 数字保持数字
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest scripts/eval/tests/test_convert.py -v`
Expected: FAIL（ModuleNotFoundError: convert_to_excel）

- [ ] **Step 3: 实现**

`scripts/eval/convert_to_excel.py`:
```python
import csv
from pathlib import Path
import openpyxl

def build_excel(db_name: str, tables_dir: Path, out_path: Path) -> int:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    total = 0
    for csv_path in sorted(tables_dir.glob("*.csv")):
        sheet_name = csv_path.stem[:31]
        ws = wb.create_sheet(sheet_name)
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader)
            ws.append(header)
            for row in reader:
                if not any(row):        # 空行跳过
                    continue
                ws.append([_to_cell(v) for v in row])
                total += 1
    wb.save(out_path)
    return total

def _to_cell(v: str):
    v = v.strip()
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        return v
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest scripts/eval/tests/test_convert.py -v`
Expected: PASS

- [ ] **Step 5: 生成 5 个库的 Excel**

```bash
python3 -c "
from pathlib import Path
from scripts.eval import config, convert_to_excel
for db in config.SELECTED_DBS:
    td = config.EVAL_DIR / 'subset' / db / 'tables'
    out = config.EVAL_DIR / 'excel' / f'{db}.xlsx'
    out.parent.mkdir(parents=True, exist_ok=True)
    n = convert_to_excel.build_excel(db, td, out)
    print(db, n)
"
```

Expected: 5 个 xlsx 生成，每库输出数据行数（合计约 50+ 行）

- [ ] **Step 6: Commit**

```bash
git add scripts/eval/
git commit -m "feat: 库表转多 sheet Excel — 一表一 sheet 适配系统入库"
```

---

### Task 4: db_gold — sqlite 装载与 gold SQL 执行

**Files:**
- Create: `scripts/eval/db_gold.py`
- Create: `scripts/eval/tests/test_db_gold.py`

**Interfaces:**
- Consumes: `export_subset` 产物（csv + questions.json）
- Produces:
  - `db_gold.build_sqlite(db_name: str, tables_dir: Path, db_path: Path) -> None` — 每表建表（列名按 csv 头，全 TEXT 宽松类型）并插入全部行
  - `db_gold.run_gold(db_name: str, gold_sql: str) -> dict | None` — 打开 `EVAL_DIR/gold/{db_name}.db` 执行 gold SQL，返回 `{"columns": [...], "rows": [[...]], "error": null}`；执行失败返回 `{"columns": [], "rows": [], "error": "..."}`；None 表示 sqlite 文件不存在
  - 单条 SQL 超时：`sqlite3` 无超时机制，用 `conn.execute` 前设 `PRAGMA query_only` + 在执行线程包 `threading.Timer(10, ...)` 兜底；实现为 `run_gold` 内部 10s 硬超时（超时记 error="timeout"）

- [ ] **Step 1: 写失败测试**

`scripts/eval/tests/test_db_gold.py`:
```python
import sqlite3
from scripts.eval.db_gold import build_sqlite, run_gold

def test_build_and_query(tmp_path):
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "orders.csv").write_text("id,amount\n1,100\n2,200\n", encoding="utf-8-sig")
    dbp = tmp_path / "orders.db"
    build_sqlite("orders", tdir, dbp)
    res = run_gold("orders", "SELECT SUM(amount) AS total FROM orders")
    assert res["error"] is None
    assert res["rows"] == [[300]]

def test_bad_sql_reports_error(tmp_path):
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "t.csv").write_text("a\n1\n", encoding="utf-8-sig")
    build_sqlite("t", tdir, tmp_path / "t.db")
    res = run_gold("t", "SELECT * FROM missing_table")
    assert res["error"] is not None
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest scripts/eval/tests/test_db_gold.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

`scripts/eval/db_gold.py`:
```python
import csv, sqlite3, threading
from pathlib import Path
from scripts.eval import config

GOLD_DIR = config.EVAL_DIR / "gold"

def build_sqlite(db_name: str, tables_dir: Path, db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        for csv_path in sorted(tables_dir.glob("*.csv")):
            rows = list(csv.reader(csv_path.open(encoding="utf-8-sig", newline="")))
            header = [f'"{h}"' for h in rows[0]]
            conn.execute(f'CREATE TABLE "{csv_path.stem}" ({", ".join(header)})')
            conn.executemany(
                f'INSERT INTO "{csv_path.stem}" VALUES ({", ".join("?" * len(rows[0]))})',
                [tuple(r) for r in rows[1:]],
            )
        conn.commit()
    finally:
        conn.close()

def run_gold(db_name: str, gold_sql: str) -> dict | None:
    db_path = GOLD_DIR / f"{db_name}.db"
    if not db_path.exists():
        return None
    result = {}
    def _run():
        try:
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA query_only=1")
            cur = conn.execute(gold_sql)
            result["columns"] = [d[0] for d in cur.description]
            result["rows"] = [list(r) for r in cur.fetchall()]
            result["error"] = None
            conn.close()
        except Exception as e:
            result.update({"columns": [], "rows": [], "error": str(e)})
    t = threading.Thread(target=_run)
    t.start()
    t.join(10)
    if t.is_alive():
        return {"columns": [], "rows": [], "error": "timeout"}
    return result
```

- [ ] **Step 4: 运行确认通过，并装载 5 库**

```bash
python3 -m pytest scripts/eval/tests/test_db_gold.py -v
python3 -c "
from scripts.eval import config, db_gold
for db in config.SELECTED_DBS:
    td = config.EVAL_DIR / 'subset' / db / 'tables'
    db_gold.build_sqlite(db, td, config.EVAL_DIR / 'gold' / f'{db}.db')
    print(db, 'ok')
"
```

Expected: 测试 PASS；5 个 sqlite 生成

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/
git commit -m "feat: gold sqlite 装载与 gold SQL 执行 — 10s 硬超时"
```

---

### Task 5: api_client — ingest/ask API 封装

**Files:**
- Create: `scripts/eval/api_client.py`
- Create: `scripts/eval/tests/test_api_client.py`

**Interfaces:**
- Consumes: `config.BASE_URL`、`config.TASK_TIMEOUT`、`config.ASK_RETRIES`
- Produces:
  - `api_client.ingest_upload(excel_path: Path, dataset_name: str) -> tuple[bool, dict]` — multipart 上传，返回 `(ok, task_info)`；`task_info` 含 `task_id/dataset_id/stage/status/error/meta`
  - `api_client.ask_question(query: str) -> tuple[bool, dict]` — 提交问答（不带 dataset），轮询至终态（超时按 `TASK_TIMEOUT` 重试 `ASK_RETRIES` 次），返回 `(ok, task_info)`；`task_info` 含 `artifacts{answer,sql,columns,rows,...}/meta`
  - `api_client.wait_task(task_id: str, kind: str, timeout: int = 300) -> dict` — 轮询 `GET /api/{kind}/{task_id}` 每 3s 一次，至 `status in (done, error, failed)` 或超时抛 `TimeoutError`
  - `api_client.health() -> bool`

- [ ] **Step 1: 写失败测试（mock HTTP）**

`scripts/eval/tests/test_api_client.py`:
```python
from scripts.eval import api_client

class FakeResp:
    def __init__(self, status, payload): self.status_code = status; self._payload = payload
    def json(self): return self._payload

def test_wait_task_timeout(monkeypatch):
    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "x", "status": "running"})
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    try:
        api_client.wait_task("x", "ask", timeout=6)   # 3s 间隔 ×2 次后超时
        assert False, "should timeout"
    except TimeoutError:
        pass

def test_ask_question_success(monkeypatch):
    calls = {"n": 0}
    def fake_post(url, json=None):
        calls["n"] += 1
        return FakeResp(200, {"task_id": "t1"})
    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "done",
                              "artifacts": {"answer": "300"}, "meta": {}})
    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ask_question("总和是多少")
    assert ok and info["artifacts"]["answer"] == "300"
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest scripts/eval/tests/test_api_client.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

`scripts/eval/api_client.py`:
```python
import time
from pathlib import Path
import requests
from scripts.eval import config

TERMINAL = {"done", "error", "failed"}

def _get(url: str, **kw) -> dict:
    r = requests.get(url, timeout=10, **kw)
    r.raise_for_status()
    return r.json()

def _post(url: str, **kw) -> dict:
    r = requests.post(url, timeout=30, **kw)
    r.raise_for_status()
    return r.json()

def health() -> bool:
    try:
        return _get(f"{config.BASE_URL}/api/health").get("status") == "ok"
    except Exception:
        return False

def wait_task(task_id: str, kind: str, timeout: int = config.TASK_TIMEOUT) -> dict:
    """轮询 GET /api/{kind}/{task_id}，终态返回任务记录，超时抛 TimeoutError。"""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        info = _get(f"{config.BASE_URL}/api/{kind}/{task_id}")
        if info.get("status") in TERMINAL:
            return info
        time.sleep(3)
    raise TimeoutError(f"{kind} task {task_id} timeout after {timeout}s")

def ingest_upload(excel_path: Path, dataset_name: str) -> tuple[bool, dict]:
    try:
        with excel_path.open("rb") as f:
            r = requests.post(f"{config.BASE_URL}/api/ingest", timeout=60,
                              files={"file": (excel_path.name, f)},
                              data={"dataset": dataset_name})
            r.raise_for_status()
            tid = r.json()["task_id"]
        info = wait_task(tid, "ingest")
        return info.get("status") == "done", info
    except Exception as e:
        return False, {"error": str(e)}

def ask_question(query: str) -> tuple[bool, dict]:
    last = {}
    for _ in range(config.ASK_RETRIES + 1):
        try:
            tid = _post(f"{config.BASE_URL}/api/ask", json={"query": query})["task_id"]
            last = wait_task(tid, "ask")
            return True, last
        except (TimeoutError, requests.RequestException) as e:
            last = {"error": str(e)}
    return False, last
```

- [ ] **Step 4: 运行确认通过 + 真实冒烟**

```bash
python3 -m pytest scripts/eval/tests/test_api_client.py -v
python3 -c "
from scripts.eval import api_client
print('health:', api_client.health())
"
```

Expected: 测试 PASS；`health: True`（连真实系统）

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/
git commit -m "feat: ingest/ask API 客户端 — 上传/轮询/超时重试"
```

---

### Task 6: run_eval — 编排（入库 5 库 → 跑题 → 汇总）

**Files:**
- Create: `scripts/eval/run_eval.py`

**Interfaces:**
- Consumes: `config.SELECTED_DBS`、`convert_to_excel` 产物、`api_client`、`fetch_dusql.export_subset` 产物（questions.json）
- Produces:
  - `run_eval.main() -> dict` — 流程：
    1. 每库：`api_client.ingest_upload(excel, 数据集名)`（数据集名 = 库名，需匹配 `^[\w一-鿿-]+$`；若库名含非法字符，清洗：去空格/括号，保留下划线）
    2. 入库成功后读 `questions.json`，逐题 `api_client.ask_question`；入库失败记 `{"ingest_failed": true}` 不跑题
    3. 汇总写 `config.EVAL_DIR / "eval_results.json"`：
       ```json
       [{"db": "库名", "dataset_id": "…", "ingest": {"ok": true, "meta": {}},
         "questions": [{"question": "…", "gold_sql": "…",
                        "ask": {"ok": true, "artifacts": {…}, "meta": {…}, "error": null}}]}]
       ```
  - 断点续跑：`eval_results.json` 已存在时跳过已完成库（幂等）

- [ ] **Step 1: 实现**

`scripts/eval/run_eval.py`:
```python
import json, re
from pathlib import Path
from scripts.eval import config, api_client, convert_to_excel

def _safe_name(db: str) -> str:
    name = re.sub(r"[\s（）()/\\]", "_", db)
    return name if name else "dataset"

def _run_one(db: str, excel: Path) -> dict:
    ok, info = api_client.ingest_upload(excel, _safe_name(db))
    if not ok:
        return {"ok": False, "info": info}
    qs = json.loads((config.EVAL_DIR / "subset" / db / "questions.json").read_text())
    items = []
    for q in qs:
        aok, ainfo = api_client.ask_question(q["question"])
        items.append({"question": q["question"], "gold_sql": q["gold_sql"],
                      "ask": {"ok": aok, "info": ainfo}})
    return {"ok": True, "info": info, "questions": items}

def main() -> dict:
    out_path = config.EVAL_DIR / "eval_results.json"
    results = json.loads(out_path.read_text()) if out_path.exists() else []
    done = {r["db"] for r in results}
    for db in config.SELECTED_DBS:
        if db in done:
            continue
        excel = config.EVAL_DIR / "excel" / f"{db}.xlsx"
        entry = {"db": db}
        if not excel.exists():
            entry["error"] = "excel 缺失"
        else:
            entry.update(_run_one(db, excel))
        results.append(entry)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    return results

if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=1)[:2000])
```

- [ ] **Step 2: 冒烟测试（1 库 1 题，验证全链路连通）**

```bash
python3 -c "
import json
from scripts.eval import config, run_eval
from scripts.eval import api_client
assert api_client.health(), '系统不可达'
# 临时只跑第一库第一题验证链路
results = run_eval.main()
print('总库数:', len(results))
first = results[0]
print('第一库 ok:', first.get('ok'), '题数:', len(first.get('questions', [])))
"
```

若 `SELECTED_DBS` 全部跑完耗时过长（5 库入库 × 5-15 分钟），本冒烟先手工把 `config.SELECTED_DBS` 临时缩为前 1 库验证链路，验证后恢复 5 库再跑全量。全量跑约 2-4 小时，用 `nohup` 后台执行并轮询日志：

```bash
nohup python3 -m scripts.eval.run_eval > scripts/eval/data/run.log 2>&1 &
```

Expected: 第一库入库成功、题收集完整（`ok: true`、题数与 questions.json 一致）

- [ ] **Step 3: 全量跑完验证**

```bash
python3 -c "
import json
from scripts.eval import config
r = json.loads((config.EVAL_DIR / 'eval_results.json').read_text())
print('库数:', len(r))
print('入库成功:', sum(1 for x in r if x.get('ok')))
print('题数:', sum(len(x.get('questions', [])) for x in r))
"
```

Expected: 5 库、入库成功 ≥4（允许 1 库失败但记录在案）、题数 ~50

- [ ] **Step 4: Commit**

```bash
git add scripts/eval/
git commit -m "feat: 测评编排 — 入库 5 库跑题汇总，断点续跑"
```

---

### Task 7: judge — LLM 判定 + 环节归因 + 报告

**Files:**
- Create: `scripts/eval/judge.py`
- Create: `scripts/eval/tests/test_judge.py`

**Interfaces:**
- Consumes: `eval_results.json`、`db_gold.run_gold`、`config.LLM_*`
- Produces:
  - `judge.judge_one(question: str, gold_res: dict, sys_sql: str | None, sys_res: dict, sys_answer: str | None) -> tuple[str, str]` — 返回 `(verdict, reason)`，verdict ∈ `correct/partial/wrong/unclear`
  - `judge.llm_chat(system: str, user: str) -> str` — DeepSeek chat 调用（temperature=0，OpenAI 兼容 `/v1/chat/completions`），失败抛 `RuntimeError`
  - `judge.attribute_failure(q: dict) -> str` — 按归因优先级返回环节名（入库失败/检索失败/SQL 生成失败/空结果闸门/结果错误/总结问题/超时/未失败）
  - `judge.run(results: list[dict]) -> dict` — 全量判定 + 归因 + 汇总统计，返回 `{"accuracy": float, "by_stage": {环节: 失败数}, "items": [每题的判定/归因/理由]}`，并写报告 Markdown 到 `docs/superpowers/reports/2026-08-18-dusql-eval.md`
- 归因优先级（只对失败题）：入库失败 > 检索失败（`meta.error` 含「无相关命中」且无 SQL）> SQL 生成失败（`sql_semantic_warning` 或 `sql_retried_error` 且无结果）> 空结果闸门（`no_data` / `sql_retried_empty`）> 结果错误（judge wrong/partial）> 总结问题（`answer_ok=false`）> 超时（ask 超时）

- [ ] **Step 1: 写失败测试**

`scripts/eval/tests/test_judge.py`:
```python
from scripts.eval.judge import attribute_failure

def test_attribute_priority():
    # 检索失败优先于结果错误
    q = {"ask": {"info": {"meta": {"error": "无相关命中"}, "artifacts": {"sql": None}}},
         "verdict": "wrong"}
    assert attribute_failure(q) == "检索失败"

def test_attribute_no_data():
    q = {"ask": {"info": {"artifacts": {"sql": "SELECT 1"},
                           "meta": {"no_data": True, "sql_retried_empty": True}}}}
    assert attribute_failure(q) == "空结果闸门"

def test_attribute_correct():
    q = {"verdict": "correct"}
    assert attribute_failure(q) == "未失败"
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest scripts/eval/tests/test_judge.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 judge 核心**

`scripts/eval/judge.py`（要点）:
```python
import json, urllib.request
from scripts.eval import config, db_gold

JUDGE_SYSTEM = (
    "你是严格的中文数据比对裁判。用户会给你：问题、金标SQL与结果、系统SQL与结果、系统回答。"
    "先逐条比对两个结果集的数字与集合（顺序无关），再检查系统回答表述与数字是否与结果集一致。"
    "判定四分类：correct=结果集语义等价；partial=结果集为金标子集且无错误值（如只答了一部分维度）；"
    "wrong=结果集实质不符；unclear=无法判定。只输出 JSON：{\"verdict\": \"correct|partial|wrong|unclear\", \"reason\": \"一句话理由\"}。"
)

def llm_chat(system: str, user: str) -> str:
    body = json.dumps({
        "model": config.LLM_MODEL,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }).encode()
    req = urllib.request.Request(
        f"{config.LLM_URL}/v1/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {config.LLM_API_KEY}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"]["content"]

def judge_one(question: str, gold_res: dict, sys_sql, sys_res: dict, sys_answer) -> tuple[str, str]:
    user = json.dumps({
        "question": question,
        "gold_sql_result": gold_res,
        "system_sql": sys_sql,
        "system_sql_result": sys_res,
        "system_answer": sys_answer,
    }, ensure_ascii=False)
    raw = llm_chat(JUDGE_SYSTEM, user)
    try:
        obj = json.loads(raw)
        v = obj.get("verdict", "unclear")
        return (v if v in ("correct", "partial", "wrong", "unclear") else "unclear",
                str(obj.get("reason", "")))
    except json.JSONDecodeError:
        return "unclear", raw[:200]
```

`attribute_failure(q)` 按 Interfaces 中优先级实现（检查 `q["ask"]["info"]` 的 meta/artifacts 与 `q["verdict"]`）。

`run(results)`：
1. 对每题：gold SQL 用 `db_gold.run_gold(db, gold_sql)` 执行（error 非空 → 该题记 `gold_error`，跳过判定，不计分母）；系统 SQL 用 `db_gold` 无法执行（在系统 PG）——改为：若 `artifacts.sql` 存在，通过 `api_client._post(f"{BASE_URL}/api/datasets/...` 无执行接口，故**不执行系统 SQL**，judge 输入用系统 `artifacts.rows/columns` 直接作为系统结果集（系统已执行过），并附 `artifacts.sql`
2. judge 判定 → 附到每题 → 归因 → 统计
3. 生成报告 Markdown（总览表 + 每题明细表 + 典型案例分组），写 `docs/superpowers/reports/2026-08-18-dusql-eval.md`

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest scripts/eval/tests/test_judge.py -v`
Expected: PASS

- [ ] **Step 5: 全量判定与报告生成**

```bash
python3 -c "
import json
from scripts.eval import config, judge
results = json.loads((config.EVAL_DIR / 'eval_results.json').read_text())
stats = judge.run(results)
print(json.dumps(stats, ensure_ascii=False, indent=1))
"
```

Expected: 输出 `accuracy`、`by_stage` 分布、报告文件生成

- [ ] **Step 6: Commit**

```bash
git add scripts/eval/ docs/superpowers/reports/2026-08-18-dusql-eval.md
git commit -m "feat: LLM 判定 + 环节归因 + 测评报告生成"
```

---

### Task 8: 结果分析与收尾

**Files:**
- Modify: `docs/superpowers/reports/2026-08-18-dusql-eval.md`（补分析与修复方向）
- Create: `scripts/eval/README.md`

- [ ] **Step 1: 抽查判定质量**

对「unclear」与「partial」题人工抽查 ≤10 题（读 eval_results.json 的 SQL 与结果对照），修正明显误判的 verdict（直接改 json 后重跑 judge.run 的统计与报告）。

- [ ] **Step 2: 分析失败环节**

按 `by_stage` 排序，对每个失败环节选 2-3 个典型案例（每题给：问题、系统 SQL、gold SQL、差异点、meta 标记），写「根因 + 修复方向」：
- 检索失败 → 检查 chunk/embedding/阈值（`retrieve_top5` 0.45）
- SQL 生成失败 → 说明书字段映射、prompt 约束
- 空结果闸门 → 实体匹配策略
- 结果错误 → SQL 口径/聚合逻辑
- 总结问题 → SUMMARY prompt

写入报告的「失败环节分析与修复方向」章节。

- [ ] **Step 3: 写 README**

`scripts/eval/README.md`: 用途、前置（系统在跑、.env 配 LLM_API_KEY）、三步用法（fetch/convert+gold → run_eval → judge）、产物说明、成本量级。

- [ ] **Step 4: 最终验证**

```bash
python3 -m pytest scripts/eval/tests/ -v        # 全绿
git status                                       # 无未跟踪数据文件（data/ 已 ignore）
```

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/reports/2026-08-18-dusql-eval.md scripts/eval/README.md
git commit -m "docs: DuSQL 测评报告 — 正确率/环节分布/典型案例与修复方向"
```
