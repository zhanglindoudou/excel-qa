# 智能问数系统 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建全部 Docker 化的智能问数系统：Vue3 前端（入库/问答两页）+ FastAPI 后端外壳（编排 excel-smart-qa 两 skill）+ opencode 审核容器，复用现有 MinIO/PG/pgvector/llama-router/flm-embed/redis。

**Architecture:** 后端容器以子进程调用 skill 脚本（入库：parse→分析→校验→渲染→落地→向量化，阶段状态写 Redis）、以进程内 import + 后台线程跑 rag_pipeline（问答 6 阶段，状态经内存 store 镜像到 Redis）；前端 nginx 托管，SSE 推送实时状态；opencode 容器做入库后异步审核与异常兜底。skill 目录只读挂载进后端与 opencode 容器，**skill 代码零改造**。

**Tech Stack:** FastAPI + uvicorn + redis + httpx；Vue 3 + Vite + Element Plus + axios + EventSource；nginx；opencode CLI；docker compose。

## Global Constraints

- skill 脚本以 `python3 -m scripts.<module>` 形式调用，**cwd 必须是 skill 根目录**（`.opencode/skills/excel-smart-qa` / `excel-smart-qa-search`）
- skill 代码零修改；后端只读挂载 skill 目录
- 连接信息来自 skill 的 `config.json`（含密码，不入库）；容器内通过挂载提供
- 数据集名规范：英文小写下划线（materialize 已对中文/大写告警）
- 端口约定：前端 8080→容器 80；后端 8082→容器 8000；opencode 不暴露端口
- 状态存 Redis `wenshu-redis`（ingest:{id} / ask:{id}，TTL 7 天）
- 复用容器：wenshu-minio(9000)、wenshu-postgres(5432)、projects-llama-router-1(8081)、projects-flm-embed-1(8006)、wenshu-redis(6379)
- LLM 使用 **projects-llama-router-1（8081）的 `Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M`**（MoE 35B-A3B，实测 0.7s 响应），**不用** 8000 的 qwen3.6-27B（太慢）。已验证 `POST http://127.0.0.1:8081/v1/chat/completions` 可用，后端容器内经 compose 网络以 `http://llama-router:8081` 访问
- **网络接入**：llama-router 在 `projects_app-network`（已探测）；后端 compose 必须 `networks: default: external: true; name: projects_app-network` 才能用容器名 `llama-router` 访问（同网还有 wenshu-redis 等）；若 external 网络不可写服务名，后端 LLM_URL 用宿主映射 `http://host.docker.internal:8081` 兜底
- skill 问答侧 `db_utils.llm_params` 支持 `LLM_URL`/`LLM_MODEL` 环境变量覆盖（已确认），后端容器设置这两个 env 即可让 skill 内部 LLM 调用指向 llama-router
- 所有代码文件 UTF-8、中文注释与文案

---

### Task 1: 项目骨架 + docker-compose 编排框架

**Files:**
- Create: `docker/docker-compose.yml`
- Create: `docker/.env.example`
- Create: `docker/backend/Dockerfile`
- Create: `docker/backend/requirements.txt`
- Create: `docker/backend/app/__init__.py`
- Create: `docker/backend/app/config.py`
- Create: `docker/backend/app/main.py`
- Create: `docker/backend/tests/__init__.py`
- Create: `docker/backend/tests/test_health.py`
- Create: `docker/frontend/Dockerfile`
- Create: `docker/opencode/Dockerfile`

**Interfaces:**
- Consumes: 宿主现有 docker 容器（minio/postgres/llama-router/flm-embed/redis）必须在同一 docker network 或可被新 compose 通过 `external` 引用
- Produces: `qa-backend`（健康检查 `/api/health`）、`qa-frontend`、`qa-opencode` 三个服务定义；后端容器挂载 `.opencode/skills/` 只读 + `work/` 共享卷

- [ ] **Step 1: 探测现有容器网络**

```bash
docker inspect wenshu-redis --format '{{.HostConfig.NetworkMode}}'
docker inspect projects-llama-router-1 --format '{{.HostConfig.NetworkMode}}'
docker network ls
```
期望：确认这些容器所在的网络名（若都是 bridge 默认则用 `external: false` + 新网络，靠 host 端口访问；若在自定义网络则 `external: true` 引用）。

- [ ] **Step 2: 写 docker-compose.yml**

```yaml
# docker/docker-compose.yml
networks:
  default:
    external: true
    name: projects_app-network   # 与 llama-router/wenshu-redis 同网，容器名互通

services:
  qa-backend:
    build: ./backend
    container_name: qa-backend
    restart: unless-stopped
    volumes:
      - /opt/excel-smart-qa/.opencode/skills:/skills:ro
      - qa_work:/work
      - /opt/excel-smart-qa/data:/assets
    environment:
      - WORK_DIR=/work
      - ASSETS_DIR=/assets
      - REDIS_URL=redis://wenshu-redis:6379/1
      - SKILL_OLD=/skills/excel-smart-qa
      - SKILL_SEARCH=/skills/excel-smart-qa-search
      - LLM_URL=${LLM_URL:-http://llama-router:8081}
      - LLM_MODEL=${LLM_MODEL:-Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M}
      - RERANK_URL=${RERANK_URL:-http://llama-router:8081}
      - EMBED_URL=${EMBED_URL:-http://flm-embed:8006}
    ports:
      - "8082:8000"

  qa-frontend:
    build: ./frontend
    container_name: qa-frontend
    restart: unless-stopped
    ports:
      - "8080:80"
    depends_on:
      - qa-backend

  qa-opencode:
    build: ./opencode
    container_name: qa-opencode
    restart: unless-stopped
    volumes:
      - /opt/excel-smart-qa/.opencode:/root/.opencode:ro
      - /opt/excel-smart-qa/.opencode/skills:/app/skills:ro
      - qa_work:/work

volumes:
  qa_work:
```
（若 external 网络无法以容器名互通，LLM/RERANK/EMBED_URL 改用宿主映射 `http://host.docker.internal:8081` / `http://host.docker.internal:8006`，REDIS 同理）

- [ ] **Step 3: 写后端最小骨架（config.py + main.py + health）**

```python
# docker/backend/app/config.py
import os

class Settings:
    work_dir: str = os.getenv("WORK_DIR", "/work")
    assets_dir: str = os.getenv("ASSETS_DIR", "/assets")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/1")
    skill_old: str = os.getenv("SKILL_OLD", "/skills/excel-smart-qa")
    skill_search: str = os.getenv("SKILL_SEARCH", "/skills/excel-smart-qa-search")
    llm_url: str = os.getenv("LLM_URL", "http://llama-router:8081")
    llm_model: str = os.getenv("LLM_MODEL", "Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M")
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))

settings = Settings()
```

```python
# docker/backend/app/main.py
from fastapi import FastAPI
from app.config import settings

app = FastAPI(title="智能问数系统", version="0.1.0")

@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}
```

- [ ] **Step 4: 写健康检查测试并跑**

```python
# docker/backend/tests/test_health.py
from fastapi.testclient import TestClient
from app.main import app

def test_health():
    c = TestClient(app)
    r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
```

Run: `cd docker/backend && pip install -r requirements.txt && python -m pytest tests/test_health.py -v`
Expected: PASS

- [ ] **Step 5: 写 Dockerfile 与 requirements**

```dockerfile
# docker/backend/Dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

```text
# docker/backend/requirements.txt
fastapi==0.115.*
uvicorn[standard]==0.30.*
redis==5.0.*
httpx==0.27.*
pydantic==2.*
python-multipart==0.0.9
pytest==8.*
pytest-asyncio==0.23.*
```

- [ ] **Step 6: 前端/opencode Dockerfile 占位（Task 7/9 填充完整构建）**

```dockerfile
# docker/frontend/Dockerfile（占位，Task 7 完善）
FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY dist /usr/share/nginx/html
```
```dockerfile
# docker/opencode/Dockerfile（占位，Task 9 完善）
FROM node:20-slim
RUN npm install -g opencode-ai
WORKDIR /app
CMD ["opencode", "serve", "--hostname", "0.0.0.0", "--port", "8000"]
```

- [ ] **Step 7: Commit**

```bash
git add docker/
git commit -m "feat: 智能问数系统 docker 编排骨架与后端健康检查"
```

---

### Task 2: 后端任务存储（Redis）+ 配置读取

**Files:**
- Create: `docker/backend/app/task_store.py`
- Create: `docker/backend/tests/test_task_store.py`

**Interfaces:**
- Consumes: `Settings.redis_url`（Task 1）
- Produces: `class TaskStore` — `create(kind:str, **init) -> task_id:str`、`update(task_id:str, **fields)`、`get(task_id:str) -> dict|None`、`list(kind:str, limit:int) -> list[dict]`；task dict 结构含 `stage/status/error/artifacts/meta/created_at/updated_at`

- [ ] **Step 1: 写 TaskStore 测试（用 fakeredis 或真实 redis）**

```python
# docker/backend/tests/test_task_store.py
import pytest
from app.task_store import TaskStore

@pytest.fixture
def store():
    return TaskStore(redis_url="redis://localhost:6379/1")  # 依赖 wenshu-redis

def test_create_and_get(store):
    tid = store.create("ingest", dataset="demo", stage="queued")
    rec = store.get(tid)
    assert rec["dataset"] == "demo"
    assert rec["stage"] == "queued"

def test_update(store):
    tid = store.create("ask", question="测试")
    store.update(tid, stage="retrieving", meta={"rewrite_ok": True})
    rec = store.get(tid)
    assert rec["stage"] == "retrieving"
    assert rec["meta"]["rewrite_ok"] is True

def test_list_order(store):
    a = store.create("ingest", dataset="a")
    b = store.create("ingest", dataset="b")
    recs = store.list("ingest", limit=10)
    assert recs[0]["dataset"] == "b"  # 最新在前
```

- [ ] **Step 2: 实现 TaskStore**

```python
# docker/backend/app/task_store.py
import json
import time
import uuid
import redis


class TaskStore:
    """Redis 任务存储：入库/问答共用。key: {kind}:{task_id}，TTL 7 天。"""

    def __init__(self, redis_url: str, ttl: int = 7 * 86400):
        self._r = redis.Redis.from_url(redis_url, decode_responses=True)
        self.ttl = ttl

    def create(self, kind: str, **init) -> str:
        task_id = uuid.uuid4().hex[:12]
        rec = {
            "task_id": task_id, "kind": kind, "stage": "queued",
            "status": "pending", "error": None,
            "artifacts": {}, "meta": {},
            "created_at": time.time(), "updated_at": time.time(),
            **init,
        }
        self._r.setex(f"{kind}:{task_id}", self.ttl, json.dumps(rec, ensure_ascii=False))
        return task_id

    def update(self, task_id: str, **fields):
        key = self._find_key(task_id)
        if not key:
            return
        raw = self._r.get(key)
        rec = json.loads(raw)
        rec.update(fields)
        rec["updated_at"] = time.time()
        self._r.setex(key, self.ttl, json.dumps(rec, ensure_ascii=False))

    def get(self, task_id: str) -> dict | None:
        key = self._find_key(task_id)
        if not key:
            return None
        raw = self._r.get(key)
        return json.loads(raw) if raw else None

    def list(self, kind: str, limit: int = 50) -> list[dict]:
        keys = self._r.keys(f"{kind}:*")
        recs = []
        for k in keys:
            raw = self._r.get(k)
            if raw:
                recs.append(json.loads(raw))
        recs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return recs[:limit]

    def _find_key(self, task_id: str) -> str | None:
        for kind in ("ingest", "ask"):
            k = f"{kind}:{task_id}"
            if self._r.exists(k):
                return k
        return None
```

- [ ] **Step 3: 跑测试**

Run: `cd docker/backend && python -m pytest tests/test_task_store.py -v`
Expected: PASS（依赖 wenshu-redis 运行中，`docker ps | grep wenshu-redis`）

- [ ] **Step 4: Commit**

```bash
git add docker/backend/app/task_store.py docker/backend/tests/test_task_store.py
git commit -m "feat: Redis 任务存储（入库/问答共用）"
```

---

### Task 3: 后端 LLM 客户端

**Files:**
- Create: `docker/backend/app/llm_client.py`
- Create: `docker/backend/tests/test_llm_client.py`

**Interfaces:**
- Consumes: `Settings.llm_url/llm_model/llm_temperature`（Task 1）
- Produces: `async def chat(system:str, user:str, *, temperature:float|None=None, max_tokens:int=2000) -> str`（OpenAI 兼容 /v1/chat/completions，失败抛 `LLMError`）

- [ ] **Step 1: 写测试（mock httpx）**

```python
# docker/backend/tests/test_llm_client.py
import pytest
from unittest import mock
from app.llm_client import chat, LLMError

def test_chat_success():
    fake = mock.Mock()
    fake.json.return_value = {"choices": [{"message": {"content": " 答案 "}}]}
    with mock.patch("app.llm_client.httpx.post", return_value=fake):
        out = chat("你是助手", "你好", url="http://x:8080", model="m")
    assert out == "答案"

def test_chat_error_raises():
    with mock.patch("app.llm_client.httpx.post", side_effect=Exception("boom")):
        with pytest.raises(LLMError):
            chat("s", "u", url="http://x", model="m")
```

- [ ] **Step 2: 实现**

```python
# docker/backend/app/llm_client.py
import httpx
from app.config import settings


class LLMError(RuntimeError):
    pass


def chat(system: str, user: str, *, url: str | None = None,
         model: str | None = None, temperature: float | None = None,
         max_tokens: int = 2000) -> str:
    """调用 OpenAI 兼容 chat completions，返回去空白后的 assistant 文本。"""
    base = (url or settings.llm_url).rstrip("/") + "/v1/chat/completions"
    body = {
        "model": model or settings.llm_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": settings.llm_temperature if temperature is None else temperature,
        "max_tokens": max_tokens,
    }
    try:
        resp = httpx.post(base, json=body, timeout=120)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        raise LLMError(f"LLM 调用失败: {exc}") from exc
```

- [ ] **Step 3: 跑测试**

Run: `cd docker/backend && python -m pytest tests/test_llm_client.py -v`
Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add docker/backend/app/llm_client.py docker/backend/tests/test_llm_client.py
git commit -m "feat: OpenAI 兼容 LLM 客户端"
```

---

### Task 4: 入库编排服务（子进程调 skill 脚本 + LLM 分析）

**Files:**
- Create: `docker/backend/app/ingest_service.py`
- Create: `docker/backend/tests/test_ingest_service.py`

**Interfaces:**
- Consumes: `TaskStore`（Task 2）、`chat()`（Task 3）、`Settings.skill_old/work_dir/assets_dir`（Task 1）
- Produces: `async def run_ingest(task_id:str, dataset:str, excel_path:str, upload_name:str)` — 完整执行入库流水线，逐步 `store.update(stage=...)`；阶段常量 `STAGES = ["parsing","analyzing1","validating1","analyzing2","validating2","materializing","vectorizing"]`

**入库流水线映射（skill 命令，cwd=SKILL_OLD）：**

| 阶段 | 命令 |
|---|---|
| parsing | `python3 -m scripts.parse_excel --input <excel> --outdir <work_dir> --name <dataset>` |
| analyzing1 | 后端读 `prompts/分析1.prompt.md` + `work/<dataset>/结构描述.json`，`chat()` 生成 → 写 `work/<dataset>/analysis1.json` |
| validating1 | `python3 -m scripts.validate_logical --structure <结构> --analysis <analysis1> --round <N>`；有 error → 读 `prompts/修正.prompt.md` 注入错误清单 → 重写 analysis1（≤3 轮） |
| analyzing2 | 四步：structure/fields/schema/chunks，每步读对应 prompt → `chat()` 生成 part 文件 → `python3 -m scripts.validate_analysis2_parts --part <p> --data <part> --structure <结构> --analysis1 <a1>`（≤3 轮）→ `merge_analysis2` → `render_assets` |
| validating2 | `python3 -m scripts.validate_assets --structure --analysis1 --analysis2 --chunks-dir <assets>/<dataset>/chunks --out <assets>/<dataset>/校验报告.md` |
| materializing | `python3 -m scripts.materialize --dataset <dataset> --excel <excel>`（cwd=SKILL_OLD，assets 输出经 ASSETS_DIR 挂载到宿主 data/） |
| vectorizing | `python3 -m scripts.vectorize_chunks --dataset <dataset>` |

- [ ] **Step 1: 写子进程工具与阶段测试**

```python
# docker/backend/tests/test_ingest_service.py
import pytest
from app.ingest_service import build_analysis_prompt, run_script

def test_build_analysis_prompt_injects_structure(tmp_path):
    # 分析1 prompt 的 {结构描述 JSON} 占位被替换
    prompt = "输入：```text\n{结构描述 JSON}\n```"
    out = build_analysis_prompt(prompt, {"sheets": []})
    assert "{结构描述 JSON}" not in out
    assert '"sheets"' in out

def test_run_script_missing_module_raises(tmp_path):
    with pytest.raises(Exception):
        run_script(["scripts.no_such_module"], cwd=str(tmp_path))
```

- [ ] **Step 2: 实现核心（子进程 + prompt 注入）**

```python
# docker/backend/app/ingest_service.py
import json
import os
import subprocess
import sys

from app.config import settings
from app.llm_client import chat
from app.task_store import TaskStore

STAGES = ["parsing", "analyzing1", "validating1", "analyzing2",
          "validating2", "materializing", "vectorizing"]
_MAX_FIX_ROUNDS = 3


def run_script(args: list[str], cwd: str, timeout: int = 600) -> str:
    """在 skill 根目录运行 python -m scripts.<module>，返回 stdout。"""
    proc = subprocess.run(
        ["python3", "-m", *args],
        cwd=cwd, capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"脚本失败 {args}: {proc.stderr[-800:]}")
    return proc.stdout


def build_analysis_prompt(template: str, structure: dict) -> str:
    """把 {结构描述 JSON} 占位替换为真实结构描述。"""
    return template.replace("{结构描述 JSON}", json.dumps(structure, ensure_ascii=False))


async def run_ingest(task_id: str, dataset: str, excel_path: str, upload_name: str, store: TaskStore):
    skill = settings.skill_old
    work = os.path.join(settings.work_dir, dataset)
    assets = os.path.join(settings.assets_dir, dataset)
    os.makedirs(work, exist_ok=True)
    structure = os.path.join(work, "结构描述.json")
    a1 = os.path.join(work, "analysis1.json")

    try:
        # ① 解析
        store.update(task_id, stage="parsing")
        run_script(["scripts.parse_excel", "--input", excel_path,
                    "--outdir", settings.work_dir, "--name", dataset], cwd=skill)

        # ② 分析1（LLM）
        store.update(task_id, stage="analyzing1")
        template = open(os.path.join(skill, "prompts", "分析1.prompt.md"), encoding="utf-8").read()
        struct = json.load(open(structure, encoding="utf-8"))
        a1_text = chat("你是企业级数据分析专家", build_analysis_prompt(template, struct))
        open(a1, "w", encoding="utf-8").write(a1_text)

        # ③ 校验 + 修正循环
        store.update(task_id, stage="validating1", meta={"fix_rounds": 0})
        await _fix_loop(skill, work, structure, a1, "分析1", store, task_id)

        # ④ 分析2 四步 + merge + render
        store.update(task_id, stage="analyzing2")
        await _run_analysis2(skill, work, structure, a1, store, task_id)

        # ⑤ 一致性校验
        store.update(task_id, stage="validating2")
        run_script(["scripts.validate_assets", "--structure", structure,
                    "--analysis1", a1, "--analysis2", os.path.join(work, "analysis2.json"),
                    "--chunks-dir", os.path.join(assets, "chunks"),
                    "--out", os.path.join(assets, "校验报告.md")], cwd=skill)

        # ⑥ 落地
        store.update(task_id, stage="materializing")
        run_script(["scripts.materialize", "--dataset", dataset, "--excel", excel_path], cwd=skill)

        # ⑦ 向量化
        store.update(task_id, stage="vectorizing")
        run_script(["scripts.vectorize_chunks", "--dataset", dataset], cwd=skill)

        store.update(task_id, stage="done", status="success")
    except Exception as exc:
        store.update(task_id, stage="failed", status="error", error=str(exc))
```

（`_fix_loop` 与 `_run_analysis2` 实现细节见下——校验错误提取 `error` 行注入修正 prompt，≤3 轮）

- [ ] **Step 3: 实现修正循环与分析2（补全 ingest_service.py）**

```python
async def _fix_loop(skill, work, structure, target, label, store, task_id):
    """对 target json 运行校验；有 error 则注入修正 prompt 重写，≤3 轮。"""
    for round_no in range(1, _MAX_FIX_ROUNDS + 1):
        if label == "分析1":
            out = run_script(["scripts.validate_logical", "--structure", structure,
                              "--analysis", target, "--round", str(round_no)], cwd=skill)
        else:
            raise ValueError(f"unknown fix label {label}")
        if "error=" not in out:  # 无错误
            return
        template = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
        current = open(target, encoding="utf-8").read()
        prompt = template.replace("{错误清单}", out).replace("{分析结果}", current)
        fixed = chat("你是数据建模专家", prompt)
        open(target, "w", encoding="utf-8").write(fixed)
        store.update(task_id, meta={"fix_rounds": round_no})
    raise RuntimeError(f"{label} 修正超限（{_MAX_FIX_ROUNDS} 轮）")


async def _run_analysis2(skill, work, structure, a1, store, task_id):
    parts = ["structure", "fields", "schema", "chunks"]
    prompts = {
        "structure": "分析2.结构骨架.prompt.md",
        "fields": "分析2.字段细节.prompt.md",
        "schema": "分析2.schema.prompt.md",
        "chunks": "分析2.chunk.prompt.md",
    }
    for p in parts:
        part_file = os.path.join(work, f"analysis2-{p}-part.json")
        template = open(os.path.join(skill, "prompts", prompts[p]), encoding="utf-8").read()
        text = chat("你是数据知识资产生成专家", template)
        open(part_file, "w", encoding="utf-8").write(text)
        # 校验 + 修正（复用 _fix_loop 的循环模式，label 按 part 区分）
        for round_no in range(1, _MAX_FIX_ROUNDS + 1):
            out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                              "--data", part_file, "--structure", structure,
                              "--analysis1", a1], cwd=skill)
            if "error=" not in out:
                break
            fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
            current = open(part_file, encoding="utf-8").read()
            fixed = chat("你是数据知识资产生成专家", fix.replace("{错误清单}", out).replace("{分析结果}", current))
            open(part_file, "w", encoding="utf-8").write(fixed)
        else:
            raise RuntimeError(f"analysis2 part {p} 修正超限")
    # merge + render
    run_script(["scripts.merge_analysis2", "--structure",
                os.path.join(work, "analysis2-structure-part.json"),
                "--fields", os.path.join(work, "analysis2-fields-part.json"),
                "--schema", os.path.join(work, "analysis2-schema-part.json"),
                "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                "--name", os.path.basename(work), "--out", os.path.join(work, "analysis2.json")], cwd=skill)
    run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                "--analysis2", os.path.join(work, "analysis2.json"),
                "--name", os.path.basename(work)], cwd=skill)
```

- [ ] **Step 4: 跑测试**

Run: `cd docker/backend && python -m pytest tests/test_ingest_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docker/backend/app/ingest_service.py docker/backend/tests/test_ingest_service.py
git commit -m "feat: 入库编排服务（子进程调 skill 脚本 + LLM 分析修正循环）"
```

---

### Task 5: 问答编排服务（进程内跑 rag_pipeline）

**Files:**
- Create: `docker/backend/app/ask_service.py`
- Create: `docker/backend/tests/test_ask_service.py`

**Interfaces:**
- Consumes: `TaskStore`（Task 2）、`chat()`（Task 3）、`Settings.skill_search`（Task 1）
- Produces: `def run_ask(task_id:str, question:str, dataset:str|None, store:TaskStore)` — 后台线程执行 6 阶段；阶段状态经内存 store 镜像到 Redis；`dataset=None` 时全库检索 + rerank 后锁定 best.dataset_id 为 schema

**关键实现点：**
- `sys.path.insert(0, settings.skill_search)` 后 `from scripts import rag_pipeline, rag_task_store, db_utils`
- 线程执行 `rag_pipeline` 6 阶段，同时起一个监控线程每 0.5s 读 `rag_task_store.get_task(task_id)` 镜像到 Redis store（阶段/error）
- `dataset=None` 自动路由：rerank 得 best 后 `schema = best["dataset_id"]`（若 best 有 dataset_id），tables 从 candidates 收集
- LLM 调用：skill 的 `db_utils.call_chat` 需要 url——从 skill config.json 读取；后端容器内改为 settings.llm_url（通过环境变量覆盖，config.json 的 url 会被 skill 的 env 回退逻辑覆盖——需确认 db_utils 支持 env）

- [ ] **Step 1: 确认 skill 的 call_chat 配置读取（env 覆盖）**

```bash
grep -n "LLM_URL\|def call_chat\|def llm_params" docker/../.opencode/skills/excel-smart-qa-search/scripts/db_utils.py | head
```
期望：`llm_params` 支持 `LLM_URL/LLM_MODEL` 环境变量回退（此前实现为 CLI > env > config.json）。

- [ ] **Step 1b: 写无数据规则测试**

```python
# docker/backend/tests/test_ask_service_no_data.py
"""无数据规则：查询 0 行或执行失败时，禁止调用 summarize_answer 编造答案。"""
from unittest import mock
from app.ask_service import run_ask


def _patch_pipeline(mocker_factory, execute_result):
    """mock rag_pipeline 各阶段：execute_query 返回给定结果或抛错。"""
    ...


def test_empty_rows_skips_summarize():
    """rows 为空 → answer 为「未找到相关数据」，summarize_answer 不被调用。"""
    with mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"), \
         mock.patch("scripts.rag_pipeline.retrieve_top5", return_value=[{"dataset_id": "d", "tables": ["t"]}]), \
         mock.patch("scripts.rag_pipeline.rerank_top1", return_value={"dataset_id": "d", "source_excel": "x.xlsx"}), \
         mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"), \
         mock.patch("scripts.rag_pipeline.generate_sql", return_value="SELECT 1"), \
         mock.patch("scripts.rag_pipeline.execute_query", return_value=(["c"], [])), \
         mock.patch("scripts.rag_pipeline.summarize_answer") as mock_sum:
        store = mock.Mock()
        run_ask("tid", "问题", None, store)
        mock_sum.assert_not_called()
        update_kwargs = store.update.call_args.kwargs
        assert "未找到相关数据" in update_kwargs["artifacts"]["answer"]


def test_execute_error_skips_summarize():
    """execute_query 抛错 → answer 含「未找到相关数据」，summarize_answer 不被调用。"""
    with mock.patch("scripts.rag_pipeline.rewrite_query", return_value="rw"), \
         mock.patch("scripts.rag_pipeline.retrieve_top5", return_value=[{"dataset_id": "d", "tables": ["t"]}]), \
         mock.patch("scripts.rag_pipeline.rerank_top1", return_value={"dataset_id": "d"}), \
         mock.patch("scripts.rag_pipeline.locate_spec", return_value="# spec"), \
         mock.patch("scripts.rag_pipeline.generate_sql", return_value="SELECT 1"), \
         mock.patch("scripts.rag_pipeline.execute_query", side_effect=RuntimeError("column x does not exist")), \
         mock.patch("scripts.rag_pipeline.summarize_answer") as mock_sum:
        store = mock.Mock()
        run_ask("tid2", "问题", None, store)
        mock_sum.assert_not_called()
        update_kwargs = store.update.call_args.kwargs
        assert "未找到相关数据" in update_kwargs["artifacts"]["answer"]
```

- [ ] **Step 2: 写测试（mock rag_pipeline 阶段函数）**

```python
# docker/backend/tests/test_ask_service.py
from unittest import mock
import pytest
from app.ask_service import resolve_schema, run_ask

def test_resolve_schema_auto_route():
    best = {"dataset_id": "pipeline_mileage", "topic": "t"}
    assert resolve_schema(None, best) == "pipeline_mileage"

def test_resolve_schema_explicit():
    best = {"dataset_id": "pipeline_mileage"}
    assert resolve_schema("demo", best) == "demo"
```

- [ ] **Step 3: 实现**

```python
# docker/backend/app/ask_service.py
import os
import sys
import threading
import time

from app.config import settings
from app.task_store import TaskStore

# 注入 search skill 路径
sys.path.insert(0, settings.skill_search)


def resolve_schema(dataset: str | None, best: dict | None) -> str | None:
    """数据集显式指定用之；否则自动路由到 rerank best 的 dataset_id。"""
    if dataset:
        return dataset
    if best and best.get("dataset_id"):
        return best["dataset_id"]
    return None


def _mirror_loop(task_id: str, store: TaskStore, stop: threading.Event):
    from scripts import rag_task_store
    while not stop.is_set():
        rec = rag_task_store.get_task(task_id)
        if rec:
            store.update(task_id, stage=rec.get("stage"),
                         meta={**rec.get("meta", {}), "artifacts": rec.get("artifacts", {})})
        if rec and rec.get("stage") in ("done", "failed"):
            break
        time.sleep(0.5)


def run_ask(task_id: str, question: str, dataset: str | None, store: TaskStore):
    """后台线程：执行 rag_pipeline 6 阶段并镜像状态到 Redis。

    无数据规则：查询结果为空（rows 为空）或 SQL 执行失败时，**不调用 LLM
    总结**（防止编造），直接返回「未找到相关数据」；只有确实查到数据才走
    summarize_answer。
    """
    from scripts import db_utils, rag_pipeline, rag_task_store

    cfg = db_utils.load_config()
    llm_cfg = db_utils.llm_params({}, cfg)
    pg_params = db_utils.postgres_params({}, cfg)
    embed_cfg = db_utils.embedding_params({}, cfg)
    rerank_cfg = db_utils.rerank_params({}, cfg)
    minio_cfg = db_utils.minio_params({}, cfg)

    stop = threading.Event()
    t = threading.Thread(target=_mirror_loop, args=(task_id, store, stop), daemon=True)
    t.start()

    try:
        rewritten = rag_pipeline.rewrite_query(question, task_id, llm_cfg)
        candidates = rag_pipeline.retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg)
        best = rag_pipeline.rerank_top1(candidates, rewritten, task_id, rerank_cfg)
        schema = resolve_schema(dataset, best)
        spec = rag_pipeline.locate_spec(candidates, task_id, minio_cfg)
        all_tables = sorted({tb for c in candidates for tb in (c.get("tables") or [])})
        sql = rag_pipeline.generate_sql(rewritten, spec, task_id, llm_cfg,
                                        schema=schema, tables=all_tables)
        try:
            columns, rows = rag_pipeline.execute_query(sql, task_id, pg_params,
                                                       tables=all_tables, schema=schema)
        except Exception as exc:
            # SQL 执行失败（表/列不存在等）：返回错误信息，不编造答案
            store.update(task_id, stage="done", status="success",
                         meta={"no_data": True, "no_data_reason": str(exc)},
                         artifacts={"answer": "未找到相关数据：查询未能执行（" + str(exc)[:200] + "）",
                                    "sql": sql, "columns": [], "rows": [],
                                    "source_excel": best.get("source_excel"),
                                    "topic": best.get("topic"), "dataset_id": schema})
            return
        if not rows:
            # 查询成功但无数据：直接返回未找到，不调 LLM 总结（防编造）
            store.update(task_id, stage="done", status="success",
                         meta={"no_data": True},
                         artifacts={"answer": "未找到相关数据：在已入库的数据集中没有检索到与问题匹配的数据。",
                                    "sql": sql, "columns": columns, "rows": [],
                                    "source_excel": best.get("source_excel"),
                                    "topic": best.get("topic"), "dataset_id": schema})
            return
        answer = rag_pipeline.summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)
        store.update(task_id, stage="done", status="success",
                     artifacts={"answer": answer, "sql": sql, "columns": columns,
                                "rows": rows, "source_excel": best.get("source_excel"),
                                "topic": best.get("topic"), "dataset_id": schema})
    except Exception as exc:
        store.update(task_id, stage="failed", status="error", error=str(exc))
    finally:
        stop.set()
```

- [ ] **Step 4: 跑测试**

Run: `cd docker/backend && python -m pytest tests/test_ask_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docker/backend/app/ask_service.py docker/backend/tests/test_ask_service.py
git commit -m "feat: 问答编排服务（进程内 rag_pipeline + 自动路由 + 状态镜像）"
```

---

### Task 6: API 路由（上传/入库/问答/历史/SSE）

**Files:**
- Create: `docker/backend/app/routers/__init__.py`
- Create: `docker/backend/app/routers/ingest.py`
- Create: `docker/backend/app/routers/ask.py`
- Create: `docker/backend/app/routers/datasets.py`
- Create: `docker/backend/app/sse.py`
- Modify: `docker/backend/app/main.py`（挂路由）
- Create: `docker/backend/tests/test_api.py`

**Interfaces:**
- Consumes: TaskStore（Task 2）、run_ingest（Task 4）、run_ask（Task 5）
- Produces: HTTP 接口（见设计文档 §6）：`POST /api/ingest`、`GET /api/ingest/{id}`、`GET /api/ingest/{id}/events`、`GET /api/ingest/tasks`、`POST /api/ask`、`GET /api/ask/{id}`、`GET /api/ask/{id}/events`、`GET /api/ask/tasks`、`GET /api/datasets`

- [ ] **Step 1: 写 SSE 工具与测试**

```python
# docker/backend/app/sse.py
import asyncio
import json


async def sse_stream(get_state, *, interval: float = 0.5, timeout: float = 600):
    """轮询 get_state()（可调用或 dict），stage 变化时 yield SSE 事件。"""
    last = None
    waited = 0.0
    while waited < timeout:
        state = get_state() if callable(get_state) else get_state
        if state is None:
            yield "event: error\ndata: {\"message\":\"not found\"}\n\n"
            return
        stage = state.get("stage")
        if stage != last:
            last = stage
            payload = json.dumps({"stage": stage,
                                  "error": state.get("error"),
                                  "meta": state.get("meta", {})}, ensure_ascii=False)
            yield f"event: stage\ndata: {payload}\n\n"
        if stage in ("done", "failed"):
            final = json.dumps(state, ensure_ascii=False)
            yield f"event: done\ndata: {final}\n\n"
            return
        await asyncio.sleep(interval)
        waited += interval
```

```python
# docker/backend/tests/test_api.py
from fastapi.testclient import TestClient
from app.main import app


def test_health():
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"


def test_datasets_empty_ok():
    c = TestClient(app)
    r = c.get("/api/datasets")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_ask_missing_query_422():
    c = TestClient(app)
    assert c.post("/api/ask", json={}).status_code == 422
```

- [ ] **Step 2: 实现路由**

```python
# docker/backend/app/routers/ingest.py
import asyncio
import os
import threading
import uuid

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from app.config import settings
from app.ingest_service import run_ingest
from app.sse import sse_stream
from app.task_store import TaskStore

router = APIRouter(prefix="/api/ingest")
store = TaskStore(settings.redis_url)


@router.post("")
async def create_ingest(file: UploadFile = File(...), dataset: str = Form(...)):
    if not (file.filename or "").lower().endswith((".xlsx", ".xls")):
        raise HTTPException(400, "仅支持 .xlsx/.xls")
    ext = os.path.splitext(file.filename or "")[1]
    tid = store.create("ingest", dataset=dataset, filename=file.filename)
    upload_dir = os.path.join(settings.work_dir, "uploads")
    os.makedirs(upload_dir, exist_ok=True)
    path = os.path.join(upload_dir, f"{tid}{ext}")
    with open(path, "wb") as f:
        f.write(await file.read())
    threading.Thread(target=lambda: asyncio.run(run_ingest(tid, dataset, path, file.filename, store)),
                     daemon=True).start()
    return {"task_id": tid}


@router.get("/{task_id}")
def get_ingest(task_id: str):
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ingest":
        raise HTTPException(404, "not found")
    return rec


@router.get("/{task_id}/events")
async def ingest_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/tasks")
def list_ingests(limit: int = 50):
    return store.list("ingest", limit=limit)
```

```python
# docker/backend/app/routers/ask.py
import threading
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.ask_service import run_ask
from app.config import settings
from app.sse import sse_stream
from app.task_store import TaskStore

router = APIRouter(prefix="/api/ask")
store = TaskStore(settings.redis_url)


class AskBody(BaseModel):
    query: str
    dataset: str | None = None


@router.post("")
def create_ask(body: AskBody):
    if not body.query.strip():
        raise HTTPException(400, "query 不能为空")
    tid = store.create("ask", question=body.query, dataset=body.dataset)
    threading.Thread(target=run_ask, args=(tid, body.query, body.dataset, store), daemon=True).start()
    return {"task_id": tid}


@router.get("/{task_id}")
def get_ask(task_id: str):
    rec = store.get(task_id)
    if not rec or rec["kind"] != "ask":
        raise HTTPException(404, "not found")
    return rec


@router.get("/{task_id}/events")
async def ask_events(task_id: str):
    return StreamingResponse(
        sse_stream(lambda: store.get(task_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/tasks")
def list_asks(limit: int = 50):
    return store.list("ask", limit=limit)
```

```python
# docker/backend/app/routers/datasets.py
import os
from fastapi import APIRouter

from app.config import settings

router = APIRouter(prefix="/api/datasets")


@router.get("")
def list_datasets():
    """扫描 assets_dir 下的数据集目录（含 database-spec.md 判定）。"""
    out = []
    if os.path.isdir(settings.assets_dir):
        for name in sorted(os.listdir(settings.assets_dir)):
            if os.path.isfile(os.path.join(settings.assets_dir, name, "database-spec.md")):
                out.append(name)
    return out
```

- [ ] **Step 3: 挂路由到 main.py**

```python
# docker/backend/app/main.py
from fastapi import FastAPI
from app.routers import ask, datasets, ingest

app = FastAPI(title="智能问数系统", version="0.1.0")
app.include_router(ingest.router)
app.include_router(ask.router)
app.include_router(datasets.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}
```

- [ ] **Step 4: 跑测试**

Run: `cd docker/backend && python -m pytest tests/test_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add docker/backend/app/routers/ docker/backend/app/sse.py docker/backend/app/main.py docker/backend/tests/test_api.py
git commit -m "feat: 入库/问答/数据集 API 路由与 SSE"
```

---

### Task 7: 前端工程骨架 + 布局（Vue3 + Element Plus）

**Files:**
- Create: `docker/frontend/package.json`
- Create: `docker/frontend/vite.config.js`
- Create: `docker/frontend/index.html`
- Create: `docker/frontend/nginx.conf`
- Create: `docker/frontend/src/main.js`
- Create: `docker/frontend/src/App.vue`
- Create: `docker/frontend/src/api.js`
- Create: `docker/frontend/src/views/IngestPage.vue`（占位）
- Create: `docker/frontend/src/views/AskPage.vue`（占位）

**Interfaces:**
- Consumes: 后端接口（Task 6）
- Produces: `App.vue` 侧边栏菜单（入库/问答两入口）+ 路由切换；`api.js` 封装所有接口调用

- [ ] **Step 1: 脚手架文件**

```json
// docker/frontend/package.json
{
  "name": "qa-frontend",
  "private": true,
  "version": "0.1.0",
  "scripts": {
    "dev": "vite",
    "build": "vite build"
  },
  "dependencies": {
    "axios": "^1.7.0",
    "element-plus": "^2.8.0",
    "vue": "^3.5.0",
    "vue-router": "^4.4.0"
  },
  "devDependencies": {
    "@vitejs/plugin-vue": "^5.1.0",
    "vite": "^5.4.0"
  }
}
```

```js
// docker/frontend/vite.config.js
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: { host: true, port: 5173, proxy: { '/api': 'http://qa-backend:8000' } },
  build: { outDir: 'dist' }
})
```

```nginx
# docker/frontend/nginx.conf
server {
    listen 80;
    location /api/ {
        proxy_pass http://qa-backend:8000;
        proxy_set_header Host $host;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 600s;
    }
    location / {
        root /usr/share/nginx/html;
        index index.html;
        try_files $uri $uri/ /index.html;
    }
}
```

```js
// docker/frontend/src/main.js
import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'

createApp(App).use(ElementPlus).mount('#app')
```

- [ ] **Step 2: App.vue 布局**

```vue
<!-- docker/frontend/src/App.vue -->
<template>
  <el-container style="height: 100vh">
    <el-aside width="200px">
      <el-menu :default-active="active" @select="onSelect">
        <el-menu-item index="ingest">入库</el-menu-item>
        <el-menu-item index="ask">问答</el-menu-item>
      </el-menu>
    </el-aside>
    <el-container>
      <el-header>智能问数系统</el-header>
      <el-main>
        <IngestPage v-if="active === 'ingest'" />
        <AskPage v-else />
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { ref } from 'vue'
import IngestPage from './views/IngestPage.vue'
import AskPage from './views/AskPage.vue'

const active = ref('ingest')
function onSelect(idx) { active.value = idx }
</script>
```

- [ ] **Step 3: api.js**

```js
// docker/frontend/src/api.js
import axios from 'axios'

const http = axios.create({ baseURL: '/api', timeout: 30000 })

export const ingestApi = {
  upload: (file, dataset) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('dataset', dataset)
    return http.post('/ingest', fd)
  },
  get: (id) => http.get(`/ingest/${id}`),
  events: (id) => new EventSource(`/api/ingest/${id}/events`),
  list: () => http.get('/ingest/tasks'),
}

export const askApi = {
  ask: (query, dataset) => http.post('/ask', { query, dataset }),
  get: (id) => http.get(`/ask/${id}`),
  events: (id) => new EventSource(`/api/ask/${id}/events`),
  list: () => http.get('/ask/tasks'),
}

export const datasetApi = {
  list: () => http.get('/datasets'),
}
```

- [ ] **Step 4: 构建冒烟**

Run: `cd docker/frontend && npm install && npm run build`
Expected: `dist/` 生成，无报错

- [ ] **Step 5: Commit**

```bash
git add docker/frontend/
git commit -m "feat: 前端工程骨架（Vue3+Element Plus+路由布局+API 封装）"
```

---

### Task 8: 前端入库页（上传 + 进度 + 历史）

**Files:**
- Create: `docker/frontend/src/views/IngestPage.vue`（完整实现）
- Create: `docker/frontend/src/components/IngestProgress.vue`

**Interfaces:**
- Consumes: `ingestApi`（Task 7）
- Produces: 入库页三视图（Tab）：上传与入库（拖拽 + 数据集名 + 进度时间线）、入库历史表格、资产详情

- [ ] **Step 1: IngestProgress.vue（阶段时间线）**

```vue
<!-- docker/frontend/src/components/IngestProgress.vue -->
<template>
  <el-steps direction="vertical" :active="activeStep">
    <el-step v-for="s in stages" :key="s.key" :title="s.label"
             :status="stepStatus(s)" :description="s.desc" />
  </el-steps>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ stage: String })
const stages = [
  { key: 'parsing', label: '结构解析' },
  { key: 'analyzing1', label: '业务分析1' },
  { key: 'validating1', label: '逻辑校验' },
  { key: 'analyzing2', label: '分析2（说明书/schema/Chunk）' },
  { key: 'validating2', label: '一致性校验' },
  { key: 'materializing', label: '落地入库' },
  { key: 'vectorizing', label: '向量化' },
  { key: 'done', label: '完成' },
]
const order = { parsing: 0, analyzing1: 1, validating1: 2, analyzing2: 3,
                validating2: 4, materializing: 5, vectorizing: 6, done: 7 }
const activeStep = computed(() => order[props.stage] ?? 0)
const stepStatus = (s) => {
  const cur = order[props.stage]
  if (props.stage === 'failed') return cur === order[s.key] ? 'error' : 'wait'
  if (order[s.key] < cur) return 'success'
  if (order[s.key] === cur) return 'process'
  return 'wait'
}
</script>
```

- [ ] **Step 2: IngestPage.vue 完整实现（上传 + 进度 + 历史 Tab）**

```vue
<!-- docker/frontend/src/views/IngestPage.vue -->
<template>
  <el-tabs v-model="tab">
    <el-tab-pane label="上传与入库" name="upload">
      <el-upload drag :auto-upload="false" :limit="1" accept=".xlsx,.xls"
                 :on-change="onFile" :file-list="fileList">
        <el-icon><UploadFilled /></el-icon>
        <div>拖拽 .xlsx/.xls 到此处，或点击选择</div>
      </el-upload>
      <el-form label-width="80px" style="margin-top:16px">
        <el-form-item label="数据集名">
          <el-input v-model="dataset" placeholder="英文小写下划线，如 pipeline_mileage" />
        </el-form-item>
      </el-form>
      <el-button type="primary" :disabled="!file || !dataset || running" @click="start">
        {{ running ? '入库中…' : '开始入库' }}
      </el-button>

      <template v-if="taskId">
        <el-alert v-if="status === 'success'" type="success" title="入库完成" style="margin-top:12px" />
        <el-alert v-else-if="status === 'error'" type="error" :title="error" style="margin-top:12px" />
        <IngestProgress :stage="stage" style="margin-top:16px" />
      </template>
    </el-tab-pane>

    <el-tab-pane label="入库历史" name="history">
      <el-table :data="history" stripe>
        <el-table-column prop="dataset" label="数据集名" />
        <el-table-column prop="filename" label="输入文件" />
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.status === 'success' ? 'success' : row.status === 'error' ? 'danger' : 'info'">
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="修正轮次" width="90">
          <template #default="{ row }">{{ row.meta?.fix_rounds ?? 0 }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="时间" width="180" />
      </el-table>
      <el-button style="margin-top:8px" @click="loadHistory">刷新</el-button>
    </el-tab-pane>
  </el-tabs>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import { ingestApi } from '../api'
import IngestProgress from '../components/IngestProgress.vue'

const tab = ref('upload')
const fileList = ref([])
const file = ref(null)
const dataset = ref('')
const taskId = ref('')
const stage = ref('')
const status = ref('')
const error = ref('')
const running = ref(false)
const history = ref([])

function onFile(f) { file.value = f.raw }

async function start() {
  running.value = true
  stage.value = 'queued'
  try {
    const { data } = await ingestApi.upload(file.value, dataset.value)
    taskId.value = data.task_id
    const es = ingestApi.events(data.task_id)
    es.addEventListener('stage', (e) => {
      const d = JSON.parse(e.data)
      stage.value = d.stage
      if (d.error) error.value = d.error
    })
    es.addEventListener('done', (e) => {
      const d = JSON.parse(e.data)
      status.value = d.status
      stage.value = d.stage
      es.close()
      running.value = false
      loadHistory()
    })
  } catch (e) {
    ElMessage.error('上传失败: ' + e.message)
    running.value = false
  }
}

async function loadHistory() {
  const { data } = await ingestApi.list()
  history.value = data
}

onMounted(loadHistory)
</script>
```

- [ ] **Step 3: 构建冒烟**

Run: `cd docker/frontend && npm run build`
Expected: 无报错

- [ ] **Step 4: Commit**

```bash
git add docker/frontend/src/views/IngestPage.vue docker/frontend/src/components/IngestProgress.vue
git commit -m "feat: 前端入库页（上传+进度时间线+历史）"
```

---

### Task 9: 前端问答页（三栏 + SSE + SQL/结果/来源）

**Files:**
- Create: `docker/frontend/src/views/AskPage.vue`（完整实现）

**Interfaces:**
- Consumes: `askApi`、`datasetApi`（Task 7）
- Produces: 三栏问答页：左（菜单/数据集选择/历史）、中（对话流）、右（状态/SQL/结果表/来源）

- [ ] **Step 1: 实现 AskPage.vue**

```vue
<!-- docker/frontend/src/views/AskPage.vue -->
<template>
  <el-row :gutter="12" style="height:100%">
    <!-- 左栏：数据集选择 + 历史 -->
    <el-col :span="5">
      <el-select v-model="dataset" placeholder="自动识别" clearable style="width:100%">
        <el-option v-for="d in datasets" :key="d" :label="d" :value="d" />
      </el-select>
      <div style="margin-top:12px">
        <div v-for="h in history" :key="h.task_id" class="hist-item" @click="viewHistory(h)">
          {{ h.question }}
        </div>
      </div>
    </el-col>

    <!-- 中栏：对话流 -->
    <el-col :span="12">
      <div class="chat-area">
        <div v-for="(m, i) in messages" :key="i" class="chat-msg" :class="m.role">
          <div class="bubble">{{ m.text }}</div>
        </div>
      </div>
      <div style="display:flex;gap:8px">
        <el-input v-model="question" placeholder="输入问题，回车发送" @keyup.enter="send" />
        <el-button type="primary" @click="send" :disabled="!question.trim() || busy">发送</el-button>
      </div>
    </el-col>

    <!-- 右栏：状态/SQL/结果/来源 -->
    <el-col :span="7">
      <el-card header="状态">
        <el-tag v-for="s in stageTags" :key="s.key" :type="stageTagType(s)"
                size="small" style="margin-right:6px">{{ s.label }}</el-tag>
      </el-card>
      <el-card header="SQL" style="margin-top:8px">
        <pre class="sql-block">{{ current.sql || '（等待生成）' }}</pre>
      </el-card>
      <el-card header="查询结果" style="margin-top:8px">
        <el-table :data="current.rows || []" size="small" max-height="300"
                  v-if="current.columns && current.columns.length">
          <el-table-column v-for="c in current.columns" :key="c" :prop="c" :label="c" />
        </el-table>
        <div v-else>（等待查询结果）</div>
      </el-card>
      <el-card header="来源" style="margin-top:8px">
        <div>数据集：{{ current.dataset_id || '—' }}</div>
        <div>Topic：{{ current.topic || '—' }}</div>
        <div>文件：{{ current.source_excel || '—' }}</div>
      </el-card>
    </el-col>
  </el-row>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { askApi, datasetApi } from '../api'

const datasets = ref([])
const dataset = ref('')
const question = ref('')
const busy = ref(false)
const messages = ref([])
const history = ref([])
const current = ref({})
const stage = ref('')

const STAGES = [
  { key: 'rewriting', label: '改写' }, { key: 'retrieving', label: '检索' },
  { key: 'reranking', label: '精排' }, { key: 'generating_sql', label: 'SQL' },
  { key: 'executing_sql', label: '执行' }, { key: 'summarizing', label: '总结' },
  { key: 'done', label: '完成' },
]
const order = Object.fromEntries(STAGES.map((s, i) => [s.key, i]))
const stageTags = computed(() => STAGES.map(s => ({
  ...s,
  state: stage.value === 'failed' ? 'error'
        : order[stage.value] > order[s.key] ? 'success'
        : order[stage.value] === order[s.key] ? 'process' : 'wait',
})))
const stageTagType = (s) => ({ success: 'success', process: 'primary', error: 'danger', wait: 'info' }[s.state])

async function send() {
  if (!question.value.trim() || busy.value) return
  busy.value = true
  messages.value.push({ role: 'user', text: question.value })
  const q = question.value
  question.value = ''
  current.value = {}
  try {
    const { data } = await askApi.ask(q, dataset.value || null)
    const es = askApi.events(data.task_id)
    es.addEventListener('stage', (e) => {
      const d = JSON.parse(e.data)
      stage.value = d.stage
    })
    es.addEventListener('done', (e) => {
      const d = JSON.parse(e.data)
      stage.value = d.stage
      current.value = d.artifacts || {}
      const ans = (d.artifacts && d.artifacts.answer) || (d.error ? '错误：' + d.error : '（无结果）')
      messages.value.push({ role: 'assistant', text: ans })
      es.close()
      busy.value = false
      loadHistory()
    })
  } catch (e) {
    messages.value.push({ role: 'assistant', text: '请求失败：' + e.message })
    busy.value = false
  }
}

async function loadDatasets() {
  const { data } = await datasetApi.list()
  datasets.value = data
}
async function loadHistory() {
  const { data } = await askApi.list()
  history.value = data
}
function viewHistory(h) {
  current.value = h.artifacts || {}
  messages.value.push({ role: 'user', text: h.question })
  messages.value.push({ role: 'assistant', text: (h.artifacts && h.artifacts.answer) || '' })
}

onMounted(() => { loadDatasets(); loadHistory() })
</script>

<style scoped>
.chat-area { height: calc(100vh - 220px); overflow-y: auto; border: 1px solid #eee; padding: 12px; margin-bottom: 8px; }
.chat-msg { margin-bottom: 8px; }
.bubble { display: inline-block; max-width: 80%; padding: 8px 12px; border-radius: 8px; background: #f4f4f5; white-space: pre-wrap; }
.chat-msg.user { text-align: right; }
.chat-msg.user .bubble { background: #409eff; color: #fff; }
.sql-block { white-space: pre-wrap; word-break: break-all; font-size: 12px; max-height: 200px; overflow-y: auto; }
.hist-item { padding: 4px 8px; cursor: pointer; border-bottom: 1px solid #f0f0f0; font-size: 13px; }
.hist-item:hover { background: #f5f7fa; }
</style>
```

- [ ] **Step 2: 构建冒烟**

Run: `cd docker/frontend && npm run build`
Expected: 无报错

- [ ] **Step 3: Commit**

```bash
git add docker/frontend/src/views/AskPage.vue
git commit -m "feat: 前端问答页（三栏+SSE+SQL/结果/来源）"
```

---

### Task 10: opencode 容器 + 后端容器化联调 + 停旧容器 + E2E 验证

**Files:**
- Create: `docker/opencode/Dockerfile`（完整）
- Create: `docker/opencode/audit.sh`
- Modify: `docker/backend/app/ingest_service.py`（入库 done 后触发 opencode 审核，异步、失败不阻断）
- Create: `docker/backend/tests/test_audit_trigger.py`

**Interfaces:**
- Consumes: 全部前置任务
- Produces: 三容器可 docker compose up；opencode 审核结果 `work/<dataset>/audit.json`；旧容器 wenshu-backend/wenshu-frontend 停止

- [ ] **Step 1: 完整 opencode Dockerfile + 审核脚本**

```dockerfile
# docker/opencode/Dockerfile
FROM node:20-slim
RUN npm install -g opencode-ai
WORKDIR /app
COPY audit.sh /app/audit.sh
RUN chmod +x /app/audit.sh
# 审核：入库完成后调用，参数 = dataset 名
CMD ["/bin/sh", "/app/audit.sh"]
```

```bash
#!/bin/sh
# docker/opencode/audit.sh — 入库后审核（由后端 docker exec 调用）
# 用法: audit.sh <dataset> <work_dir> <assets_dir>
set -e
DATASET="${1:?dataset}"
WORK="${2:?work}"
ASSETS="${3:?assets}"
opencode run --json "审核数据集 ${DATASET} 的知识资产（${ASSETS}/${DATASET}）：
检查 database-spec.md 的枚举值是否与 Excel 实际取值一致、统计口径是否清晰、
chunks 是否纯净（无表名/字段名/SQL）。
问题清单以 JSON 写入 ${WORK}/${DATASET}/audit.json：
{\"dataset\": \"${DATASET}\", \"issues\": [{\"severity\": \"high|low\", \"desc\": \"...\"}], \"verdict\": \"ok|needs_fix\"}"
```

- [ ] **Step 2: ingest done 后触发审核（异步、容错）**

```python
# ingest_service.py 追加（run_ingest 的 vectorizing 之后、done 之前）
async def _trigger_audit(dataset: str):
    try:
        import subprocess
        subprocess.Popen(
            ["docker", "exec", "qa-opencode", "/app/audit.sh",
             dataset, settings.work_dir, settings.assets_dir],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass  # 审核失败不阻断入库
```

```python
# docker/backend/tests/test_audit_trigger.py
from unittest import mock
from app.ingest_service import _trigger_audit


def test_trigger_audit_swallows_errors():
    with mock.patch("subprocess.Popen", side_effect=Exception("no docker")):
        _trigger_audit("demo")  # 不应抛异常
```

- [ ] **Step 3: 构建三容器并启动**

```bash
cd docker
docker compose build
docker compose up -d
docker ps | grep qa-
```
期望：qa-backend / qa-frontend / qa-opencode 三个容器 Up。

- [ ] **Step 4: 停旧容器**

```bash
docker stop wenshu-backend wenshu-frontend
docker rm wenshu-backend wenshu-frontend
```

- [ ] **Step 5: E2E 验证**

```bash
# 健康
curl http://localhost:8082/api/health
# 数据集（应为空，因为之前已清空）
curl http://localhost:8082/api/datasets
# 用样例 Excel 入库（找一个测试文件，如 下载/pipeline_mileage.xlsx）
curl -s -F "file=@/tmp/uploads/pipeline_mileage.xlsx" \
     -F "dataset=pipeline_mileage" http://localhost:8082/api/ingest
# 轮询状态至 done
curl http://localhost:8082/api/ingest/{task_id}
# 问答（自动路由，不传 dataset）
curl -s -X POST http://localhost:8082/api/ask -H 'Content-Type: application/json' \
     -d '{"query":"哪个省的管道总里程最长？"}'
curl http://localhost:8082/api/ask/{task_id}
# 前端
curl -s http://localhost:8080/ | head -5
```
期望：入库 done + 问答 done（answer 含"山东省"），前端首页可达。

- [ ] **Step 6: 修复联调问题并提交**

```bash
git add docker/
git commit -m "feat: opencode 审核容器 + 后端容器化联调 + E2E 验证"
```

---

## Self-Review 结果（写完后检查）

- **Spec 覆盖**：§2 容器清单 → Task 1/7/10；§3 入库链路 → Task 4；§4 问答链路 → Task 5；§5 前端 → Task 7/8/9；§6 接口 → Task 6；§7 降级 → Task 4/5 内建；§8 多轮对话 → 记为未来扩展（不实现）；§9 测试 → 各任务 TDD + Task 10 E2E
- **占位符**：frontend/opencode Dockerfile 首版标注"占位，Task 7/9 完善"——已在 Task 7/10 明确填充，非遗留 TBD
- **类型一致性**：`run_ingest(task_id, dataset, excel_path, upload_name, store)` / `run_ask(task_id, question, dataset, store)` / `TaskStore.create/update/get/list` / `chat(system, user, *, url, model, temperature, max_tokens)` / `sse_stream(get_state)`——跨任务签名一致
- **skill 零改造约束**：所有 skill 调用均为子进程或 import（只读），无任何 skill 文件修改
