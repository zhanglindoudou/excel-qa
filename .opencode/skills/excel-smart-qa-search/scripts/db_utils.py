# -*- coding: utf-8 -*-
"""PostgreSQL/MinIO 落地公共工具：dataset_id 规范化、SQL schema 限定、连接参数解析。

配置优先级（统一）：CLI 参数 > 环境变量 > config.json > 内置默认值
空串视为未配置，自动 fallback 到下一优先级。
config.json 不存在/坏 JSON/无对应段 → 返回 {}，继续 fallback。
"""

import json
import os
import re

import psycopg
import urllib.request
import urllib.error

MAX_IDENTIFIER_BYTES = 63

_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json"
)
_config_cache = None

# datasets-mapping.json 路径（data/ 目录）
_MAPPING_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "data", "datasets-mapping.json",
)
_mapping_cache = None


def load_config():
    """读取 skill 根目录 config.json（连接凭据集中配置）。

    安全：文件不存在/坏 JSON → 返回 {}，不抛异常。
    """
    global _config_cache
    if _config_cache is None:
        _config_cache = {}
        if os.path.exists(_CONFIG_PATH):
            try:
                with open(_CONFIG_PATH, encoding="utf-8") as f:
                    _config_cache = json.load(f)
            except (OSError, ValueError):
                _config_cache = {}
    return _config_cache


def load_dataset_mapping():
    """读取 data/datasets-mapping.json（中文名 → 英文名映射）。

    查找路径（按优先级）：
    1. 环境变量 ASSETS_DIR/datasets-mapping.json（容器内 /assets/）
    2. 相对路径 data/datasets-mapping.json（从 skill 根推导 repo 根）

    安全：文件不存在/坏 JSON → 返回 {}。
    """
    global _mapping_cache
    if _mapping_cache is None:
        _mapping_cache = {}
        paths = [_MAPPING_PATH]
        assets_dir = os.environ.get("ASSETS_DIR", "")
        if assets_dir:
            paths.insert(0, os.path.join(assets_dir, "datasets-mapping.json"))
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        _mapping_cache = json.load(f)
                    break
                except (OSError, ValueError):
                    pass
    return _mapping_cache


def dataset_name_en(cn_name: str) -> str:
    """中文数据集名 → 英文名（从映射表读取）。
    无映射时返回 None，调用方自行 fallback。
    """
    m = load_dataset_mapping().get(cn_name)
    if m and m.get("en"):
        return m["en"]
    return None


def normalize_dataset_id(name):
    """数据集名 → PostgreSQL schema 标识符。

    优先使用 datasets-mapping.json 中的英文名；
    无映射时回退到原有逻辑（小写+下划线规范化，保留 CJK）。
    """
    en = dataset_name_en(name)
    if en:
        s = en.lower()
    else:
        s = name.lower()
        s = re.sub(r"([0-9a-zA-Z])([一-鿿])", r"\1_\2", s)
        s = re.sub(r"([一-鿿])([0-9a-zA-Z])", r"\1_\2", s)
    s = re.sub(r"[^0-9a-zA-Z一-鿿]", "_", s)
    while len(s.encode("utf-8")) > MAX_IDENTIFIER_BYTES:
        s = s[:-1]
    if s[:1].isdigit() or s[:1] == "_":
        s = "ds_" + s
    return s


def _quoted(parts):
    """将 schema.table 各部分用双引号包裹（中文/大写标识符必需）。"""
    return ".".join('"%s"' % p for p in parts)


def qualify_create_sql(create_sql, schema):
    """把 CREATE TABLE IF NOT EXISTS <表名> 重写为 <schema>.<表名>，并对列名加双引号。"""
    m = re.search(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([^\s(]+)", create_sql, re.IGNORECASE)
    if not m:
        raise ValueError(f"无法解析 create_sql 表名: {create_sql[:80]}")
    table = m.group(1)
    qualified = _quoted([schema, table])
    sql = create_sql.replace(m.group(0), f"CREATE TABLE IF NOT EXISTS {qualified}", 1)

    paren_start = sql.index("(")
    depth = 0
    paren_end = None
    for i in range(paren_start, len(sql)):
        if sql[i] == "(":
            depth += 1
        elif sql[i] == ")":
            depth -= 1
            if depth == 0:
                paren_end = i
                break
    if paren_end is None:
        return sql
    body = sql[paren_start + 1 : paren_end]
    quoted_body = re.sub(
        r"^(\s*)([^\s\"]\S*)(\s+\w)", r'\1"\2"\3', body, flags=re.MULTILINE
    )
    return sql[: paren_start + 1] + quoted_body + sql[paren_end:]


def qualify_index_sql(stmt, schema):
    """把索引语句中的 ON <表名> 重写为 ON <schema>.<表名>，并对列名加双引号。"""
    m = re.search(r"\bON\s+([^\s(]+)", stmt, re.IGNORECASE)
    if not m:
        raise ValueError(f"无法解析索引语句表名: {stmt[:80]}")
    table = m.group(1)
    stmt = stmt.replace(m.group(0), f"ON {_quoted([schema, table])}", 1)

    col_m = re.search(r"\(([^()]*)\)\s*;?\s*$", stmt)
    if col_m:
        inner = col_m.group(1)
        parts = [p.strip() for p in inner.split(",")]
        new_parts = []
        for p in parts:
            if p and not p.startswith('"'):
                p = '"' + p + '"'
            new_parts.append(p)
        new_inner = ", ".join(new_parts)
        stmt = stmt[: col_m.start(1)] + new_inner + stmt[col_m.end(1) :]
    return stmt


def _get(args, name, default):
    """argparse.Namespace 与 dict 兼容读取（CLI 参数可能以任一种形态传入）。"""
    if isinstance(args, dict):
        return args.get(name) or default
    return getattr(args, name, None) or default


def _env_str(key: str, default: str = "") -> str:
    """读环境变量，空串返回 default。"""
    v = os.environ.get(key, "").strip()
    return v if v else default


def _env_bool(key: str, default: bool = True) -> bool:
    """读布尔型环境变量。空串返回 default。"""
    v = os.environ.get(key, "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


def postgres_params(args, env=None):
    """CLI 参数优先，环境变量次之，config.json 再次，内置默认兜底。

    环境变量：PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE, PGMAINTENANCE_DB
    """
    env = env or os.environ
    cfg = load_config().get("postgres", {})
    return {
        "database": _get(args, "database", None) or _env_str("PGDATABASE") or cfg.get("database") or "excel_qa",
        "maintenance_db": _get(args, "maintenance_db", None) or _env_str("PGMAINTENANCE_DB") or cfg.get("maintenance_db") or "postgres",
        "host": _get(args, "host", None) or _env_str("PGHOST") or cfg.get("host") or "localhost",
        "port": _get(args, "port", None) or _env_str("PGPORT") or cfg.get("port") or "5432",
        "user": _get(args, "user", None) or _env_str("PGUSER") or cfg.get("user") or "postgres",
        "password": _get(args, "password", None) or _env_str("PGPASSWORD") or cfg.get("password") or "",
    }


def minio_params(args, env=None):
    """CLI 参数优先，环境变量次之，config.json 再次，内置默认兜底。

    环境变量：MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, MINIO_BUCKET
    """
    env = env or os.environ
    cfg = load_config().get("minio", {})
    return {
        "endpoint": _get(args, "endpoint", None) or _env_str("MINIO_ENDPOINT") or cfg.get("endpoint") or "localhost:9000",
        "access_key": _get(args, "access_key", None) or _env_str("MINIO_ACCESS_KEY") or cfg.get("access_key") or "",
        "secret_key": _get(args, "secret_key", None) or _env_str("MINIO_SECRET_KEY") or cfg.get("secret_key") or "",
        "bucket": _get(args, "bucket", None) or _env_str("MINIO_BUCKET") or cfg.get("bucket") or "excel-assets",
    }


def embedding_params(args, env=None):
    """embedding 服务参数：CLI 优先，环境变量次之，config.json 再次，内置默认兜底。

    环境变量：EMBED_URL, EMBED_MODEL, EMBED_DIM
    """
    env = env or os.environ
    cfg = load_config().get("embedding", {})
    return {
        "url": _get(args, "embed_url", None) or _env_str("EMBED_URL") or cfg.get("url") or "http://localhost:8006",
        "model": _get(args, "model", None) or _env_str("EMBED_MODEL") or cfg.get("model") or "bge-m3",
        "dim": int(_get(args, "dim", None) or _env_str("EMBED_DIM") or cfg.get("dim") or 768),
    }


# embedding 输入截断上限：llama.cpp llama-server physical batch=256 tokens，
# 超长输入触发 500；中文约 2 字符/token，500 字符留余量（与入库侧同规则）
MAX_EMBED_CHARS = 300


def call_embedding(text, embed_url, model):
    """调用 OpenAI 兼容 embedding 服务，返回向量列表。
    输入超长时截断（见 MAX_EMBED_CHARS）。

    Raises:
        RuntimeError: 服务不可用或返回异常时。
    """
    if len(text) > MAX_EMBED_CHARS:
        text = text[:MAX_EMBED_CHARS]
    url = embed_url.rstrip("/") + "/v1/embeddings"
    body = json.dumps({"model": model, "input": text}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(f"embedding 服务不可用 ({url}): {exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"embedding 服务返回异常 ({url}): {exc}") from exc

    if "data" not in data or not data["data"]:
        raise RuntimeError(f"embedding 服务返回缺少 data 字段: {json.dumps(data)[:200]}")
    emb = data["data"][0].get("embedding")
    if emb is None:
        raise RuntimeError(f"embedding 服务返回缺少 embedding: {json.dumps(data)[:200]}")
    return emb


def llm_params(args, env=None):
    """LLM 服务参数：CLI 优先，环境变量次之，config.json 再次，内置默认兜底。

    环境变量：LLM_URL, LLM_MODEL, LLM_TEMPERATURE, LLM_MAX_TOKENS, LLM_TIMEOUT, LLM_NO_THINK
    """
    env = env or os.environ
    cfg = load_config().get("llm", {})
    return {
        "url": _get(args, "llm_url", None) or _env_str("LLM_URL") or cfg.get("url") or "http://localhost:8000",
        "model": _get(args, "llm_model", None) or _env_str("LLM_MODEL") or cfg.get("model") or "qwen3:32b",
        "temperature": float(_get(args, "temperature", None) or _env_str("LLM_TEMPERATURE") or cfg.get("temperature") or 0.3),
        "max_tokens": int(_get(args, "max_tokens", None) or _env_str("LLM_MAX_TOKENS") or cfg.get("max_tokens") or 2000),
        "timeout": int(_get(args, "timeout", None) or _env_str("LLM_TIMEOUT") or cfg.get("timeout") or 120),
        "no_think": _env_bool("LLM_NO_THINK", True),
    }


def rerank_params(args, env=None):
    """Rerank 服务参数：CLI 优先，环境变量次之，config.json 再次，内置默认兜底。

    环境变量：RERANK_URL, RERANK_MODEL, RERANK_TOP_K
    """
    env = env or os.environ
    cfg = load_config().get("rerank", {})
    return {
        "url": _get(args, "rerank_url", None) or _env_str("RERANK_URL") or cfg.get("url") or "http://localhost:8081",
        "model": _get(args, "rerank_model", None) or _env_str("RERANK_MODEL") or cfg.get("model") or "bge-reranker-v2-m3-q8_0",
        "top_k": int(_get(args, "rerank_top_k", None) or _env_str("RERANK_TOP_K") or cfg.get("top_k") or 1),
    }


def call_chat(messages, url=None, model=None, temperature=0.3,
              max_tokens=2000, timeout=120, no_think=True):
    """调用 OpenAI 兼容 LLM 服务，返回 assistant 回复文本。

    Args:
        messages: list[dict]，每条含 role/content 字段
        url: LLM 服务地址（默认 http://localhost:8000）
        model: 模型名
        temperature: 温度参数
        max_tokens: 最大输出 token 数
        timeout: 请求超时秒数
        no_think: 关闭 thinking 模式（DeepSeek 等支持思考的模型），默认 True

    Returns:
        str: assistant 回复内容

    Raises:
        RuntimeError: 服务不可用或返回异常时
    """
    url = (url or "http://localhost:8000").rstrip("/") + "/v1/chat/completions"
    body = {
        "model": model or "qwen3:32b",
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    # 关闭 thinking 模式（DeepSeek 等支持思考的模型）
    if no_think:
        body["thinking"] = {"type": "disabled"}

    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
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


def connect(params):
    """连接目标库（excel_qa 或指定 database）。"""
    return psycopg.connect(
        dbname=params["database"], host=params["host"], port=params["port"],
        user=params["user"], password=params["password"], autocommit=False,
    )


def ensure_database(params):
    """连接维护库，目标库不存在则 CREATE DATABASE（autocommit）。幂等。"""
    with psycopg.connect(
        dbname=params["maintenance_db"], host=params["host"], port=params["port"],
        user=params["user"], password=params["password"], autocommit=True,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (params["database"],))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{params["database"]}"')
