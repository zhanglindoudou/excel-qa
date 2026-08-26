# -*- coding: utf-8 -*-
"""RAG 问答 6 阶段纯业务流水线（Design Doc §3 数据流 + §6 降级矩阵）。

无 HTTP/argparse 依赖；所有外部调用通过 db_utils/rerank_client 完成。
每个阶段函数接受 task_id 参数，通过 rag_task_store.update_task 更新状态。
"""

import json
import logging
import re

import psycopg

import os as _os

from scripts import db_utils
from scripts.rag_task_store import create_task, get_task, update_task

logger = logging.getLogger(__name__)

REWRITE_SYSTEM_PROMPT = (
    "你是一个数据分析查询改写助手。将用户的自然语言问题改写为适合数据库检索与SQL生成的查询描述，"
    "保留核心业务语义（如地区、指标、时间范围、对象），去除无关语气词，"
    "并适当扩写：补充业务同义词与描述性上下文（如「确认收入/营业收入/营收」「区域/地区/大区」），"
    "使改写结果能覆盖更广的检索表达。\n"
    "**否定与数值条件必须原样保留（重要）**：问题中的否定语义（不/非/不止/不超过/少于/"
    "至少/最多/最少）与数值条件（如「出场次数超过40场」「年龄不到25岁」「寒假超过35天」）"
    "必须完整写进改写文本，禁止弱化、删减或改写为相反语义——"
    "如「出场次数不止40场且年龄不止25岁」必须改写为「出场次数超过40场且年龄超过25岁」，"
    "不得写成「大于40」或丢失任一条件。改写只做同义扩写，不做条件删减。\n"
    "只输出 JSON，不要任何解释或 Markdown：\n"
    "{\n"
    "  \"query\": \"改写后的检索描述，40-120 字中文\",\n"
    "  \"entities\": [\"核心业务专有实体词1\", \"核心业务专有实体词2\"]\n"
    "}\n"
    "entities 规则：只提取**业务专有实体**（产品名/行业/机构名/数据集主题词，如「网络设备」「LNG」「酒店」），"
    "用于检索后相关性校验。禁止提取：指标名（收入、毛利、销售额）、时间词（2026、上半年）、"
    "通用维度词（地区、区域、客户）、动作词（分析、对比、排名）。无专有实体时 entities 输出空数组 []。"
)

# SQL 生成专用温度：SQL 是确定性任务（表名/列名/结构必须精确），
# 用 0 消除随机性，避免同一问题多次生成结构不同的 SQL。
SQL_TEMPERATURE = 0.0


def filter_tables_for_schema(candidates, schema):
    """按目标 schema 过滤候选 chunk 的表清单，隔离跨数据集表名污染。

    自动路由（dataset 未指定）时检索候选可能命中多个数据集，若把其他数据集的
    表名混入表清单，LLM 会生成引用不存在表的 SQL（如酒店数据的 SQL 里出现
    网络设备销售的 fact_order）。schema 确定后只收集该数据集候选的表。

    Args:
        candidates: retrieve_top5 返回的候选列表（含 dataset_id/tables 字段）
        schema: 目标 PostgreSQL schema 名（None 表示未确定，保留全部）

    Returns:
        list[str]: 去重排序后的表名清单
    """
    tables: set[str] = set()
    for c in candidates:
        if schema is not None and c.get("dataset_id") != schema:
            continue
        tables.update(c.get("tables") or [])
    return sorted(tables)


def _parse_rewrite_json(text):
    """解析改写 LLM 输出：优先取 JSON 中的 query + entities。

    容错：整体非 JSON 或字段缺失时返回 (原文, [])，保证下游始终拿到文本。
    """
    stripped = text.strip()
    try:
        data = json.loads(stripped)
        if isinstance(data, dict):
            q = str(data.get("query", "")).strip()
            ents = data.get("entities", [])
            if isinstance(ents, list):
                ents = [str(e).strip() for e in ents if str(e).strip()]
            else:
                ents = []
            if q:
                return q, ents
    except (json.JSONDecodeError, ValueError):
        pass
    return stripped, []


def _get_task_rewrite_entities(task_id):
    """从 task store 读取改写阶段提取的业务专有实体词；读不到返回空列表。"""
    try:
        task = get_task(task_id)
        if not task:
            return []
        return task.get("artifacts", {}).get("rewrite_entities") or []
    except Exception:
        return []


def filter_candidates_by_entity_gate(candidates, entities):
    """实体词相关性闸门：剔除与问题核心实体零共现的跨数据集候选。

    背景：跨数据集检索（threshold=0 无过滤 + embedding 语义匹配）会把无关
    数据集 chunk（如 LNG）混入「网络设备」问题的候选，汇总时造成串扰。
    本闸门用改写阶段提取的业务专有实体词做内容共现校验。

    规则（宁松勿误删，保底优先）：
    1. entities 为空 → 原样返回（实体提取失败不拦）
    2. 候选来自 ≤1 个数据集 → 原样返回（单数据集不拦，防提取不全误删）
    3. 跨数据集 → 只保留至少命中 1 个实体词的候选（content 子串匹配）
    4. 全部被滤 → 回退原候选（宁可保留也不让检索空转）

    Args:
        candidates: retrieve_top5 返回的候选列表（含 dataset_id/content）
        entities: 改写阶段提取的业务专有实体词列表（可为空）

    Returns:
        list[dict]: 过滤后的候选（保底规则下可能与输入相同）
    """
    if not entities or not candidates:
        return candidates
    datasets = {c.get("dataset_id") for c in candidates if c.get("dataset_id")}
    if len(datasets) <= 1:
        return candidates

    def _hits(candidate) -> int:
        content = str(candidate.get("content") or "")
        return sum(1 for e in entities if e and e in content)

    filtered = [c for c in candidates if _hits(c) > 0]
    if not filtered:
        return candidates  # 保底：全滤则回退
    return filtered


def rewrite_query(query, task_id, llm_cfg):
    """阶段 1：LLM 改写查询文本（Design Doc §6 降级：失败回退原始 query）。

    改写输出 JSON（query + entities），entities 为业务专有实体词，写入
    artifacts__rewrite_entities 供检索后相关性闸门使用；非 JSON 输出降级为
    整段文本 + 空实体。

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
            # 改写保持近确定性：SQL 生成本身是 0 温度，改写的随机性会直接传导成
            # 同题不同 SQL（曾出现同题 4 跑 4 种 SQL 解释）。改写不追求创造性。
            temperature=0.1,
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        rewritten, entities = _parse_rewrite_json(rewritten.strip())
        if not rewritten:
            raise RuntimeError("LLM 改写返回空内容")
        update_task(task_id, artifacts__rewritten_query=rewritten,
                    artifacts__rewrite_entities=entities, meta__rewrite_ok=True)
        logger.debug("rewrite 输出: %s | entities=%s", rewritten, entities)
        return rewritten
    except Exception as exc:
        logger.debug("rewrite 失败降级使用原文: %s", exc)
        update_task(task_id, artifacts__rewritten_query=query,
                    artifacts__rewrite_entities=[], meta__rewrite_ok=False,
                     meta__error=f"改写失败（使用原始查询）: {exc}")
        return query


def rrf_fusion(rankings: list[list], k: int = 60) -> list:
    """Reciprocal Rank Fusion：多路召回排序融合。

    对每个元素累加 Σ 1/(k + rank)，按总分降序。两路都命中的元素
    通常排在单路命中的前面。返回去重后的融合排序列表。

    Args:
        rankings: 多路召回的有序列表（每路为元素列表，顺序即排名）
        k: RRF 常数（默认 60，标准值）

    Returns:
        list: 融合后的元素顺序（去重）
    """
    scores: dict = {}
    for ranked in rankings:
        for rank, item in enumerate(ranked, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return [item for item, _ in sorted(scores.items(), key=lambda kv: -kv[1])]


def extract_keyword_terms(query: str, vocab_terms: list[str] | None = None) -> list[str]:
    """从中文查询提取关键词（通用：去标点/停用词/年份前缀/单字）。

    优先匹配真实实体词（vocab_terms，来自结构描述枚举），因为实体词是
    chunk 内容里的实际词汇（如「网络设备」「工业智能网关」）；无实体词时
    回退按长度切分（2-4 字窗口）。供关键词召回使用（PG ILIKE 匹配）。
    """
    import re as _re
    cleaned = _re.sub(r"[？?。，,！!：:；;、\s]+", "", query)
    cleaned = _re.sub(r"^(19|20)\d{2}[年月份]*", "", cleaned)  # 去年份前缀
    stop_words = {"多少", "哪些", "什么", "怎么", "如何", "是否", "的", "了", "在", "有",
                  "及", "与", "和", "或", "一个", "这个", "那个", "请", "查询", "统计",
                  "总数", "数量", "金额", "收入", "情况", "数据", "关于", "信息",
                  "销售", "订单", "分析", "排名", "最高", "最低", "占比", "比例",
                  "各", "分别", "哪些", "多少", "合计", "总共", "共", "有", "是"}
    terms: list[str] = []

    # 1. 实体词优先：查询文本中包含的真实实体（最长匹配优先）
    if vocab_terms:
        for vt in sorted(vocab_terms, key=len, reverse=True):
            if len(vt) >= 2 and vt in cleaned and vt not in terms:
                terms.append(vt)

    # 2. 剩余文本按 2-4 字窗口切分补充（覆盖实体词外的业务词）
    remaining = cleaned
    for vt in terms:
        remaining = remaining.replace(vt, " ")
    remaining = _re.sub(r"\s+", "", remaining)
    if remaining and len(remaining) >= 2:
        for size in (4, 3, 2):
            i = 0
            while i + size <= len(remaining):
                cand = remaining[i:i + size]
                if cand not in terms and cand not in stop_words and len(cand) >= 2:
                    terms.append(cand)
                i += size
            if len(terms) >= 12:
                break
    return [t for t in terms if t not in stop_words][:12]


def keyword_retrieve(query: str, dataset: str | None, pg_params: dict,
                     top_k: int = 10) -> list[dict]:
    """关键词召回：PG ILIKE 匹配 chunk 内容（通用，不依赖 embedding）。

    用查询关键词对 asset_chunk_vectors.content 做 ILIKE 匹配，按命中关键词
    数排序返回。dataset 限定可选。
    """
    import psycopg
    terms = extract_keyword_terms(query)
    if not terms:
        return []
    host = pg_params.get("host", "localhost")
    port = pg_params.get("port", "5432")
    user = pg_params.get("user", "postgres")
    password = pg_params.get("password", "")
    database = pg_params.get("database", "excel_qa")
    results = []
    try:
        with psycopg.connect(dbname=database, host=host, port=port,
                             user=user, password=password, autocommit=True) as conn:
            with conn.cursor() as cur:
                conds = " OR ".join(["content ILIKE %s"] * len(terms))
                params: list = [f"%{t}%" for t in terms]
                if dataset:
                    conds = f"(dataset_id = %s) AND ({conds})"
                    params.insert(0, dataset)
                sql = f"""
                    SELECT dataset_id, topic, chunk_id, content,
                           tables, files, source_excel, answer_sql,
                           ({'+'.join(['(CASE WHEN content ILIKE %s THEN 1 ELSE 0 END)'] * len(terms))}) AS hit_count
                    FROM public.asset_chunk_vectors
                    WHERE {conds} AND is_active = TRUE
                    ORDER BY hit_count DESC, length(content)
                    LIMIT %s
                """
                cur.execute(sql, params + [f"%{t}%" for t in terms] + [top_k])
                for row in cur.fetchall():
                    results.append({
                        "dataset_id": row[0], "topic": row[1], "chunk_id": row[2],
                        "content": row[3], "tables": row[4], "files": row[5],
                        "source_excel": row[6], "answer_sql": row[7],
                        "similarity": float(row[8] or 0), "_from": "keyword",
                    })
    except Exception:
        pass  # 关键词召回失败不影响向量召回
    return results


def retrieve_top5(query, dataset, task_id, pg_params, embed_cfg,
                  threshold=None, top_k=None):
    """阶段 2：混合召回（向量 + 关键词 + RRF 融合），取 top-5。

    向量召回：top-10，threshold 默认 0.6（可用参数覆盖，低区分度模型可降）。
    关键词召回：ILIKE 匹配 chunk 内容（不依赖 embedding）。
    融合：RRF（k=60）合并两路，取前 top_k 个候选。
    两路都空 → 报「无相关命中」。

    Args:
        query: 改写后的查询文本
        dataset: 数据集标识（可选）
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        embed_cfg: embedding_params() 返回的配置 dict
        threshold: 向量相似度阈值（None 用默认 0.6）
        top_k: 返回最大结果数（None 用默认 5）

    Returns:
        list[dict]: 融合后的候选结果列表（已写入 task artifacts）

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
    limit = top_k or 5
    vec_limit = max(limit * 2, 10)  # 向量路多召回，给融合留空间

    # 路 1：向量召回（默认 0.45 阈值滤低相似度噪声；串扰拦截靠实体词闸门）
    # 实测 0.30 阈值（2026-08-20 测评对比）不改善检索失败率，维持 0.45
    vector_cands = search(
        query=query,
        dataset=dataset,
        top_k=vec_limit,
        threshold=0.45 if threshold is None else threshold,
        params=pg_params,
        embed_url=embed_cfg["url"],
        model=embed_cfg["model"],
    )
    # 路 2：关键词召回（ILIKE）
    keyword_cands = keyword_retrieve(query, dataset, pg_params, top_k=vec_limit)

    if not vector_cands and not keyword_cands:
        update_task(task_id, stage="failed", meta__error="无可匹配的检索结果")
        raise RuntimeError("无相关命中：向量检索 top-5 结果为空")

    # RRF 融合：用 (dataset_id, topic) 作为去重键，保留首个完整候选
    key_to_cand: dict = {}
    for c in vector_cands:
        key_to_cand.setdefault((c.get("dataset_id"), c.get("topic")), c)
    for c in keyword_cands:
        key_to_cand.setdefault((c.get("dataset_id"), c.get("topic")), c)

    vec_keys = [(c.get("dataset_id"), c.get("topic")) for c in vector_cands]
    kw_keys = [(c.get("dataset_id"), c.get("topic")) for c in keyword_cands]
    fused_keys = rrf_fusion([vec_keys, kw_keys], k=60)

    candidates = [key_to_cand[k] for k in fused_keys if k in key_to_cand][:limit]
    if not candidates:
        candidates = vector_cands[:limit] or keyword_cands[:limit]

    # 实体词相关性闸门：改写阶段提取的业务专有实体词，剔除跨数据集零共现候选
    # （防串扰：如「网络设备」问题混入 LNG 数据集 chunk）。单数据集/无实体不拦。
    entities = _get_task_rewrite_entities(task_id)
    if entities:
        candidates = filter_candidates_by_entity_gate(candidates, entities)
        logger.debug("实体闸门: entities=%s kept=%d", entities, len(candidates))
        update_task(task_id, artifacts__candidates=candidates,
                    meta__entity_gate=f"entities={entities} kept={len(candidates)}")

    for i, c in enumerate(candidates):
        logger.debug("候选[%d] dataset=%s topic=%s sim=%s from=%s answer_sql=%s",
                     i, c.get("dataset_id"), c.get("topic"), c.get("similarity"),
                     c.get("_from"), bool(c.get("answer_sql")))

    update_task(task_id, artifacts__candidates=candidates,
                meta__retrieval=f"vector={len(vector_cands)} keyword={len(keyword_cands)}")
    return candidates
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
        logger.debug("rerank 分数: %s", scored)
        best_index = scored[0]["index"]
        best = candidates[best_index]
        update_task(task_id, artifacts__best=best, meta__rerank_used=True)
        return best
    except (RerankError, Exception) as exc:
        # 降级：使用向量检索 top-1
        logger.debug("rerank 失败降级向量 top-1: %s", exc)
        best = candidates[0]
        update_task(task_id, artifacts__best=best, meta__rerank_used=False)
        return best


def detect_datasets(candidates):
    """从 top-5 候选中提取涉及的数据集列表。

    规则：从 candidates 中提取所有唯一的 dataset_id，按候选顺序排列。
    如果 top-2 分别属于不同数据集，且问题含并列连接词（和/与/及/各），
    则返回多个数据集。否则只返回 top-1 的数据集（保持单数据集行为）。

    Args:
        candidates: retrieve_top5 返回的候选列表

    Returns:
        list[str]: 数据集 ID 列表（至少1个）
    """
    seen = []
    for c in candidates:
        ds = c.get("dataset_id", "")
        if ds and ds not in seen:
            seen.append(ds)
    if not seen:
        return []
    # 目前策略：如果 top-5 候选来自多个不同数据集，返回全部
    # 后续由 question 分析决定是否需要多数据集查询
    return seen


def get_best_for_schema(candidates, schema):
    """从候选中取出属于给定 schema 的最佳 chunk。

    Args:
        candidates: retrieve_top5 返回的候选列表
        schema: 目标数据集 ID

    Returns:
        dict | None: 最佳匹配 chunk
    """
    for c in candidates:
        if c.get("dataset_id") == schema:
            return c
    return None


def summarize_multi(all_results, question, task_id, llm_cfg):
    """汇总多个数据集的查询结果。

    Args:
        all_results: list of dict，每项含 {schema, best, sql, cols, rows}
        question: 用户原始问题
        task_id: 任务 ID
        llm_cfg: LLM 配置

    Returns:
        str: 汇总后的自然语言答案
    """
    update_task(task_id, stage="summarizing")
    parts = []
    for i, r in enumerate(all_results):
        schema_name = r.get("schema", f"数据集{i+1}")
        sql = r.get("sql", "")
        cols = r.get("cols", [])
        rows = r.get("rows", [])
        tmp = f"## {schema_name}\n"
        if cols and rows:
            tmp += f"列: {', '.join(str(c) for c in cols)}\n"
            tmp += f"行数: {len(rows)}\n"
            # 截断：每个数据集最多展示20行
            display_rows = rows[:20]
            for row in display_rows:
                tmp += "| " + " | ".join(str(v) for v in row) + " |\n"
            if len(rows) > 20:
                tmp += f"... (共 {len(rows)} 行，仅展示前20行)\n"
        else:
            tmp += "（无数据）\n"
        parts.append(tmp)

    data_text = "\n".join(parts)
    prompt = (
        f"用户问题：{question}\n\n"
        f"以下是从不同数据源查询的结果，请汇总成一个连贯的业务回答。"
        f"直接回答用户问题即可，不要标注「数据集」「数据来源」「SQL」等技术细节，"
        f"也不要用 Markdown 标题区分不同数据源。\n"
        f"⚠️ **跨数据源隔离**：每个「## 数据源」块来自独立数据源，只允许引用"
        f"与用户问题直接对应的数据；不同数据源的数据禁止混用、禁止互相引用"
        f"（例如销售类数据源的回答中不得引用进口量类数据）。\n\n"
        f"{data_text}"
    )

    try:
        answer = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=0.7,
            max_tokens=llm_cfg.get("max_tokens", 1000),
            timeout=llm_cfg.get("timeout", 60),
        )
        return answer.strip()
    except Exception:
        # 降级：拼接原始数据
        return f"查询结果如下：\n\n{data_text}"


def locate_spec(candidates, task_id, minio_cfg=None, schema=None):
    """阶段 4：按命中 chunk 的 dataset_id 定位数据库说明书（Design Doc §5.5）。

    查找规则（MinIO 优先，本地回退）：
    0. schema 指定时：优先从 candidates 中找 dataset_id == schema 的候选取说明书
       （防跨数据集污染：candidates[0] 可能来自其他数据集，取错说明书会让 LLM
       生成引用不存在表的 SQL，如酒店的 SQL 里出现网络设备的 fact_order）
    1. 从 candidates 提取 dataset_id（chunk 的 files 字段记录 database-spec.md 相对路径，
       实际对象为 MinIO 的 {bucket}/{dataset_id}/database-spec.md）
    2. MinIO 读取失败或未配置时，回退 skill 根目录本地 data/{dataset_id}/database-spec.md
    3. 仍不存在则尝试 data/{source_excel 去扩展名}/database-spec.md

    Args:
        candidates: 检索候选结果列表
        task_id: 任务 ID
        minio_cfg: db_utils.minio_params() 返回的配置 dict（含 endpoint/access_key/secret_key/bucket）
        schema: 目标 PostgreSQL schema 名（可选；指定时优先取该数据集的说明书）

    Returns:
        str: database-spec.md 的完整内容，未找到时返回空字符串
    """
    update_task(task_id, stage="generating_sql")
    # skill 根目录：scripts/ 的父目录
    _skill_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))

    if schema:
        scoped = [c for c in candidates if c.get("dataset_id") == schema]
    else:
        scoped = list(candidates)
    if scoped:
        content = _locate_spec_from(scoped, task_id, minio_cfg, _skill_root)
        if content:
            return content
    if schema and not scoped:
        # 直连：dataset 指定跳过检索（无候选），按 schema 直接定位说明书
        content = _locate_spec_from(
            [{"dataset_id": schema, "source_excel": ""}],
            task_id, minio_cfg, _skill_root)
        if content:
            return content
    if schema:
        content = _locate_spec_from(candidates, task_id, minio_cfg, _skill_root)
        if content:
            return content
    return ""


def _locate_spec_from(candidates, task_id, minio_cfg, _skill_root):
    """按候选顺序尝试读取 database-spec.md（MinIO 优先，本地回退）。返回空串表示未找到。"""
    spec_content = ""

    for c in candidates:
        dataset_id = c.get("dataset_id", "")
        source_file = c.get("source_excel", "")

        # 候选路径 1：MinIO {bucket}/{dataset_id}/database-spec.md
        if minio_cfg and dataset_id:
            try:
                from minio import Minio

                mc = Minio(
                    minio_cfg["endpoint"],
                    access_key=minio_cfg["access_key"],
                    secret_key=minio_cfg["secret_key"],
                    secure=False,
                )
                resp = mc.get_object(minio_cfg["bucket"], f"{dataset_id}/database-spec.md")
                try:
                    content = resp.read().decode("utf-8")
                finally:
                    resp.close()
                    resp.release_conn()
                if content.strip():
                    update_task(task_id, artifacts__source_excel=source_file)
                    return content
            except Exception:
                # MinIO 不可用/对象不存在：回退本地
                pass

        # 候选路径 2：本地 data/{dataset_id}/database-spec.md
        paths_to_try = []
        if dataset_id:
            paths_to_try.append(_os.path.join(_skill_root, "data", dataset_id, "database-spec.md"))
        # 候选路径 3：本地 data/{source_excel 去扩展名}/database-spec.md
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


# SQL 黑名单关键字（负向断言，ASCII-only 单词边界）
# 注意：不能用 \w——Python 3 下 \w 匹配中文字符（如「需」「表」），
# 会导致 SQL 注释中的中文后紧跟 DROP/INSERT 等关键字时被漏检。
_SQL_BLACKLIST = re.compile(
    r"(?<![a-zA-Z0-9_])(?:DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM)(?![a-zA-Z0-9_])",
    re.IGNORECASE,
)
# SQL 注入敏感模式（负向断言，同上）
_SQL_INJECTION = re.compile(
    r"(?<![a-zA-Z0-9_])(?:INTO\s+OUTFILE|pg_sleep|information_schema)(?![a-zA-Z0-9_])",
    re.IGNORECASE,
)


def _find_cte_end(sql: str) -> int:
    """找到 CTE (WITH ...) 定义的结束位置（最外层 SELECT 之前）。

    从第一个 '(' 开始用括号深度计数跳过所有 CTE 子查询的括号，
    返回最后一个 CTE 定义的 ')' 之后的位置。没有 CTE 时返回 0。
    """
    upper = sql.upper()
    # 确保以 WITH 开头
    if not upper.strip().startswith("WITH"):
        return 0
    # 找第一个 '(' 的位置（CTE 定义开始）
    first_paren = sql.find("(")
    if first_paren == -1:
        return -1
    depth = 0
    cte_end = -1
    select_seen_idx = -1
    for i in range(first_paren, len(sql)):
        ch = sql[i]
        if depth == 0 and i > first_paren:
            # 括号归零 = 所有 CTE 定义结束
            cte_end = i + 1  # 跳过最后一个 ')'
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        # 检测 CTE 定义后的主 SELECT（深括号内不计）
        if depth == 0 and i > first_paren:
            remaining = sql[i:].upper().strip()
            if remaining.startswith("SELECT") or remaining.startswith("SELECT"):
                select_seen_idx = i
    if cte_end == -1 and select_seen_idx != -1:
        cte_end = select_seen_idx
    return cte_end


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
    # 必须以 SELECT 开头，或 WITH ... SELECT（CTE）
    upper = stripped.upper()
    if upper.startswith("WITH"):
        # 要求 CTE 定义后存在主 SELECT。
        # 使用括号深度匹配找到 CTE 定义的结束位置（最外层 SELECT 之前），
        # 避免 rfind(")") 误匹配子查询内部的右括号。
        cte_end = _find_cte_end(stripped)
        if cte_end == -1:
            return False
        after_cte = stripped[cte_end:].strip()
        if not re.search(r"\bSELECT\b", after_cte, re.IGNORECASE):
            return False
    elif not upper.startswith("SELECT"):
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
    "2. 表名和列名必须与说明书完全一致（区分大小写时用双引号包裹）；**JOIN 关联键必须使用说明书「表关系」章节标注的关联键（格式：表A.列X = 表B.列Y），禁止改用其他列猜测关联；说明书未标注关联键时才按列名语义推断**\n"
    "3. 使用 COALESCE/SUM/AVG/COUNT 等聚合函数时写好 GROUP BY\n"
    "4. 必要时用 LIMIT 控制返回行数\n"
    "5. 不得包含 DROP/INSERT/UPDATE/DELETE/ALTER/TRUNCATE/CREATE 等写操作\n"
    "6. **WHERE/ORDER BY 的列名必须与问题中的指标严格一致**。对照说明书的「字段说明」表，"
    "找到问题指标对应的确切字段名——例如用户问某个子类指标（如某类型管道里程、某产品线收入），"
    "就用该子类对应的列做过滤/排序，不要偷懒用总计/汇总列（如 total_xxx、总金额、总里程）替代。"
    "字段名与指标的对应关系以说明书的「字段说明与用户说法映射」为准。\n"
    "7. 禁止 CROSS JOIN 不同维度：多维度分析（如先定位 Top 实体再分别下钻其渠道、"
    "会员画像）应分别 GROUP BY 查询，不得用 CROSS JOIN 产生笛卡尔积\n"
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
    "   d) 说明书字段说明带匹配方式标注时，按标注执行：\n"
    "      - 标注「用 = / IN」（枚举完整）：用标注的取值精确匹配——单个值用 =，"
    "多个值用 IN（多值 OR）；标注「含空值NULL」时补 OR 列名 IS NULL；\n"
    "      - 标注「用 LIKE」（自由文本）：参考标注中的示例值提取核心关键词做 ILIKE 匹配"
    "（示例值即库内标准写法，可从中取与用户说法一致者做精确匹配）；\n"
    "      - 标注「日期格式：YYYY-MM-DD」等：日期过滤按标注格式写"
    "（如 col >= 'YYYY-MM-DD' AND col < 'YYYY-MM-DD'）；\n"
    "      - 字段标注「无效值：…，统计默认排除」时：收入/业绩/统计类查询"
    "默认排除无效值（多值用 NOT IN，单值用 <>）；"
    "仅当问题明确要求「全部/包括」时才不排除。\n"
    "      - 禁止从精确词派生更短关键词泛化匹配（如 L485M 禁止拆出 L485、X70M 禁止拆出 X70）"
    "——不同枚举值（L485M(X70M) 与 L485(X70)）是不同的实体，不得混入；"
    "用户问精确牌号/型号时优先用标注取值精确匹配。\n"
    "   e) **禁止自行发明过滤条件**：WHERE 过滤只能来自 ① 用户问题明确要求 "
    "② 说明书标注的取值（枚举值/无效值）。备注/说明/备注类自由文本列的内容"
    "（如备注「质量问题退货」）**不得**作为过滤依据，除非用户问题明确提及该内容；"
    "不得根据数据内容猜测性过滤。\n"
    "9. **先判断用户意图再决定 SQL 结构**：\n"
    "   用户问「是多少」「共有多少」「总计」「合计」→ 只做 SUM/COUNT 聚合，"
    "不加 GROUP BY，不加 ORDER BY，不加 LIMIT，直接返回一个总数。\n"
    "   用户问「排名」「前N」「最高/最低」「趋势」「对比」「按XX分组」→ 才加 GROUP BY + ORDER BY + LIMIT。\n"
    "10. 金额和百分比在 SQL 中用 ROUND(x, 2) 保留2位小数（如 ROUND(SUM(amount), 2)、ROUND(ratio * 100, 2)）。\n"
    "11. 做「前N排名」查询时必须处理并列：用 RANK() OVER (ORDER BY xxx DESC) 替代 LIMIT N。"
    "外层 WHERE rank <= N 取出所有并列者，不要用 LIMIT 截断导致遗漏并列数据。\n"
"12. **表名必须与说明书完全一致，禁止添加任何前缀**（如说明书表名是 lng_import_forecast，"
"禁止写成 fact_lng_import_forecast 或 dim_lng_import_forecast）。\n"
    "13. **比率/完成率口径**：计算完成率、占比、比率等指标时，分子与分母必须"
    "分别独立聚合（各自子查询或先按维度去重），禁止跨表 JOIN 后直接 SUM 目标/总数列"
    "——JOIN 会把一行的目标值随明细行重复计数多次，导致比率虚低"
    "（如订单明细按地区 JOIN 月度目标后 SUM(销售目标) 会被订单行数放大）。\n"
    "   正确写法示例：完成率 = (SELECT SUM(实际列) FROM 明细表 WHERE 条件) "
    "/ (SELECT SUM(目标列) FROM 目标表 WHERE 条件)，分母不得来自 JOIN 后的重复行。\n"
    "15. **带单位数值列（重要）**：说明书字段说明标注「带单位数值列」的字段"
    "（值形如 '30度'/'10万'/'3分'/'500米'，单位是列内值的一部分），"
    "对该列做数值比较（>、<、>=、<=）或数值聚合（SUM/AVG/MAX/MIN）前，"
    "必须用 CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) "
    "剥离全部非数字字符后再比较/聚合（容忍单位变体：米/千米/公里、分/分钟、"
    "度/摄氏度 等），禁止直接对原值比较/聚合（'30度' > 30 在 PG 中按 varchar "
    "比较必然错误），也禁止用 REPLACE 只剥单个单位名（'500米' 剥 '公里' "
    "剥不干净会导致 cast 失败）。\n"
    "16. **否定语义（重要）**：问题含「不属于/不在/除…外/没有/未/不含」等否定表达时，"
    "SQL 必须用 NOT IN / NOT EXISTS / NOT LIKE（按上下文选合适者），禁止写成 IN / EXISTS。"
    "双重否定要逐层保留：如「不属于动物园超过5个的城市」= 城市 NOT IN (动物园数>5 的城市集合)，"
    "每一层否定都不得丢失。\n"
    "14. 示例（仅作结构示范，表名/列名必须换成说明书中的真实名称；问题问几个维度，"
    "GROUP BY 就含几个维度）：\n"
    "   问题：「2026年上半年收入最高的酒店，其主要客源渠道和会员等级分别是什么？」\n"
    "   标准写法：子查询先定位 Top 实体，外层按问题的每个维度分组：\n"
    "   SELECT hm.hotel_name, bt.booking_channel, gi.membership_level, "
    "ROUND(SUM(bt.confirmed_revenue), 2) AS total_revenue\n"
    "   FROM booking_transactions bt\n"
    "   JOIN hotel_master hm ON bt.hotel_id = hm.hotel_id\n"
    "   JOIN guest_info gi ON bt.guest_id = gi.guest_id\n"
    "   WHERE bt.check_in_date >= '2026-01-01' AND bt.check_in_date < '2026-07-01'\n"
    "     AND bt.hotel_id = (\n"
    "       SELECT hotel_id FROM booking_transactions\n"
    "       WHERE check_in_date >= '2026-01-01' AND check_in_date < '2026-07-01'\n"
    "       GROUP BY hotel_id ORDER BY SUM(confirmed_revenue) DESC LIMIT 1)\n"
    "   GROUP BY hm.hotel_name, bt.booking_channel, gi.membership_level\n"
    "   ORDER BY total_revenue DESC\n"
    "   ⚠️ 问题里的维度词（渠道、会员等级）是 GROUP BY 分组维度，"
    "禁止写成 WHERE 过滤条件，也禁止省略问题的任何维度。\n"
    "- 层级路径列（说明书「层级结构」章节有标注时）：按组/类过滤必须用「路径」列——\n"
    "  `路径 = '父级名/组名'` 精确匹配该组（不含子级），`路径 LIKE '父级名/%'` 前缀匹配\n"
    "  （含全部子级）；重名分组（说明书已列）必须带完整路径区分。\n"
    "- 组名查询（关键）：组/上级名称（如省份、分类，在层级表中）**不在明细表的名称列**——\n"
    "  按组名取值查层级表（如 `WHERE 炼厂名称 = '广东'` 直接取该行数值），按组名下钻明细\n"
    "  用 `WHERE 路径 LIKE '广东/%'` + SUM；**禁止对明细表名称列 ILIKE 组名**（明细行名\n"
    "  不含组名，如「茂名石化*」），否则必然 0 行。\n"
    "- 汇总统计：**只对明细表做聚合**（SUM/COUNT/GROUP BY 路径）；层级表数值列为\n"
    "  合计/属性值（说明书已标注 total/attribute），不得参与 SUM。"
)



# 提取 FROM/JOIN 子句后的表引用（含可选 schema 限定），列名/关键字不误匹配
_TABLE_REF_RE = re.compile(
    r"(?:FROM|JOIN)\s+"
    r"(?P<qualified>(?:\"[^\"]+\"|[A-Za-z0-9_]+)\s*\.\s*(?:\"[^\"]+\"|[A-Za-z0-9_]+))"
    r"|(?:FROM|JOIN)\s+(?P<bare>\"[^\"]+\"|[A-Za-z0-9_]+)",
    re.IGNORECASE,
)


def validate_sql_tables(sql, tables, schema=None):
    """SQL 表名存在性校验：SQL 引用的表必须都在可用表清单中。

    防 LLM 引用不存在/其他数据集的表（如酒店数据的 SQL 里出现网络设备的
    fact_order）。只提取 FROM/JOIN 子句的表引用，识别 "schema"."table"、
    schema.table、裸表名三种形式；裸表名按小写比较（PG 未加引号标识符
    折叠为小写），带引号表名按原样比较。

    Args:
        sql: 生成的 SQL 文本
        tables: 可用表名清单（该数据集的真实表）
        schema: 目标 schema 名（可选；限定的 schema 必须与之一致）

    Returns:
        tuple[bool, str]: (是否通过, 未通过原因；通过时原因为空)
    """
    if not sql or not tables:
        return True, ""
    known = {t.lower() for t in tables}
    for m in _TABLE_REF_RE.finditer(sql):
        if m.group("qualified"):
            ref_schema, ref_table = _split_qualified(m.group("qualified"))
            if schema and ref_schema.lower() != schema.lower():
                return False, f"SQL 引用了错误 schema「{ref_schema}」（应为「{schema}」）"
            if ref_table.lower() not in known:
                return False, f"SQL 引用了不存在的表「{ref_table}」（可用表：{'、'.join(tables)}）"
        elif m.group("bare"):
            ref = m.group("bare")
            ref_name = ref.strip('"')
            ref_key = ref_name if ref.startswith('"') else ref_name.lower()
            if ref_key.lower() not in known:
                return False, f"SQL 引用了不存在的表「{ref_name}」（可用表：{'、'.join(tables)}）"
    return True, ""


def _split_qualified(qualified):
    """拆分 "schema"."table" / schema.table 为 (schema, table)，去掉引号。"""
    parts = [p.strip().strip('"') for p in qualified.split(".")]
    if len(parts) != 2:
        return "", qualified.strip().strip('"')
    return parts[0], parts[1]


def extract_table_names(sql: str) -> list[str]:
    """从 SQL 提取 FROM/JOIN 引用的表名（去 schema 限定与引号，去重保序）。

    复用 _TABLE_REF_RE 的匹配能力：支持 "schema"."table"、schema.table、
    裸表名、"表名" 四种引用形式。返回表名列表（不含 schema/引号），
    按出现顺序去重，供问答结果的数据来源展示（artifacts.tables）。

    Args:
        sql: 已通过校验的 SELECT 语句

    Returns:
        list[str]: 表名列表（空 SQL 或无 FROM/JOIN 时返回空列表）
    """
    names: list[str] = []
    for m in _TABLE_REF_RE.finditer(sql or ""):
        if m.group("qualified"):
            _, table = _split_qualified(m.group("qualified"))
        else:
            table = m.group("bare").strip('"')
        if table and table not in names:
            names.append(table)
    return names


# ── P0-2：列级存在性校验 ─────────────────────────────────────────
# 生成 SQL 的列引用必须存在于已引用表的真实列（来自 database_schema.json），
# 把「错列名/错 join 键」从执行期报错提前到生成期校验，带原因重生成一次。

_SQL_RESERVED = frozenset(
    """
    SELECT FROM WHERE GROUP BY ORDER HAVING JOIN LEFT RIGHT INNER OUTER FULL CROSS ON
    AND OR NOT IN IS NULL LIKE ILIKE BETWEEN EXISTS CASE WHEN THEN ELSE END DISTINCT
    LIMIT OFFSET ASC DESC UNION ALL INTERSECT EXCEPT WITH RECURSIVE
    SUM AVG COUNT MAX MIN ROUND COALESCE NULLIF CAST REGEXP_REPLACE REPLACE
    SUBSTRING LENGTH LOWER UPPER TRIM ABS EXTRACT OVER PARTITION RANK DENSE_RANK
    ROW_NUMBER FIRST_VALUE LAST_VALUE LAG LEAD
    INTEGER INT NUMERIC DECIMAL VARCHAR TEXT BOOLEAN DATE DATETIME TIMESTAMP REAL
    FLOAT DOUBLE BIGINT SMALLINT YEAR MONTH DAY HOUR MINUTE SECOND EPOCH AS
    """.split()
)

# 标识符：双引号（表/列名）| 中文+字母数字混合标识符（词条id）| ASCII 标识符
_SQL_IDENT_RE = re.compile(
    r'"(?:[^"]+)"'
    r'|[\u4e00-\u9fff]+[A-Za-z0-9_]*'
    r'|[A-Za-z_][A-Za-z0-9_]*'
)


def _mask_string_literals(sql):
    """单引号字符串字面量遮蔽（含 '' 转义）为空串，防内容被误当标识符。"""
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _extract_table_aliases(sql):
    """提取 FROM/JOIN 表别名映射 {别名: 表名}（含 CTE 名）。"""
    aliases = {}
    for m in re.finditer(
        r"\b(?:FROM|JOIN)\s+"
        r"(?:(?:\"[^\"]+\"|[A-Za-z0-9_]+)\s*\.\s*)?"
        r"(?:\"[^\"]+\"|[A-Za-z0-9_]+|[\u4e00-\u9fff]+)"
        r"(?:\s+AS\s+|\s+)(?P<alias>\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+)",
        sql, re.IGNORECASE,
    ):
        alias = m.group("alias").strip('"')
        if alias.upper() in _SQL_RESERVED:
            continue
        tm = _TABLE_REF_RE.search(sql[m.start():m.end()])
        if not tm:
            continue
        if tm.group("qualified"):
            _, table = _split_qualified(tm.group("qualified"))
        else:
            table = tm.group("bare").strip('"')
        aliases[alias] = table
    # CTE 名视为别名（WITH cte AS (...)）
    for m in re.finditer(
        r"\bWITH\s+([A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+)\s+AS\s*\(",
        sql, re.IGNORECASE,
    ):
        aliases[m.group(1)] = m.group(1)
    return aliases


def _extract_select_aliases(sql):
    """提取 SELECT 列表中的 AS 别名（含无 AS 的尾标识符），校验时跳过。"""
    aliases = set()
    m = re.search(r"\bSELECT\s+(.*?)\s+FROM", sql, re.IGNORECASE | re.DOTALL)
    if not m:
        return aliases
    for item in re.split(r",(?![^()]*\))", m.group(1)):
        am = re.search(
            r"\bAS\s+(\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+)\s*$",
            item.strip(), re.IGNORECASE)
        if am:
            aliases.add(am.group(1).strip('"'))
            continue
        tm = re.search(
            r"(\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+)\s*$",
            item.strip())
        # 仅当前面还有表达式时尾标识符才是别名（裸列引用不是别名）
        if tm and tm.start() > 0:
            aliases.add(tm.group(1).strip('"'))
    return aliases


def validate_sql_columns(sql, table_columns):
    """列级存在性校验（P0-2）：SQL 引用的列必须存在于已引用表的真实列。

    Args:
        sql: 生成的 SELECT 语句
        table_columns: {表名: [列名...]}（来自 database_schema.json）；None/空跳过

    Returns:
        tuple[bool, str]: (是否通过, 未通过原因；通过时原因为空)
    """
    if not sql or not table_columns:
        return True, ""
    masked = _mask_string_literals(sql)
    tables_used = extract_table_names(sql)
    if not tables_used:
        return True, ""
    union = set()
    for t in tables_used:
        union.update(table_columns.get(t, []))
    if not union:
        return True, ""  # 无列信息，降级跳过

    aliases = _extract_table_aliases(masked)
    select_aliases = _extract_select_aliases(masked)
    # 充当限定符（alias. 或 table.）的标识符 → 别名/表名，不是列
    qualifiers = {m.group(1) for m in re.finditer(
        r"([A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+[A-Za-z0-9_]*)\s*\.\s*[\"A-Za-z0-9_\u4e00-\u9fff]",
        masked)}
    table_lower = {t.lower() for t in tables_used}

    problems = []
    for m in _SQL_IDENT_RE.finditer(masked):
        tok = m.group(0)
        col = tok.strip('"')
        if col.upper() in _SQL_RESERVED:
            continue
        after = masked[m.end():].lstrip()
        if after.startswith("(") or after.startswith("."):
            continue  # 函数名 / 限定符
        before = masked[:m.start()]
        if before.rstrip().endswith("."):
            # 限定引用 alias.col / table.col：取紧邻 '.' 的限定符，按限定符解析目标表
            _qm = re.search(
                r'([A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fff]+[A-Za-z0-9_]*|"[^"]+")\s*\.\s*$',
                before.rstrip())
            qual = _qm.group(1).strip('"') if _qm else ""
            target = aliases.get(qual) or (qual if qual.lower() in table_lower else None)
            if target is not None:
                if col not in table_columns.get(target, []):
                    problems.append(
                        f"列「{col}」不存在于表「{target}」（可用列："
                        f"{'、'.join(table_columns.get(target, [])) or '无'}）")
                continue
            # 限定符无法解析（如 schema 名）→ 按 union 检查
        if col in select_aliases or col in aliases or col in qualifiers:
            continue
        if col.lower() in table_lower:
            continue
        if before.rstrip().endswith(")"):
            continue  # 子查询别名（) t / ) AS t）
        if col not in union:
            shown = "、".join(sorted(union)[:30])
            problems.append(
                f"列「{col}」不存在于任何已引用表（可用列：{shown}{'…' if len(union) > 30 else ''}）")
    if problems:
        return False, "SQL 引用了不存在的列：" + "；".join(dict.fromkeys(problems))
    return True, ""


def load_table_columns(schema, minio_cfg=None, assets_dir=None):
    """读取 database_schema.json 的 {表名: [字段名...]} 映射（P0-2）。

    读取顺序：MinIO {bucket}/{schema}/database_schema.json → assets_dir
    （容器内 /assets）→ skill 本地 data/{schema}/database_schema.json。
    读取失败/文件缺失返回 None（调用方跳过列校验，不阻断流程）。
    """
    content = None
    if minio_cfg and schema:
        try:
            from minio import Minio

            mc = Minio(minio_cfg["endpoint"], access_key=minio_cfg["access_key"],
                       secret_key=minio_cfg["secret_key"], secure=False)
            resp = mc.get_object(minio_cfg["bucket"], f"{schema}/database_schema.json")
            try:
                content = resp.read().decode("utf-8")
            finally:
                resp.close()
                resp.release_conn()
        except Exception:
            content = None
    if content is None and assets_dir and schema:
        try:
            with open(_os.path.join(assets_dir, schema, "database_schema.json"),
                      encoding="utf-8") as f:
                content = f.read()
        except (OSError, FileNotFoundError):
            content = None
    if content is None and schema:
        _skill_root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        try:
            with open(_os.path.join(_skill_root, "data", schema, "database_schema.json"),
                      encoding="utf-8") as f:
                content = f.read()
        except (OSError, FileNotFoundError):
            content = None
    if not content:
        return None
    try:
        data = json.loads(content)
        return {t.get("表名"): [c.get("字段名") for c in t.get("columns", [])]
                for t in data.get("tables", []) if t.get("表名")}
    except Exception:
        return None


def validate_sql_semantics(sql, question):
    """SQL 语义校验：禁 CROSS JOIN + 引号闭合检查。

    口径一致性由 SQL 生成 prompt（规则 6/7）保证，此处不做关键词匹配——
    关键词匹配依赖硬编码的领域词表，无法通用。如果 LLM 违反了口径规则，
    结果仍会正确（只是排序字段不同），属于可用性降级而非安全风险。

    引号检查针对实际故障：模型偶发丢右引号（如 "import_volume 未闭合），
    未闭合的双引号会把后续 SQL 吞入标识符，执行时报
    「trailing junk after numeric literal」等费解错误。

    Args:
        sql: 生成的 SQL 文本
        question: 用户原始问题（保留签名兼容性，当前版本未使用）

    Returns:
        tuple[bool, str]: (是否通过, 未通过原因；通过时原因为空)
    """
    if not sql:
        return False, "SQL 为空"
    upper = sql.upper()
    if "CROSS JOIN" in upper:
        return False, "SQL 含 CROSS JOIN（多维度下钻应用独立 GROUP BY 查询）"
    if sql.count('"') % 2 != 0:
        return False, ("SQL 双引号数量为奇数（引号未闭合）：通常是列名/表名引用丢了右引号，"
                       "会把后续 SQL 吞入字符串导致执行失败，请检查所有双引号成对")
    return True, ""


def _strip_sql_fence(sql: str) -> str:
    """去掉 LLM 输出可能带上的 Markdown 代码块围栏（``` 首行/尾行）。

    仅处理以 ``` 开头的内容：去掉首行围栏行（含 ```sql 等语言标注）与
    尾部围栏行；无围栏时原样返回。generate_sql 与 regenerate_sql_with_values
    共用，保证重试路径与主路径对模型输出做同样处理。
    """
    if not sql.startswith("```"):
        return sql
    lines = sql.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def generate_sql(question, spec_content, task_id, llm_cfg, schema=None,
                 tables=None, answer_sql=None, table_columns=None):
    """阶段 5：LLM + 说明书生成 SQL（Design Doc §5.3 + §6 降级）。

    Args:
        question: 改写后的用户问题
        spec_content: database-spec.md 内容（可为空字符串）
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict
        schema: 目标 PostgreSQL schema 名（可选；提供时提示 LLM 用 "schema"."表名" 引用）
        tables: 可用表名清单（可选；提供时约束 LLM 只能引用这些表）
        answer_sql: 人工验证过的历史参考 SQL（可选；非空时注入「历史参考 SQL」提示段，
            仅参考结构/口径，禁止直接套用）

    Returns:
        str: 通过校验的 SQL 语句

    Raises:
        RuntimeError: SQL 生成或校验失败时
    """
    update_task(task_id, stage="generating_sql")
    user_prompt = f"用户问题：{question}\n\n"
    # 核心业务实体词必须体现在 WHERE 过滤（防漏过滤：问「网络设备」却查全品类）
    entities = _get_task_rewrite_entities(task_id)
    if entities:
        user_prompt += (
            f"问题的核心业务实体词（必须用说明书中对应字段/取值做 WHERE 过滤，"
            f"如 product_category = '网络设备'）：{'、'.join(entities)}\n"
            f"说明书中能找到对应字段/枚举值的实体词必须作为过滤条件，禁止遗漏；"
            f"说明书不存在的实体词忽略（可能属于其他数据集）。\n\n"
        )
    if schema:
        user_prompt += (
            f"数据表位于 PostgreSQL schema「{schema}」下。"
            f"引用表时务必使用 \"{schema}\".\"表名\" 的完整限定格式。\n\n"
        )
    if tables:
        user_prompt += (
            f"可用表名（只能引用以下表，禁止使用清单之外的任何表名）："
            f"{'、'.join(tables)}\n\n"
        )
    if spec_content:
        user_prompt += f"数据库说明书：\n{spec_content}"
    else:
        user_prompt += "（未找到数据库说明书，请基于常见业务表结构推断）"
    if answer_sql:
        user_prompt += (
            f"\n\n历史参考 SQL（人工验证过，仅供参考，禁止直接套用）：\n{answer_sql}\n\n"
            "使用规则：\n"
            "1. 仅参考其查询结构/聚合口径（如完成率分子分母独立聚合的写法）；\n"
            "2. 表名、列名必须以数据库说明书为准"
            + (f"（当前 schema 为「{schema}」）" if schema else "")
            + "；\n"
            "3. WHERE 过滤条件必须按当前用户问题重新判断，禁止照抄旧过滤值。"
        )
    logger.debug("SQL 生成 prompt:\n%s", user_prompt)

    try:
        sql = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SQL_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=SQL_TEMPERATURE,
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        sql = _strip_sql_fence(sql.strip())  # 去除可能的 Markdown 代码块包裹
    except Exception as exc:
        update_task(task_id, stage="failed", meta__error=f"SQL 生成失败: {exc}")
        raise RuntimeError(f"SQL 生成失败: {exc}") from exc

    if not sql or not sql.strip():
        update_task(task_id, stage="failed", meta__error="SQL 生成失败：LLM 返回空内容")
        raise RuntimeError("SQL 生成失败：LLM 返回空内容")

    if not validate_select_sql(sql):
        update_task(task_id, stage="failed", meta__error=f"SQL 校验不通过: {sql[:200]}")
        raise RuntimeError(f"SQL 安全校验不通过。生成的 SQL 被拒绝: {sql[:200]}")

    # 语义校验（口径一致 + 禁 CROSS JOIN + 表名存在性 + 列存在性）：不通过则带原因重生成一次
    ok, reason = validate_sql_semantics(sql, question)
    if ok:
        ok, reason = validate_sql_tables(sql, tables or [], schema)
    if ok and table_columns:
        ok, reason = validate_sql_columns(sql, table_columns)
    if not ok:
        ok2 = False
        retry_prompt = (
            f"{user_prompt}\n\n上次生成的 SQL 未通过校验：{reason}\n"
            f"请重新生成：{reason}"
        )
        logger.debug("SQL 校验未通过重试: %s", reason)
        try:
            sql2 = db_utils.call_chat(
                messages=[
                    {"role": "system", "content": SQL_SYSTEM_PROMPT},
                    {"role": "user", "content": retry_prompt},
                ],
                url=llm_cfg["url"],
                model=llm_cfg["model"],
                temperature=SQL_TEMPERATURE,
                max_tokens=llm_cfg.get("max_tokens", 2000),
                timeout=llm_cfg.get("timeout", 120),
            ).strip()
            sql2 = _strip_sql_fence(sql2)  # 去除可能的 Markdown 代码块包裹
            if sql2 and validate_select_sql(sql2):
                ok2, reason2 = validate_sql_semantics(sql2, question)
                if ok2:
                    ok2, reason2 = validate_sql_tables(sql2, tables or [], schema)
                if ok2 and table_columns:
                    ok2, reason2 = validate_sql_columns(sql2, table_columns)
                if ok2:
                    sql = sql2
                    update_task(task_id, meta__sql_retried=True)
        except Exception:
            # 重生成失败：保留原始 SQL（语义校验是增强项，不阻断主流程）
            pass
        if not ok2:
            update_task(task_id, meta__sql_semantic_warning=reason)

    update_task(task_id, artifacts__sql=sql)
    return sql


def qualify_table_names(sql, tables, schema):
    """把 SQL 中出现的裸表名限定为 "schema"."表名"（已限定的跳过）。

    同时修复 LLM 常见的表名前缀幻觉（fact_/dim_），将 SQL 中不匹配已知
    表名的 fact_xxx/dim_xxx 引用替换为 xxx（仅当 xxx 是已知表名时）。

    Args:
        sql: 原始 SQL
        tables: 候选表名列表（来自检索 chunk 的 tables 字段）
        schema: 目标 PostgreSQL schema 名

    Returns:
        str: 表名已限定的 SQL
    """
    qualified = sql

    # 1. 修复 LLM 表名前缀幻觉（fact_/dim_）
    for prefix in ("fact_", "dim_"):
        for t in (tables or []):
            prefixed = prefix + t
            esc_schema = re.escape(schema)
            esc_prefixed = re.escape(prefixed)
            # 匹配已限定的 "schema"."fact_xxx" 形式
            qualified = re.sub(
                r'"' + esc_schema + r'"\s*\.\s*"' + esc_prefixed + r'"',
                '"' + schema + '"."' + t + '"', qualified)
            # 匹配裸的 fact_xxx 表名（词边界）
            qualified = re.sub(
                r'(?<![A-Za-z0-9_])' + esc_prefixed + r'(?![A-Za-z0-9_])',
                t, qualified)

    # 2. 正常限定裸表名
    for t in tables or []:
        if not t:
            continue
        esc = re.escape(t)
        pattern = re.compile(
            r'(?<![A-Za-z0-9_\"\'\u4e00-\u9fff.])' + esc
            + r'(?![A-Za-z0-9_\"\'\u4e00-\u9fff])'
        )
        qualified = pattern.sub('"' + schema + '"."' + t + '"', qualified)
    return qualified

def execute_query(sql, task_id, pg_params, tables=None, schema=None, max_rows=500):
    """阶段 6：在 excel_qa 库执行 SELECT（Design Doc §5.3 + §6 降级）。

    Args:
        sql: 通过校验的 SELECT 语句
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        tables: 候选表名列表（可选；提供时对 SQL 裸表名做 schema 限定兜底）
        schema: 目标 PostgreSQL schema 名（可选，配合 tables 使用）
        max_rows: 最大返回行数（默认 500，可通过 MAX_QUERY_ROWS 环境变量配置）

    Returns:
        tuple[list[str], list[list]]: (列名列表, 行数据列表)

    Raises:
        RuntimeError: 查询执行失败时
    """
    update_task(task_id, stage="executing_sql")
    if tables and schema:
        sql = qualify_table_names(sql, tables, schema)
    logger.debug("执行 SQL: %s", sql)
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
                rows = cur.fetchmany(max_rows)
                columns = [desc[0] for desc in cur.description] if cur.description else []
    except psycopg.Error as exc:
        update_task(task_id, stage="failed",
                     meta__error=f"查询执行失败: {exc}")
        raise RuntimeError(f"查询执行失败: {exc}") from exc

    if not rows:
        update_task(task_id, artifacts__columns=columns, artifacts__rows=[])
        return columns, []

    update_task(task_id, artifacts__columns=columns, artifacts__rows=rows)
    logger.debug("查询返回 rows=%d", len(rows))
    return columns, rows


def regenerate_sql_with_values(question, spec_content, sql, evidence, task_id,
                               llm_cfg, schema=None, tables=None,
                               retry_model=None, table_columns=None):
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
    logger.debug("空结果重试 prompt（节选）: %s...", retry_prompt[:500])
    try:
        sql2 = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SQL_SYSTEM_PROMPT},
                {"role": "user", "content": retry_prompt},
            ],
            url=llm_cfg.get("url"), model=retry_model or llm_cfg.get("model"),
            temperature=0.2, max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        ).strip()
        sql2 = _strip_sql_fence(sql2)  # 与 generate_sql 一致：去 Markdown 代码块围栏
    except Exception as exc:
        update_task(task_id, meta__sql_retry_error=str(exc)[:200])
        return None
    if not sql2 or not validate_select_sql(sql2):
        return None
    ok, _ = validate_sql_tables(sql2, tables or [], schema)
    if ok and table_columns:
        ok, _ = validate_sql_columns(sql2, table_columns)
    if not ok:
        return None
    return sql2


# ── P1-8：执行失败按错误类型路由 ────────────────────────────
# 语法类（引号/关键字缺失）→ 只修语法；类型/单位类（varchar 上聚合、
# 带单位列未 cast）→ 追加类型重写与单位剥离指引；其余 → 两者都给。

_EXEC_ERROR_SYNTAX_MARKS = (
    "syntax error", "unterminated", "trailing junk", "at or near",
    "missing from-clause", "zero-length delimited", "end of input", "unexpected",
)
_EXEC_ERROR_TYPE_MARKS = (
    "operator does not exist", "cannot be cast", "invalid input syntax for type",
    "character varying", "numeric", "integer", "bigint", "double precision",
    "real", "text", "boolean", "date", "time",
)


def _classify_exec_error(error):
    """执行错误分类：syntax（语法）/ type（类型与单位剥离）/ other（其余）。"""
    err = (error or "").lower()
    if any(m in err for m in _EXEC_ERROR_SYNTAX_MARKS):
        return "syntax"
    if any(m in err for m in _EXEC_ERROR_TYPE_MARKS):
        return "type"
    return "other"


def _build_error_retry_prompt(question, error, sql, kind):
    """按错误类型构建执行失败重试 prompt（P1-8）。

    syntax：只修语法、保持意图；type：追加单位剥离 cast 与列类型重写指引；
    other：语法与类型提示都给（保持原行为）。
    """
    base = (
        f"用户问题：{question}\n\n"
        f"上次生成的 SQL 执行失败，PostgreSQL 错误信息：\n{(error or '')[:500]}\n\n"
        f"出错的 SQL：\n{sql}\n\n"
    )
    if kind == "syntax":
        return base + (
            "请修复 SQL 的语法问题（如引号未闭合、标识符拼写、数字字面量、"
            "关键字缺失等），保持查询意图完全不变，重新生成。只输出 SQL。"
        )
    if kind == "type":
        return base + (
            "SQL 执行失败是类型/单位问题。请检查：\n"
            "1. 是否存在「带单位文本列」（值如 30度/10万/500米）未剥离单位就做数值比较或聚合——"
            "需改为 CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) 后再比较/聚合"
            "（用正则剥全部非数字字符，容忍单位变体，勿用 REPLACE 只剥单个单位名）\n"
            "2. 聚合函数作用在错误的列类型上（如 varchar 列上 AVG/SUM）——按说明书字段类型"
            "重写聚合或先 CAST 为数值\n"
            "3. 需要时允许调整涉及的列，但保持查询意图与过滤条件不变。只输出 SQL。"
        )
    return base + (
        "请修复 SQL 的语法问题（如引号未闭合、标识符拼写、数字字面量、"
        "关键字缺失等），保持查询意图完全不变，重新生成。只输出 SQL。\n"
        "若错误信息含类型相关提示（如 operator does not exist / character varying / "
        "cannot be cast），优先检查：是否存在「带单位文本列」（值如 30度/10万）"
        "未剥离单位就被数值比较或聚合——需改为 "
        "CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) 后再比较/聚合"
        "（用正则剥全部非数字字符，容忍单位变体，勿用 REPLACE 只剥单个单位名）。"
    )

def regenerate_sql_with_error(question, spec_content, sql, error, task_id,
                              llm_cfg, schema=None, tables=None,
                              retry_model=None, table_columns=None):
    """SQL 执行失败后的 LLM 重试：注入 PG 错误信息，修复语法后重新生成。

    针对实际故障：模型偶发生成畸形 SQL（如引号未闭合），执行失败后
    ask_service 注入错误信息让 LLM 修复，避免「未找到相关数据（查询未能
    执行）」的费解死路。

    返回通过校验的新 SQL；校验失败/LLM 异常返回 None（调用方回退原错误信息）。
    """
    update_task(task_id, stage="generating_sql")
    # P1-8：按错误类型路由重试策略（语法类只修语法；类型/单位类追加 cast 指引）
    kind = _classify_exec_error(error)
    retry_prompt = _build_error_retry_prompt(question, error, sql, kind)
    logger.debug("执行失败重试 prompt（节选）: %s...", retry_prompt[:500])
    try:
        sql2 = db_utils.call_chat(
            messages=[
                {"role": "system", "content": SQL_SYSTEM_PROMPT},
                {"role": "user", "content": retry_prompt},
            ],
            url=llm_cfg.get("url"), model=retry_model or llm_cfg.get("model"),
            temperature=0.2, max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        ).strip()
        sql2 = _strip_sql_fence(sql2)  # 与 generate_sql 一致：去 Markdown 代码块围栏
    except Exception as exc:
        update_task(task_id, meta__sql_retry_error=str(exc)[:200])
        return None
    if not sql2 or not validate_select_sql(sql2):
        return None
    ok, _ = validate_sql_tables(sql2, tables or [], schema)
    if ok and table_columns:
        ok, _ = validate_sql_columns(sql2, table_columns)
    if not ok:
        return None
    update_task(task_id, artifacts__sql=sql2, meta__sql_retried=True)
    return sql2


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
        inner = val[1:-1]
        if val.startswith("("):
            # IN 列表：列表内含字符串字面量才视为文本比较；
            # 纯数字列表（id IN (1,2)）与年份列表（year IN ('2025','2026')）排除
            m_lit = re.search(r"['\"]([^'\"]*)['\"]", inner)
            if not m_lit:
                continue
            literal = m_lit.group(1)
        elif val.startswith("'") or val.startswith('"'):
            literal = inner
        else:
            continue  # 数字/标识符比较
        if not literal:
            continue
        if literal.isdigit() or (len(literal) >= 4 and literal[:4].isdigit()):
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
        with psycopg.connect(dbname=pg_params.get("database"),
                             host=pg_params.get("host"),
                             port=pg_params.get("port"),
                             user=pg_params.get("user"),
                             password=pg_params.get("password"),
                             autocommit=True, connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("SET statement_timeout = '10s'")
                cur.execute(sql)
                return [str(r[0]) for r in cur.fetchmany(limit)]
    except Exception:
        return []


_GENERIC_TERMS = ("省", "市", "县", "年", "月", "接收站")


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


SUMMARY_SYSTEM_PROMPT = (
    "你是一个数据整理助手，负责把查询结果整理成自然语言回答，**不是计算器**。"
    "SQL 已完成全部计算，你只做表述整理。\n"
    "规则：\n"
    "1. 只输出对用户问题的业务回答，不要输出 SQL、数据来源、topic、Excel 文件名等任何技术细节\n"
    "2. 金额保留2位小数（如 763,808.75元），百分比保留2位小数（如 18.21%）\n"
    "3. **禁止自行计算**：回答中出现的所有数字必须直接来自查询结果；"
    "禁止计算或推导 SQL 未返回的任何指标（如占比、比率、毛利率、合计、换算口径）"
    "——需要计算的指标应在 SQL 中查询；数字表述只做格式转换（如 1746468.21 → 174.65万元）\n"
    "4. 不要编造数据，只根据查询结果回答；问题要求但查询结果未包含的指标/维度，"
    "明确说「未查询/无法提供」，禁止用其他指标替代或自行计算\n"
    "5. 如果查询结果为空，直接说「未找到相关数据」\n"
    "6. 回答中不要出现「根据查询结果」「数据来源」「topic」「SQL」等字样\n"
    "7. 优先直接引用「维度汇总（程序计算）」中的数字，禁止自行重算；"
    "若结果标注「仅展示前N行，其余已省略」，禁止把已展示行的加总当作完整合计，"
    "应只陈述已展示的行或说明存在省略"
)


def _is_numeric_value(value):
    """值是否可转数值（int/float/Decimal 等）。"""
    if value is None:
        return False
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


def compute_dimension_rollup(columns, rows, sql):
    """多维度组合行 → 各维度小计（仅加总型指标），供答案层直接引用。

    适用场景：SQL 按多个维度 GROUP BY（如 酒店×渠道×会员），而问题需要
    单维度汇总（渠道总额、会员总额）。本函数做确定性加总，不依赖任何业务
    字段知识，对任意数据集通用：

    - 非数值列 = 维度；数值列 = 指标（纯结构判断，不看值的内容）
    - 仅 SQL 中以 SUM() 聚合的指标参与加总（AVG/COUNT/MAX/MIN 跳过——
      求和无意义且会算错）
    - 维度列 < 2、无线可加指标、或行数不足时返回 None（无需汇总的场景
      行为与原先完全一致）

    Args:
        columns: 查询结果列名列表
        rows: 查询结果行（值与列一一对应，可为 Decimal/int/float/str）
        sql: 执行的 SQL 文本（用于识别 SUM 聚合的结果列别名）

    Returns:
        str | None: 维度汇总文本（各维度小计 + 占比 + 总计），不适用时返回 None
    """
    if not rows or len(rows) < 2:
        return None
    # ① 结构判断：数值列 = 指标，非数值列 = 维度
    numeric_idx, dim_idx = [], []
    for i, _col in enumerate(columns):
        vals = [r[i] for r in rows if r[i] is not None]
        if vals and all(_is_numeric_value(v) for v in vals):
            numeric_idx.append(i)
        else:
            dim_idx.append(i)
    if len(dim_idx) < 2 or not numeric_idx:
        return None
    # ② 从 SQL 提取以 SUM() 聚合的结果列别名
    #    （取括号深度为 0 的主 SELECT，跳过 WHERE 子查询与 WITH CTE 内部；
    #    处理 ROUND(SUM(...),2) AS x 包裹形态）
    sum_aliases: set[str] = set()
    main_select = None
    for m in re.finditer(r"SELECT\s+(.*?)\s+FROM", sql, re.IGNORECASE | re.DOTALL):
        prefix = sql[:m.start()]
        if prefix.count("(") == prefix.count(")"):
            main_select = m
            break
    if main_select:
        select_list = main_select.group(1)
        for item in re.split(r",(?![^()]*\))", select_list):
            if re.search(r"\bSUM\s*\(", item, re.IGNORECASE):
                alias = re.search(
                    r"(?:AS\s+)?[\"']?([A-Za-z_一-鿿][A-Za-z0-9_一-鿿]*)[\"']?\s*$",
                    item,
                )
                if alias:
                    sum_aliases.add(alias.group(1).lower())
    sum_idx = [i for i in numeric_idx if str(columns[i]).lower() in sum_aliases]
    if not sum_idx:
        return None
    # ③ 逐维度分组求和 + 占比 + 总计
    measures = [str(columns[i]) for i in sum_idx]
    grand = {m: sum(float(r[j] or 0) for r in rows) for m, j in zip(measures, sum_idx)}
    lines = []
    for i in dim_idx:
        groups: dict[str, dict[str, float]] = {}
        for r in rows:
            key = str(r[i] if r[i] is not None else "(空)")
            g = groups.setdefault(key, {m: 0.0 for m in measures})
            for m, j in zip(measures, sum_idx):
                g[m] += float(r[j] or 0)
        segs = []
        for key, g in sorted(groups.items(), key=lambda kv: -kv[1][measures[0]]):
            first = f"{key}={g[measures[0]]:,.2f}"
            if grand[measures[0]]:
                first += f"（占比{100 * g[measures[0]] / grand[measures[0]]:.2f}%）"
            extra = "".join(f"，{m}={g[m]:,.2f}" for m in measures[1:])
            segs.append(first + extra)
        lines.append(f"{columns[i]}: " + ", ".join(segs))
    if grand[measures[0]]:
        lines.append(f"总计: {grand[measures[0]]:,.2f}")
    return "\n".join(lines)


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
        # 行窗口：曾经只传前 10 行，组合维度（如渠道×会员）结果被截断后 LLM
        # 加总丢数（漏 897.00 / 1,516.20 即第 11+ 行被截断）。扩大到 50 行，
        # 仍远低于 MAX_QUERY_ROWS(500)；超过时明确告知还有更多行，禁止加总。
        result_text += f"数据: {json.dumps(rows[:50], ensure_ascii=False, default=str)}"
        if len(rows) > 50:
            result_text += "\n（结果超过 50 行，仅展示前 50 行，其余已省略）"
        # 多维度组合行 → 程序先算好各维度小计（确定性加总，LLM 只读不重算）
        rollup = compute_dimension_rollup(columns, rows, sql)
        if rollup:
            result_text += f"\n维度汇总（程序计算，可直接引用，禁止自行重算）:\n{rollup}"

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
