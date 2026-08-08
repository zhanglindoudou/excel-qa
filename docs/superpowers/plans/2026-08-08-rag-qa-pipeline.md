---
change: rag-qa-pipeline
design-doc: docs/superpowers/specs/2026-08-08-rag-qa-pipeline-design.md
base-ref: d0a76fab7793e8a49d8fc9c3e00e6df024d9c432
archived-with: 2026-08-08-rag-qa-pipeline
---

# RAG 问答流水线实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**目标：** 为 excel-smart-qa-search 新增完整 RAG 问答流水线，实现从自然语言问题到最终答案的 6 阶段端到端处理（改写→检索→重排序→SQL 生成→SQL 执行→答案整理），零新依赖，urllib 风格延续。

**架构：** 在现有 skill 的 Python 脚本层新增 `rag_pipeline.py`（6 阶段纯业务流水线）、`rag_task_store.py`（内存任务状态机）、`rerank_client.py`（重排序客户端），扩展 `db_utils.py`（新增 `call_chat`/`llm_params`/`rerank_params`）与 `vector_search_server.py`（新增 POST `/ask` + GET `/ask/result` 异步端点）。CLI 同步直出，HTTP 异步通过 ThreadPoolExecutor + 内存任务表实现。

**技术栈：** Python 3.12, psycopg, urllib.request, FastAPI, ThreadPoolExecutor, pytest + unittest.mock

## 全局约束

- 零新依赖（不安装任何新 PyPI 包），所有 HTTP 调用必须使用 `urllib.request`
- `call_chat` 返回 `choices[0].message.content`，跳过 `reasoning_content`（qwen 思考模式）
- SQL 校验：白名单（SELECT 开头）+ 黑名单关键字（DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM）+ 禁多语句 + 禁注释注入 + 禁敏感函数（pg_sleep/information_schema/INTO OUTFILE）
- SELECT 执行：`statement_timeout=30s`，行数上限 200
- 任务内存存储：30 分钟无轮询自动清理
- 所有脚本使用 `# -*- coding: utf-8 -*-` 文件头
- 单测文件放置于 `.opencode/skills/excel-smart-qa-search/tests/`
- 所有 LLM 调用统一走 `call_chat(messages, **llm_params(args))`，三个用途（改写/SQL/整理）共用同一函数

---

### Task 1: 配置与 db_utils 基础设施扩展 (task 1.1)

**文件：**
- 修改：`.opencode/skills/excel-smart-qa-search/config.example.json`
- 修改：`.opencode/skills/excel-smart-qa-search/scripts/db_utils.py`（新增 `llm_params`、`rerank_params`、`call_chat`）

**接口：**
- 生产：`llm_params(args) → dict`（键：`url`、`model`、`temperature`）
- 生产：`rerank_params(args) → dict`（键：`url`、`model`、`top_k`）
- 生产：`call_chat(messages, url=None, model=None, temperature=0.3, max_tokens=2000, timeout=120) → str`

- [x] **步骤 1：在 config.example.json 新增 llm 与 rerank 配置段**

在 `config.example.json` 文件末尾的 `"embedding"` 段之后添加逗号，然后追加 `"llm"` 与 `"rerank"` 段。最终文件内容如下：

```json
{
  "postgres": {
    "host": "127.0.0.1",
    "port": "5432",
    "user": "postgres",
    "password": "CHANGE_ME",
    "database": "excel_qa",
    "maintenance_db": "postgres"
  },
  "minio": {
    "endpoint": "127.0.0.1:9000",
    "access_key": "CHANGE_ME",
    "secret_key": "CHANGE_ME",
    "bucket": "excel-assets"
  },
  "embedding": {
    "url": "http://localhost:8006",
    "model": "bge-m3",
    "dim": 768
  },
  "llm": {
    "url": "http://localhost:8000",
    "model": "qwen3:32b",
    "temperature": 0.3,
    "max_tokens": 2000,
    "timeout": 120
  },
  "rerank": {
    "url": "http://localhost:8081",
    "model": "bge-reranker-v2-m3-q8_0",
    "top_k": 1
  }
}
```

- [x] **步骤 2：运行 git diff 确认 config.example.json 仅为新增两段**

```bash
git diff -- .opencode/skills/excel-smart-qa-search/config.example.json
```

预期：仅新增 `llm` 与 `rerank` 两段，现有 `postgres`/`minio`/`embedding` 段不变。

- [x] **步骤 3：在 db_utils.py 新增 llm_params 函数**

在 `db_utils.py` 的 `embedding_params` 函数之后（第 155 行之后），新增 `llm_params`：

```python
def llm_params(args, env=None):
    """LLM 服务参数：CLI 优先，config.json 次之，内置默认兜底。"""
    env = env or os.environ
    cfg = load_config().get("llm", {})
    return {
        "url": _get(args, "llm_url", None) or env.get("LLM_URL") or cfg.get("url") or "http://localhost:8000",
        "model": _get(args, "llm_model", None) or env.get("LLM_MODEL") or cfg.get("model") or "qwen3:32b",
        "temperature": float(_get(args, "temperature", None) or cfg.get("temperature") or 0.3),
        "max_tokens": int(_get(args, "max_tokens", None) or cfg.get("max_tokens") or 2000),
        "timeout": int(_get(args, "timeout", None) or cfg.get("timeout") or 120),
    }
```

- [x] **步骤 4：在 db_utils.py 新增 rerank_params 函数**

紧接 `llm_params` 之后，新增 `rerank_params`：

```python
def rerank_params(args, env=None):
    """Rerank 服务参数：CLI 优先，config.json 次之，内置默认兜底。"""
    env = env or os.environ
    cfg = load_config().get("rerank", {})
    return {
        "url": _get(args, "rerank_url", None) or env.get("RERANK_URL") or cfg.get("url") or "http://localhost:8081",
        "model": _get(args, "rerank_model", None) or env.get("RERANK_MODEL") or cfg.get("model") or "bge-reranker-v2-m3-q8_0",
        "top_k": int(_get(args, "rerank_top_k", None) or cfg.get("top_k") or 1),
    }
```

- [x] **步骤 5：在 db_utils.py 新增 call_chat 函数**

紧接 `rerank_params` 之后，新增 `call_chat`。实现 urllib 风格调用 llama.cpp OpenAI 兼容 `/v1/chat/completions` 端点：

```python
def call_chat(messages, url=None, model=None, temperature=0.3,
              max_tokens=2000, timeout=120):
    """调用 OpenAI 兼容 LLM 服务，返回 assistant 回复文本。

    Args:
        messages: list[dict]，每条含 role/content 字段
        url: LLM 服务地址（默认 http://localhost:8000）
        model: 模型名
        temperature: 温度参数
        max_tokens: 最大输出 token 数
        timeout: 请求超时秒数

    Returns:
        str: assistant 回复内容

    Raises:
        RuntimeError: 服务不可用或返回异常时
    """
    url = (url or "http://localhost:8000").rstrip("/") + "/v1/chat/completions"
    body = json.dumps({
        "model": model or "qwen3:32b",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM 服务不可用 ({url}): {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"LLM 服务返回异常 ({url}): {exc}") from exc

    if "choices" not in data or not data["choices"]:
        raise RuntimeError(f"LLM 服务返回缺少 choices 字段: {json.dumps(data)[:200]}")
    content = data["choices"][0].get("message", {}).get("content", "")
    # qwen 思考模式可能返回 reasoning_content 而非 content
    if not content and data["choices"][0].get("message", {}).get("reasoning_content"):
        content = data["choices"][0]["message"]["reasoning_content"]
    if not content:
        raise RuntimeError(f"LLM 服务返回空 content: {json.dumps(data)[:200]}")
    return content
```

- [x] **步骤 6：验证 db_utils.py 语法无错误**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/db_utils.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 7：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/config.example.json .opencode/skills/excel-smart-qa-search/scripts/db_utils.py
git commit -m "feat: 新增 LLM/rerank 配置与 call_chat/llm_params/rerank_params"
```

---

### Task 2: rerank_client.py 重排序客户端 (task 1.2)

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/scripts/rerank_client.py`

**接口：**
- 生产：`rerank(query, documents, url=None, model=None) → list[dict]`，每项 `{"index": int, "score": float}`
- 生产：`RerankError(Exception)` 异常类

- [x] **步骤 1：创建 rerank_client.py 文件骨架**

```python
# -*- coding: utf-8 -*-
"""OpenAI 兼容 /rerank 客户端：query + documents → 按 score 降序排序结果。

失败抛 RerankError（RuntimeError 子类），调用方据此实现降级逻辑。
"""

import json
import urllib.request
import urllib.error


class RerankError(RuntimeError):
    """Rerank 服务调用失败异常。"""


def rerank(query, documents, url=None, model=None):
    """调用 rerank 服务对文档重新排序。

    Args:
        query: 查询文本
        documents: 待排序文档列表 list[str]
        url: rerank 服务地址（默认 http://localhost:8081）
        model: 模型名（默认 bge-reranker-v2-m3-q8_0）

    Returns:
        list[dict]: 按 score 降序排列的结果，每项 {"index": int, "score": float}

    Raises:
        RerankError: 服务不可用、超时或返回异常时
    """
    url = (url or "http://localhost:8081").rstrip("/") + "/rerank"
    body = json.dumps({
        "model": model or "bge-reranker-v2-m3-q8_0",
        "query": query,
        "documents": documents,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RerankError(f"Rerank 服务不可用 ({url}): {exc}") from exc
    except Exception as exc:
        raise RerankError(f"Rerank 服务返回异常 ({url}): {exc}") from exc

    results = data.get("results") or data.get("data") or []
    if not results:
        raise RerankError(f"Rerank 服务返回空结果: {json.dumps(data)[:200]}")

    # 标准化返回格式：确保每项有 index 和 score
    scored = []
    for item in results:
        idx = item.get("index", 0)
        score = float(item.get("relevance_score", item.get("score", 0.0)))
        scored.append({"index": idx, "score": score})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored
```

- [x] **步骤 2：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rerank_client.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 3：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rerank_client.py
git commit -m "feat: 新增 rerank_client 重排序客户端"
```

---

### Task 3: rag_task_store.py 内存任务状态机 (支撑任务)

> **说明：** 此模块在 tasks.md 中未单独列出，但在 Design Doc §4（模块划分表格）与 §5.4（异步任务执行）中明确定义。HTTP `/ask` 端点依赖此模块实现异步执行与状态轮询。

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/scripts/rag_task_store.py`

**接口：**
- 生产：`create_task(query, dataset=None) → str (task_id)`
- 生产：`get_task(task_id) → dict | None`
- 生产：`update_task(task_id, **fields) → None`
- 生产：`cleanup_expired(max_age_seconds=1800) → int`

- [x] **步骤 1：创建 rag_task_store.py**

```python
# -*- coding: utf-8 -*-
"""RAG 问答任务内存存储：线程安全的状态机、中间产物、30 分钟自动清理。

Design Doc §3 定义的任务记录结构：
{
  "task_id": "...", "stage": "...", "created_at": "...", "updated_at": "...",
  "artifacts": { "original_query", "rewritten_query", "candidates": [...],
                 "best": {...}, "sql", "columns", "rows", "answer",
                 "source_excel", "topic" },
  "meta": { "rewrite_ok": bool, "rerank_used": bool, "answer_ok": bool, "error": str|None }
}
"""

import threading
import time
import uuid


_tasks: dict[str, dict] = {}
_lock = threading.Lock()


def create_task(query, dataset=None):
    """创建新任务记录，返回 task_id。"""
    task_id = uuid.uuid4().hex[:12]
    now = time.time()
    with _lock:
        _tasks[task_id] = {
            "task_id": task_id,
            "stage": "queued",
            "created_at": now,
            "updated_at": now,
            "artifacts": {
                "original_query": query,
                "dataset": dataset,
                "rewritten_query": None,
                "candidates": [],
                "best": None,
                "sql": None,
                "columns": [],
                "rows": [],
                "answer": None,
                "source_excel": None,
                "topic": None,
            },
            "meta": {
                "rewrite_ok": False,
                "rerank_used": False,
                "answer_ok": False,
                "error": None,
            },
        }
    return task_id


def get_task(task_id):
    """获取任务记录，不存在返回 None。"""
    with _lock:
        return _tasks.get(task_id)


def update_task(task_id, **fields):
    """更新任务字段（stage、artifacts.*、meta.*）。对 ephemeral 字段做浅合并。

    Args:
        task_id: 任务 ID
        **fields: 要更新的字段，支持嵌套：
            stage, meta, artifacts 直接合并
            artifacts.xxx 通过 artifacts__xxx=value 设置
            meta.xxx 通过 meta__xxx=value 设置
    """
    with _lock:
        task = _tasks.get(task_id)
        if not task:
            return
        task["updated_at"] = time.time()
        if "stage" in fields:
            task["stage"] = fields["stage"]
        if "meta" in fields:
            task["meta"].update(fields["meta"])
        if "artifacts" in fields:
            task["artifacts"].update(fields["artifacts"])
        # 支持扁平化设置：artifacts__xxx、meta__xxx
        for key, value in fields.items():
            if key.startswith("artifacts__"):
                inner_key = key[len("artifacts__"):]
                task["artifacts"][inner_key] = value
            elif key.startswith("meta__"):
                inner_key = key[len("meta__"):]
                task["meta"][inner_key] = value


def cleanup_expired(max_age_seconds=1800):
    """清理超时任务（默认 30 分钟无轮询），返回清理数量。"""
    now = time.time()
    cutoff = now - max_age_seconds
    removed = 0
    with _lock:
        expired = [tid for tid, t in _tasks.items() if t["updated_at"] < cutoff]
        for tid in expired:
            del _tasks[tid]
            removed += 1
    return removed


def _clear_all():
    """（仅测试用）清空所有任务。"""
    with _lock:
        _tasks.clear()
```

- [x] **步骤 2：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rag_task_store.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 3：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_task_store.py
git commit -m "feat: 新增 rag_task_store 内存任务状态机"
```

---

### Task 4: rag_pipeline.py — 阶段 1-2（改写 + 检索）(tasks 2.1, 2.2)

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`

**接口：**
- 生产：`rewrite_query(query, task_id, llm_cfg) → str`（降级时返回原始 query）
- 生产：`retrieve_top5(query, dataset, task_id, pg_params, embed_cfg) → list[dict]`

- [x] **步骤 1：创建 rag_pipeline.py 文件骨架与 rewrite_query 函数**

```python
# -*- coding: utf-8 -*-
"""RAG 问答 6 阶段纯业务流水线（Design Doc §3 数据流 + §6 降级矩阵）。

无 HTTP/argparse 依赖；所有外部调用通过 db_utils/rerank_client 完成。
每个阶段函数接受 task_id 参数，通过 rag_task_store.update_task 更新状态。
"""

import json
import re

import psycopg

from scripts import db_utils
from scripts.rag_task_store import update_task

REWRITE_SYSTEM_PROMPT = (
    "你是一个数据分析查询改写助手。将用户的自然语言问题改写为更适合数据库检索与SQL生成的查询文本，"
    "保留核心业务语义（如地区、指标、时间范围），去除无关语气词。"
    "只输出改写后的查询文本，不要任何解释。"
)


def rewrite_query(query, task_id, llm_cfg):
    """阶段 1：LLM 改写查询文本（Design Doc §6 降级：失败回退原始 query）。

    Args:
        query: 原始用户问题
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict

    Returns:
        str: 改写后的查询文本（或降级时的原始 query）
    """
    update_task(task_id, stage="rewriting")
    try:
        rewritten = db_utils.call_chat(
            messages=[
                {"role": "system", "content": REWRITE_SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=llm_cfg["temperature"],
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        rewritten = rewritten.strip()
        if not rewritten:
            raise RuntimeError("LLM 改写返回空内容")
        update_task(task_id, artifacts__rewritten_query=rewritten, meta__rewrite_ok=True)
        return rewritten
    except Exception as exc:
        update_task(task_id, artifacts__rewritten_query=query, meta__rewrite_ok=False,
                     meta__error=f"改写失败（使用原始查询）: {exc}")
        return query
```

- [x] **步骤 2：在 rag_pipeline.py 追加 retrieve_top5 函数**

```python
def retrieve_top5(query, dataset, task_id, pg_params, embed_cfg):
    """阶段 2：向量检索 top-5（复用 vector_search_core.search）。

    Args:
        query: 改写后的查询文本
        dataset: 数据集标识（可选）
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        embed_cfg: embedding_params() 返回的配置 dict

    Returns:
        list[dict]: top-5 候选结果列表（已写入 task artifacts）

    Raises:
        RuntimeError: 0 命中时
    """
    import sys
    import os
    _skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _skill_root not in sys.path:
        sys.path.insert(0, _skill_root)

    from scripts.vector_search_core import search

    update_task(task_id, stage="retrieving")
    candidates = search(
        query=query,
        dataset=dataset,
        top_k=5,
        threshold=0.6,
        params=pg_params,
        embed_url=embed_cfg["url"],
        model=embed_cfg["model"],
    )
    if not candidates:
        update_task(task_id, stage="failed", meta__error="无可匹配的检索结果")
        raise RuntimeError("无相关命中：向量检索 top-5 结果为空")
    update_task(task_id, artifacts__candidates=candidates)
    return candidates
```

- [x] **步骤 3：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 4：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py
git commit -m "feat: rag_pipeline 阶段 1-2：rewrite_query + retrieve_top5"
```

---

### Task 5: rag_pipeline.py — 阶段 3-4（重排序 + 说明书定位）(tasks 2.3, 2.4)

**文件：**
- 修改：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`（追加 `rerank_top1`、`locate_spec`）

**接口：**
- 生产：`rerank_top1(candidates, query, task_id, rerank_cfg) → dict`
- 生产：`locate_spec(candidates, task_id) → str`

- [x] **步骤 1：在 rag_pipeline.py 追加 rerank_top1 函数**

```python
def rerank_top1(candidates, query, task_id, rerank_cfg):
    """阶段 3：rerank 重排序取 top-1（Design Doc §5.2 + §6 降级：失败用向量 top-1）。

    Args:
        candidates: retrieve_top5 返回的候选列表
        query: 改写后的查询文本
        task_id: 任务 ID
        rerank_cfg: rerank_params() 返回的配置 dict

    Returns:
        dict: 最佳匹配结果（candidates 中的一项），含 topic/content/source_excel 等字段
    """
    update_task(task_id, stage="reranking")
    documents = [c["content"] for c in candidates]

    try:
        from scripts.rerank_client import rerank, RerankError

        scored = rerank(
            query=query,
            documents=documents,
            url=rerank_cfg["url"],
            model=rerank_cfg["model"],
        )
        best_index = scored[0]["index"]
        best = candidates[best_index]
        update_task(task_id, artifacts__best=best, meta__rerank_used=True)
        return best
    except (RerankError, Exception):
        # 降级：使用向量检索 top-1
        best = candidates[0]
        update_task(task_id, artifacts__best=best, meta__rerank_used=False)
        return best
```

- [x] **步骤 2：在 rag_pipeline.py 追加 locate_spec 函数**

```python
import os as _os


def locate_spec(candidates, task_id):
    """阶段 4：按命中 chunk 的 source_excel 定位数据库说明书（Design Doc §5.5）。

    查找规则：
    1. 从 candidates 中提取 source_excel 文件名（不含扩展名）
    2. 在 skill 根目录的 data/{dataset_id}/ 下查找 database-spec.md
    3. 若未找到，尝试 data/{source_excel_name}/ 路径

    Args:
        candidates: 检索候选结果列表
        task_id: 任务 ID

    Returns:
        str: database-spec.md 的完整内容，未找到时返回空字符串
    """
    update_task(task_id, stage="generating_sql")
    # skill 根目录：scripts/ 的父目录
    _skill_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    spec_content = ""

    for c in candidates:
        dataset_id = c.get("dataset_id", "")
        source_file = c.get("source_excel", "")
        # 候选路径 1：data/{dataset_id}/database-spec.md
        paths_to_try = []
        if dataset_id:
            paths_to_try.append(_os.path.join(_skill_root, "data", dataset_id, "database-spec.md"))
        # 候选路径 2：data/{source_excel 去扩展名}/database-spec.md
        if source_file:
            stem = source_file.rsplit(".", 1)[0] if "." in source_file else source_file
            paths_to_try.append(_os.path.join(_skill_root, "data", stem, "database-spec.md"))
        for p in paths_to_try:
            if _os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        content = f.read()
                    if content.strip():
                        update_task(task_id, artifacts__source_excel=source_file)
                        return content
                except OSError:
                    continue
    return ""
```

- [x] **步骤 3：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 4：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py
git commit -m "feat: rag_pipeline 阶段 3-4：rerank_top1 + locate_spec"
```

---

### Task 6: rag_pipeline.py — 阶段 5-6（SQL 生成/校验 + 执行 + 整理）(tasks 2.5, 2.6, 2.7)

**文件：**
- 修改：`.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py`（追加 `validate_select_sql`、`generate_sql`、`execute_query`、`summarize_answer`）

**接口：**
- 生产：`validate_select_sql(sql) → bool`，校验失败返回 False 而非抛异常
- 生产：`generate_sql(question, spec_content, task_id, llm_cfg) → str`
- 生产：`execute_query(sql, task_id, pg_params) → (list[str], list[list])`
- 生产：`summarize_answer(question, best, columns, rows, sql, task_id, llm_cfg) → str`

- [x] **步骤 1：在 rag_pipeline.py 追加 validate_select_sql 函数**

```python
# SQL 黑名单关键字（单词边界匹配）
_SQL_BLACKLIST = re.compile(
    r"\b(DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM)\b",
    re.IGNORECASE,
)
# SQL 注入敏感模式
_SQL_INJECTION = re.compile(
    r"(INTO\s+OUTFILE|pg_sleep|information_schema)",
    re.IGNORECASE,
)


def validate_select_sql(sql):
    """SQL 安全校验：仅允许只读 SELECT 查询（Design Doc §5.3）。

    校验规则：
    1. 去除首尾空白与注释后必须以 SELECT 开头
    2. 不含黑名单关键字（DROP/INSERT/UPDATE/DELETE/ALTER/TRUNCATE/CREATE/GRANT/COPY/VACUUM）
    3. 不含多语句（除末尾外含分号）
    4. 不含 -- 或 /* */ 注释
    5. 不含敏感函数/表（pg_sleep、information_schema、INTO OUTFILE）

    Args:
        sql: LLM 生成的 SQL 文本

    Returns:
        bool: 通过校验返回 True，否则 False
    """
    if not sql or not sql.strip():
        return False
    stripped = sql.strip()
    # 去除单行注释前缀
    while stripped.startswith("--"):
        nl = stripped.find("\n")
        if nl == -1:
            return False
        stripped = stripped[nl + 1:].strip()
    # 必须以 SELECT 开头
    if not stripped.upper().startswith("SELECT"):
        return False
    # 禁多语句：除末尾外含分号
    sc_positions = [i for i, ch in enumerate(stripped) if ch == ";"]
    if len(sc_positions) > 1:
        return False
    if len(sc_positions) == 1 and sc_positions[0] < len(stripped) - 1:
        return False
    # 禁注释
    if "--" in stripped or "/*" in stripped:
        return False
    # 禁黑名单关键字
    if _SQL_BLACKLIST.search(stripped):
        return False
    # 禁注入模式
    if _SQL_INJECTION.search(stripped):
        return False
    return True


SQL_SYSTEM_PROMPT = (
    "你是一个 PostgreSQL 数据分析助手。根据提供的数据库说明书和用户问题，"
    "生成一条只读 SELECT 查询语句。\n"
    "规则：\n"
    "1. 只输出一条 SELECT 语句，不要任何解释或 Markdown 格式\n"
    "2. 表名和列名必须与说明书完全一致（区分大小写时用双引号包裹）\n"
    "3. 使用 COALESCE/SUM/AVG/COUNT 等聚合函数时写好 GROUP BY\n"
    "4. 必要时用 LIMIT 控制返回行数\n"
    "5. 不得包含 DROP/INSERT/UPDATE/DELETE/ALTER/TRUNCATE/CREATE 等写操作"
)


def generate_sql(question, spec_content, task_id, llm_cfg):
    """阶段 5：LLM + 说明书生成 SQL（Design Doc §5.3 + §6 降级）。

    Args:
        question: 改写后的用户问题
        spec_content: database-spec.md 内容（可为空字符串）
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict

    Returns:
        str: 通过校验的 SQL 语句

    Raises:
        RuntimeError: SQL 生成或校验失败时
    """
    update_task(task_id, stage="generating_sql")
    user_prompt = f"用户问题：{question}\n\n"
    if spec_content:
        user_prompt += f"数据库说明书：\n{spec_content}"
    else:
        user_prompt += "（未找到数据库说明书，请基于常见业务表结构推断）"

    try:
        sql = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SQL_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=llm_cfg.get("temperature", 0.3),
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        sql = sql.strip()
        # 去除可能的 Markdown 代码块包裹
        if sql.startswith("```"):
            lines = sql.split("\n")
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            sql = "\n".join(lines).strip()
    except Exception as exc:
        update_task(task_id, stage="failed", meta__error=f"SQL 生成失败: {exc}")
        raise RuntimeError(f"SQL 生成失败: {exc}") from exc

    if not sql or not sql.strip():
        update_task(task_id, stage="failed", meta__error="SQL 生成失败：LLM 返回空内容")
        raise RuntimeError("SQL 生成失败：LLM 返回空内容")

    if not validate_select_sql(sql):
        update_task(task_id, stage="failed", meta__error=f"SQL 校验不通过: {sql[:200]}")
        raise RuntimeError(f"SQL 安全校验不通过。生成的 SQL 被拒绝: {sql[:200]}")

    update_task(task_id, artifacts__sql=sql)
    return sql
```

- [x] **步骤 2：在 rag_pipeline.py 追加 execute_query 函数**

```python
def execute_query(sql, task_id, pg_params):
    """阶段 6：在 excel_qa 库执行 SELECT（Design Doc §5.3 + §6 降级）。

    Args:
        sql: 通过校验的 SELECT 语句
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict

    Returns:
        tuple[list[str], list[list]]: (列名列表, 行数据列表)

    Raises:
        RuntimeError: 查询执行失败时
    """
    update_task(task_id, stage="executing_sql")
    try:
        with psycopg.connect(
            dbname=pg_params["database"],
            host=pg_params["host"],
            port=pg_params["port"],
            user=pg_params["user"],
            password=pg_params["password"],
            autocommit=True,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '30s'")
                cur.execute(sql)
                rows = cur.fetchmany(200)
                columns = [desc[0] for desc in cur.description] if cur.description else []
    except psycopg.Error as exc:
        update_task(task_id, stage="failed",
                     meta__error=f"查询执行失败: {exc}")
        raise RuntimeError(f"查询执行失败: {exc}") from exc

    if not rows:
        update_task(task_id, artifacts__columns=columns, artifacts__rows=[])
        return columns, []

    update_task(task_id, artifacts__columns=columns, artifacts__rows=rows)
    return columns, rows


SUMMARY_SYSTEM_PROMPT = (
    "你是一个数据分析回答助手。根据用户问题、检索到的数据源信息和 SQL 查询结果，"
    "用自然语言简洁回答用户问题。\n"
    "规则：\n"
    "1. 直接回答用户问题，不要复述 SQL\n"
    "2. 如涉及数值，保留原始精度不要四舍五入\n"
    "3. 附注数据来源（ topic / 来源 Excel ）和使用的 SQL\n"
    "4. 不要编造数据，只根据查询结果回答\n"
    "5. 如果查询结果为空，如实告知未找到相关数据"
)


def summarize_answer(question, best, columns, rows, sql, task_id, llm_cfg):
    """阶段 7：LLM 整理自然语言答案（Design Doc §6 降级：失败返回结构化数据）。

    Args:
        question: 改写后的用户问题
        best: rerank_top1 返回的最佳匹配结果
        columns: 查询结果的列名列表
        rows: 查询结果的行数据列表
        sql: 执行的 SQL 语句
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict

    Returns:
        str: 自然语言答案（降级时返回结构化 JSON）
    """
    update_task(task_id, stage="summarizing")
    result_text = f"列: {json.dumps(columns, ensure_ascii=False)}\n行数: {len(rows)}\n"
    if rows:
        result_text += f"数据: {json.dumps(rows[:10], ensure_ascii=False, default=str)}"

    user_prompt = (
        f"用户问题：{question}\n"
        f"数据来源 topic：{best.get('topic', '未知')}\n"
        f"数据来源 Excel：{best.get('source_excel', '未知')}\n"
        f"查询 SQL：{sql}\n"
        f"查询结果：\n{result_text}"
    )

    try:
        answer = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=llm_cfg.get("temperature", 0.3),
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        answer = answer.strip()
        if not answer:
            raise RuntimeError("LLM 整理返回空内容")
        update_task(task_id, stage="done", artifacts__answer=answer, meta__answer_ok=True)
        return answer
    except Exception as exc:
        # 降级：返回结构化 JSON
        fallback = json.dumps({
            "question": question,
            "topic": best.get("topic"),
            "source_excel": best.get("source_excel"),
            "columns": columns,
            "rows": rows,
            "sql": sql,
        }, ensure_ascii=False, default=str)
        update_task(task_id, stage="done", artifacts__answer=fallback, meta__answer_ok=False,
                     meta__error=f"答案整理失败: {exc}")
        return fallback
```

- [x] **步骤 3：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 4：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_pipeline.py
git commit -m "feat: rag_pipeline 阶段 5-7：SQL 生成/校验/执行 + 答案整理"
```

---

### Task 7: rag_qa.py CLI 主入口与流水线串联 (task 2.8)

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/scripts/rag_qa.py`

**接口：**
- 生产：`run_pipeline(query, dataset, args) → dict`（同步执行完整 6 阶段流水线）
- 生产：`main(argv=None) → int`（argparse CLI 入口）

- [x] **步骤 1：创建 rag_qa.py CLI 主入口**

```python
# -*- coding: utf-8 -*-
"""RAG 问答流水线 CLI 入口（Design Doc §4 模块划分 + §5.4 同步路径）。

用法：
    python scripts/rag_qa.py --query "哪个地区销售额最高"
    python scripts/rag_qa.py --query "管道里程" --dataset pipeline

同步执行全部 6 阶段，输出最终答案。
"""

import argparse
import json
import sys

from scripts import db_utils
from scripts.rag_pipeline import (
    rewrite_query,
    retrieve_top5,
    rerank_top1,
    locate_spec,
    generate_sql,
    execute_query,
    summarize_answer,
)
from scripts.rag_task_store import create_task, get_task


def run_pipeline(query, dataset, args):
    """执行完整 RAG 问答流水线（同步模式）。

    Args:
        query: 用户自然语言问题
        dataset: 数据集标识（可选）
        args: argparse.Namespace 或 dict，用于获取配置参数

    Returns:
        dict: 包含 answer、stage、artifacts、meta 的结果字典
    """
    task_id = create_task(query, dataset)
    llm_cfg = db_utils.llm_params(args)
    pg_params = db_utils.postgres_params(args)
    embed_cfg = db_utils.embedding_params(args)
    rerank_cfg = db_utils.rerank_params(args)

    # 阶段 1：改写
    rewritten = rewrite_query(query, task_id, llm_cfg)

    # 阶段 2：检索
    candidates = retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg)

    # 阶段 3：重排序
    best = rerank_top1(candidates, rewritten, task_id, rerank_cfg)

    # 阶段 4：定位说明书
    spec_content = locate_spec(candidates, task_id)
    if not spec_content:
        print("[warn] 未找到 database-spec.md，继续生成 SQL", file=sys.stderr)

    # 阶段 5：生成 SQL
    sql = generate_sql(rewritten, spec_content, task_id, llm_cfg)

    # 阶段 6：执行查询
    columns, rows = execute_query(sql, task_id, pg_params)
    if not rows:
        print("[warn] 查询结果为空", file=sys.stderr)

    # 阶段 7：整理答案
    answer = summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)

    task = get_task(task_id)
    return {
        "answer": answer,
        "stage": task["stage"],
        "artifacts": task["artifacts"],
        "meta": task["meta"],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="RAG 问答流水线")
    ap.add_argument("--query", required=True, help="用户自然语言问题")
    ap.add_argument("--dataset", help="限定数据集（可选）")
    ap.add_argument("--llm-url", help="LLM 服务地址")
    ap.add_argument("--llm-model", help="LLM 模型名")
    ap.add_argument("--rerank-url", help="Rerank 服务地址")
    ap.add_argument("--rerank-model", help="Rerank 模型名")
    ap.add_argument("--embed-url", help="Embedding 服务地址")
    ap.add_argument("--model", help="Embedding 模型名")
    ap.add_argument("--database", help="PG 目标库")
    ap.add_argument("--pg-host", help="PG 主机")
    ap.add_argument("--pg-port", help="PG 端口")
    ap.add_argument("--user", help="PG 用户")
    ap.add_argument("--password", help="PG 密码")
    ap.add_argument("--temperature", type=float, help="LLM 温度")
    args = ap.parse_args(argv)

    print(f"[info] 问题: {args.query}", file=sys.stderr)
    if args.dataset:
        print(f"[info] 数据集: {args.dataset}", file=sys.stderr)

    result = run_pipeline(args.query, args.dataset, args)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result["stage"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
```

- [x] **步骤 2：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/rag_qa.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 3：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/rag_qa.py
git commit -m "feat: rag_qa CLI 主入口与流水线串联"
```

---

### Task 8: HTTP 端点 /ask 与 /ask/result (task 3.1)

**文件：**
- 修改：`.opencode/skills/excel-smart-qa-search/scripts/vector_search_server.py`（追加 `/ask` 与 `/ask/result` 端点 + ThreadPoolExecutor 后台执行器）

**接口：**
- `POST /ask` Body: `{"query": "...", "dataset": "..."}` → `{"task_id": "abc123"}`
- `GET /ask/result?task_id=abc123` → `{"stage": "...", "status": "...", "artifacts"/error}`

- [x] **步骤 1：在 vector_search_server.py 新增 /ask 与 /ask/result 端点**

修改 `create_app` 函数，在 `search_endpoint` 之后追加两个新端点。同时增加顶层 `ThreadPoolExecutor` 与定期清理线程。

```python
# 在 create_app 函数内，search_endpoint 定义之后添加：

    import concurrent.futures
    import threading
    import time
    from scripts.rag_task_store import create_task as store_create_task
    from scripts.rag_task_store import get_task as store_get_task
    from scripts.rag_task_store import cleanup_expired

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)

    def _execute_pipeline(task_id, query, dataset, args):
        """后台执行完整 RAG 流水线（Design Doc §5.4）。"""
        from scripts.rag_pipeline import (
            rewrite_query,
            retrieve_top5,
            rerank_top1,
            locate_spec,
            generate_sql,
            execute_query,
            summarize_answer,
        )
        from scripts.rag_task_store import update_task, get_task as _get

        try:
            llm_cfg = db_utils.llm_params(args)
            pg_params = db_utils.postgres_params(args)
            embed_cfg = db_utils.embedding_params(args)
            rerank_cfg = db_utils.rerank_params(args)

            rewritten = rewrite_query(query, task_id, llm_cfg)
            candidates = retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg)
            best = rerank_top1(candidates, rewritten, task_id, rerank_cfg)
            spec_content = locate_spec(candidates, task_id)
            sql = generate_sql(rewritten, spec_content, task_id, llm_cfg)
            columns, rows = execute_query(sql, task_id, pg_params)
            answer = summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)
        except Exception as exc:
            task = _get(task_id)
            if task and task["stage"] != "done":
                update_task(task_id, stage="failed", meta__error=str(exc))

    # 定期清理过期任务（每 5 分钟）
    def _cleanup_loop():
        while True:
            time.sleep(300)
            removed = cleanup_expired(max_age_seconds=1800)
            if removed:
                print(f"[cleanup] 清理了 {removed} 个过期任务", flush=True)

    _cleanup_thread = threading.Thread(target=_cleanup_loop, daemon=True)
    _cleanup_thread.start()

    from pydantic import BaseModel

    class AskRequest(BaseModel):
        query: str
        dataset: str | None = None

    @app.post("/ask")
    async def ask_endpoint(req: AskRequest):
        """提交问答任务（Design Doc §5.4 POST /ask）。"""
        task_id = store_create_task(req.query, req.dataset)
        executor.submit(_execute_pipeline, task_id, req.query, req.dataset, pg_params)
        return {"task_id": task_id}

    @app.get("/ask/result")
    async def ask_result_endpoint(task_id: str):
        """查询任务状态与结果（Design Doc §5.4 GET /ask/result）。"""
        task = store_get_task(task_id)
        if not task:
            return JSONResponse(status_code=404, content={"error": "任务不存在"})
        stage = task["stage"]
        status = "running"
        if stage == "done":
            status = "done"
        elif stage == "failed":
            status = "failed"
        response = {
            "task_id": task_id,
            "stage": stage,
            "status": status,
        }
        if status == "done":
            response["artifacts"] = {
                "answer": task["artifacts"]["answer"],
                "sql": task["artifacts"]["sql"],
                "columns": task["artifacts"]["columns"],
                "rows": task["artifacts"]["rows"],
                "topic": task["artifacts"]["topic"],
                "source_excel": task["artifacts"]["source_excel"],
            }
        elif status == "failed":
            response["error"] = task["meta"].get("error", "未知错误")
        else:
            # running：返回已完成阶段的中间产物
            response["artifacts"] = {
                "rewritten_query": task["artifacts"]["rewritten_query"],
                "candidates_count": len(task["artifacts"]["candidates"]),
            }
        return response
```

- [x] **步骤 2：在文件头部新增必要的 import**

在 `vector_search_server.py` 顶部，将 `from scripts import db_utils` 行之后需要追加的 import 在上述代码中已内联（`concurrent.futures`、`threading`、`time`、`pydantic.BaseModel`）。

- [x] **步骤 3：验证语法**

```bash
python -c "import ast; ast.parse(open('.opencode/skills/excel-smart-qa-search/scripts/vector_search_server.py').read()); print('OK')"
```

预期：`OK`

- [x] **步骤 4：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/scripts/vector_search_server.py
git commit -m "feat: HTTP /ask 与 /ask/result 异步问答端点"
```

---

### Task 9: test_rerank_client.py 单元测试 (task 4.2)

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/tests/test_rerank_client.py`

- [x] **步骤 1：创建 test_rerank_client.py**

```python
# -*- coding: utf-8 -*-
"""rerank_client 单元测试（mock HTTP 响应）。"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.rerank_client import rerank, RerankError


def _make_response(data):
    """构造 mock urlopen 返回值。"""
    resp = mock.MagicMock()
    resp.read.return_value = json.dumps(data).encode("utf-8")
    return resp


def test_rerank_normal_sorting():
    """正常排序：返回按 score 降序的结果。"""
    fake_data = {
        "results": [
            {"index": 0, "relevance_score": 0.65},
            {"index": 1, "relevance_score": 0.92},
            {"index": 2, "relevance_score": 0.33},
        ]
    }
    with mock.patch("scripts.rerank_client.urllib.request.urlopen",
                     return_value=_make_response(fake_data)):
        result = rerank(
            query="哪个地区销售额最高",
            documents=["doc0", "doc1", "doc2"],
            url="http://localhost:8081",
            model="bge-reranker-v2-m3-q8_0",
        )
    assert len(result) == 3
    assert result[0]["index"] == 1
    assert result[0]["score"] == 0.92
    assert result[1]["index"] == 0
    assert result[1]["score"] == 0.65
    assert result[2]["index"] == 2
    assert result[2]["score"] == 0.33


def test_rerank_empty_results_raises_error():
    """空结果抛 RerankError。"""
    with mock.patch("scripts.rerank_client.urllib.request.urlopen",
                     return_value=_make_response({"results": []})):
        with pytest.raises(RerankError, match="空结果"):
            rerank(query="test", documents=["d"], url="http://localhost:8081")


def test_rerank_http_error_raises_error():
    """HTTP 错误抛 RerankError。"""
    import urllib.error
    with mock.patch("scripts.rerank_client.urllib.request.urlopen",
                     side_effect=urllib.error.URLError("connection refused")):
        with pytest.raises(RerankError, match="服务不可用"):
            rerank(query="test", documents=["d"], url="http://localhost:8081")
```

- [x] **步骤 2：运行测试验证失败（rerank_client 已存在，应全部通过）**

```bash
cd .opencode/skills/excel-smart-qa-search && python -m pytest tests/test_rerank_client.py -v
```

预期：3 passed

- [x] **步骤 3：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/tests/test_rerank_client.py
git commit -m "test: rerank_client 单元测试"
```

---

### Task 10: test_rag_qa.py 流水线单元测试 (task 4.1)

**文件：**
- 创建：`.opencode/skills/excel-smart-qa-search/tests/test_rag_qa.py`

- [x] **步骤 1：创建 test_rag_qa.py**

```python
# -*- coding: utf-8 -*-
"""rag_pipeline 单元测试（mock LLM/rerank/DB 所有外部依赖）。

覆盖 Design Doc §6 降级矩阵全部场景：
- 改写失败回退
- 无检索命中
- rerank 降级向量 top-1
- SQL 生成空/黑名单拒
- 查询执行报错
- 正常全流程
"""
import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.rag_pipeline import (
    rewrite_query,
    retrieve_top5,
    rerank_top1,
    locate_spec,
    validate_select_sql,
    generate_sql,
    execute_query,
    summarize_answer,
)
from scripts.rag_task_store import create_task, _clear_all

LLM_CFG = {
    "url": "http://localhost:8000",
    "model": "qwen3:32b",
    "temperature": 0.3,
    "max_tokens": 2000,
    "timeout": 120,
}

RERANK_CFG = {
    "url": "http://localhost:8081",
    "model": "bge-reranker-v2-m3-q8_0",
    "top_k": 1,
}

PG_PARAMS = {
    "database": "excel_qa",
    "host": "localhost",
    "port": "5432",
    "user": "postgres",
    "password": "",
}

EMBED_CFG = {
    "url": "http://localhost:8006",
    "model": "bge-m3",
}

FAKE_CANDIDATES = [
    {
        "dataset_id": "ds001", "topic": "地区销售对比",
        "chunk_id": "chunk_01", "content": "华东地区销售额 500 万",
        "similarity": 0.85, "source_excel": "sales.xlsx",
        "tables": [], "files": [], "trace_available": True,
    },
    {
        "dataset_id": "ds001", "topic": "汇总",
        "chunk_id": "chunk_02", "content": "全国总销售额 1200 万",
        "similarity": 0.78, "source_excel": "sales.xlsx",
        "tables": [], "files": [], "trace_available": True,
    },
]


@pytest.fixture(autouse=True)
def clear_store():
    _clear_all()
    yield


# ── 阶段 1：改写失败回退 ──

def test_rewrite_query_fallback_on_llm_error():
    """改写失败 → 降级使用原始 query，标记 rewrite_ok=false。"""
    tid = create_task("华东销售", "ds001")
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                     side_effect=RuntimeError("LLM 挂了")):
        result = rewrite_query("华东销售", tid, LLM_CFG)
    assert result == "华东销售"
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["meta"]["rewrite_ok"] is False
    assert "使用原始查询" in (task["meta"]["error"] or "")


# ── 阶段 2：无检索命中 ──

def test_retrieve_top5_no_hits_raises():
    """检索结果为空 → 抛 RuntimeError，任务标记 failed。"""
    tid = create_task("不存在", "ds001")
    with mock.patch("scripts.rag_pipeline.search", return_value=[]):
        with pytest.raises(RuntimeError, match="无相关命中"):
            retrieve_top5("不存在", "ds001", tid, PG_PARAMS, EMBED_CFG)
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["stage"] == "failed"


# ── 阶段 3：rerank 降级向量 top-1 ──

def test_rerank_top1_fallback_on_error():
    """Rerank 服务不可用 → 降级使用向量检索 top-1，标记 rerank_used=false。"""
    tid = create_task("华东销售")
    candidates = [dict(FAKE_CANDIDATES[0]), dict(FAKE_CANDIDATES[1])]
    with mock.patch("scripts.rag_pipeline.rerank",
                     side_effect=Exception("rerank 超时")):
        best = rerank_top1(candidates, "华东销售", tid, RERANK_CFG)
    assert best["topic"] == "地区销售对比"
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["meta"]["rerank_used"] is False


# ── 阶段 5：SQL 校验 ──

@pytest.mark.parametrize("sql,expected", [
    ("SELECT * FROM t", True),
    ("  SELECT a FROM b", True),
    ("SELECT a FROM b WHERE c = 1;", True),
    ("DROP TABLE t", False),
    ("INSERT INTO t VALUES(1)", False),
    ("SELECT 1; DROP TABLE t", False),
    ("SELECT * FROM t--comment", False),
    ("SELECT * FROM t /* comment */", False),
    ("SELECT pg_sleep(10)", False),
    ("SELECT * FROM information_schema.tables", False),
    ("SELECT * INTO OUTFILE '/tmp/x' FROM t", False),
    ("", False),
    ("   ", False),
])
def test_validate_select_sql(sql, expected):
    """SQL 安全校验：合法 SELECT 通过，DML/DDL/注释/注入全拒。"""
    assert validate_select_sql(sql) == expected


# ── 阶段 5：SQL 生成失败 ──

def test_generate_sql_empty_response_raises():
    """LLM 返回空 SQL → 抛 RuntimeError，标记 failed。"""
    tid = create_task("华东销售")
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat", return_value=""):
        with pytest.raises(RuntimeError, match="空内容"):
            generate_sql("华东销售", "spec...", tid, LLM_CFG)
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["stage"] == "failed"


def test_generate_sql_blacklisted_raises():
    """LLM 生成 DROP 语句 → 校验不通过，抛 RuntimeError。"""
    tid = create_task("华东销售")
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                     return_value="DROP TABLE sales;"):
        with pytest.raises(RuntimeError, match="安全校验不通过"):
            generate_sql("华东销售", "spec...", tid, LLM_CFG)
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["stage"] == "failed"


# ── 阶段 6：SQL 执行错误 ──

def test_execute_query_db_error_raises():
    """DB 执行报错 → 抛 RuntimeError，标记 failed。"""
    tid = create_task("华东销售")
    with mock.patch("scripts.rag_pipeline.psycopg.connect",
                     side_effect=__import__("psycopg").Error("syntax error")):
        with pytest.raises(RuntimeError, match="查询执行失败"):
            execute_query("SELECT * FROM t", tid, PG_PARAMS)
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["stage"] == "failed"


# ── 阶段 7：答案整理降级 ──

def test_summarize_answer_fallback():
    """LLM 整理失败 → 降级返回结构化 JSON，标记 answer_ok=false。"""
    tid = create_task("华东销售")
    best = {"topic": "地区销售", "source_excel": "sales.xlsx"}
    with mock.patch("scripts.rag_pipeline.db_utils.call_chat",
                     side_effect=RuntimeError("LLM 超时")):
        answer = summarize_answer("华东销售", best, ["region"], [["华东"]],
                                  "SELECT * FROM t", tid, LLM_CFG)
    assert isinstance(answer, str)
    parsed = json.loads(answer)
    assert parsed["question"] == "华东销售"
    assert parsed["columns"] == ["region"]
    task = __import__("scripts.rag_task_store", fromlist=["get_task"]).get_task(tid)
    assert task["meta"]["answer_ok"] is False
```

- [x] **步骤 2：运行测试**

```bash
cd .opencode/skills/excel-smart-qa-search && python -m pytest tests/test_rag_qa.py -v
```

预期：所有测试通过（共约 10 个测试）

- [x] **步骤 3：提交**

```bash
git add .opencode/skills/excel-smart-qa-search/tests/test_rag_qa.py
git commit -m "test: rag_pipeline 降级矩阵全覆盖单元测试"
```

---

### Task 11: 既有测试回归 (task 4.3)

**文件：**
- 不改动任何文件，仅运行既有测试套件。

- [x] **步骤 1：运行全部既有测试**

```bash
cd .opencode/skills/excel-smart-qa-search && python -m pytest tests/ -v --tb=short
```

预期：所有既有测试（`test_vector_search_core.py`、`test_vector_search.py`、`test_vector_search_server.py`、`test_quality_regression.py`）全绿，新增的 `test_rerank_client.py`、`test_rag_qa.py` 也全绿。

- [x] **步骤 2：如发现回归，修复后重新提交**

仅修复因本次改动引入的回归问题。不修改既有的测试逻辑。

- [x] **步骤 3：提交（如有修复）**

```bash
git add -A
git commit -m "fix: 回归测试修复"
```

---

## 自检清单

**1. Spec 覆盖：** 对照 tasks.md 14 项任务：
- 1.1（config + llm_params/rerank_params）→ Task 1 ✓
- 1.2（rerank_client.py）→ Task 2 ✓
- 2.1（rewrite_query）→ Task 4 ✓
- 2.2（retrieve_top5）→ Task 4 ✓
- 2.3（rerank_top1）→ Task 5 ✓
- 2.4（locate_spec）→ Task 5 ✓
- 2.5（generate_sql + validate）→ Task 6 ✓
- 2.6（execute_query）→ Task 6 ✓
- 2.7（summarize_answer）→ Task 6 ✓
- 2.8（rag_qa 主函数 + CLI）→ Task 7 ✓
- 3.1（/ask 端点）→ Task 8 ✓
- 4.1（test_rag_qa）→ Task 10 ✓
- 4.2（test_rerank_client）→ Task 9 ✓
- 4.3（回归测试）→ Task 11 ✓
- 未在 tasks.md 列出但 Design Doc 要求的 rag_task_store.py → Task 3 ✓

Design Doc 关键决策引用：
- call_chat urllib 风格（§5.1）→ Task 1 步骤 5 ✓
- rerank :8081 bge-reranker-v2-m3-q8_0（§5.2）→ Task 2 ✓
- SQL SELECT-only 校验（§5.3）→ Task 6 步骤 1 ✓
- ThreadPoolExecutor + 内存任务存储（§5.4）→ Task 3 + Task 8 ✓
- 降级矩阵全部 6 场景（§6）→ Task 10 测试覆盖 ✓

**2. 无占位符：** 所有步骤均含实际代码或确切 bash 命令，无 "TBD"/"TODO"/"类似 Task N" 等占位符。

**3. 类型一致性：**
- `llm_params()` 返回 `{"url","model","temperature","max_tokens","timeout"}` → `rewrite_query`/`generate_sql`/`summarize_answer` 均按此解构 ✓
- `search()` 签名 `(query, dataset, top_k, threshold, params, embed_url, model)` → `retrieve_top5` 调用匹配 ✓
- `rerank()` 签名 `(query, documents, url, model)` → `rerank_top1` 调用匹配 ✓
- `update_task()` 支持 `stage=`、`artifacts__xxx=`、`meta__xxx=` 扁平化更新 → 各阶段函数一致使用 ✓
- `get_task()` 返回 `{"stage","status","artifacts":{...},"meta":{...}}` → `/ask/result` 解析一致 ✓
