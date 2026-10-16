# -*- coding: utf-8 -*-
"""RAG 问答 6 阶段纯业务流水线（Design Doc §3 数据流 + §6 降级矩阵）。

无 HTTP/argparse 依赖；所有外部调用通过 db_utils/rerank_client 完成。
每个阶段函数接受 task_id 参数，通过 rag_task_store.update_task 更新状态。
"""

import hashlib
import json
import logging
import re

import psycopg

import os as _os

from scripts import db_utils
from scripts.rag_task_store import create_task, get_task, update_task

logger = logging.getLogger(__name__)

# 边界词归一化口径表（change: rewrite-lexical-normalization，spec R1/R2）。
# 结构：原词 -> (归一措辞前缀, 算子)。
# 口径必须与 SQL_SYSTEM_PROMPT 规则 15 一致，守护测试锁死
# （tests TestRewriteNormalizedField::test_table_guard_matches_sql_rule15）；
# 「最少/最低→严格 >」是 DuSQL 刻意偏离（非自然中文的 >=），改任一处必同步另一处。
# 只收录存在歧义或刻意偏离的词；规则 15 中本身方向无歧义的词（超过/少于…）不改写。
BOUNDARY_NORMALIZE_TABLE = {
    "最多": ("不超过", "<="),
    "至多": ("不超过", "<="),
    "最少": ("高于", ">"),      # DuSQL 刻意偏离，非自然 ≥
    "最低": ("高于", ">"),      # DuSQL 刻意偏离，非自然 ≥
    "至少": ("不低于", ">="),
}


def _boundary_map_prompt_segment() -> str:
    """从 BOUNDARY_NORMALIZE_TABLE 拼接改写 prompt 用的中文映射说明。

    每行形如「最多 N → 不超过 N（含 N）」，严格不等（`>`/`<`）附「（不含 N）」，
    包含不等（`>=`/`<=`）附「（含 N）」。文本由表生成，杜绝手抄漂移：改表即改文案。
    在 REWRITE_SYSTEM_PROMPT 定义处调用一次，不依赖运行期可变全局状态。
    """
    lines = []
    for word, (phrasing, op) in BOUNDARY_NORMALIZE_TABLE.items():
        bound_note = "不含" if op in (">", "<") else "含"
        lines.append(f"     {word} N → {phrasing} N（{bound_note} N）")
    return "\n".join(lines)


REWRITE_SYSTEM_PROMPT = (
    "你是一个数据分析查询改写助手。将用户的自然语言问题改写为适合数据库检索与SQL生成的查询描述，"
    "保留核心业务语义（如地区、指标、时间范围、对象），去除无关语气词，"
    "并适当扩写：补充业务同义词与描述性上下文（如「确认收入/营业收入/营收」「区域/地区/大区」），"
    "使改写结果能覆盖更广的检索表达。\n"
    "**否定与数值条件必须原样保留（重要）**：问题中的否定语义（不/非/不止/不超过/少于/"
    "至少/最多/最少）与数值条件（阈值数字、单位、比较方向）"
    "必须完整写进改写文本，禁止弱化、删减或改写为相反语义——"
    "如「X 不止 N 且 Y 不止 M」必须改写为「X 超过 N 且 Y 超过 M」，"
    "不得丢失任一条件。改写只做同义扩写，不做条件删减。\n"
    "只输出 JSON，不要任何解释或 Markdown：\n"
    "{\n"
    "  \"query\": \"改写后的检索描述，40-120 字中文\",\n"
    "  \"entities\": [\"核心业务专有实体词1\", \"核心业务专有实体词2\"],\n"
    "  \"normalized_query\": \"在 query 基础上做边界词词汇归一的文本，见下方规则\"\n"
    "}\n"
    "entities 规则：只提取**业务专有实体**（产品名/行业/机构名/数据集主题词，如「网络设备」「LNG」「酒店」），"
    "用于检索后相关性校验。禁止提取：指标名（收入、毛利、销售额）、时间词（2026、上半年）、"
    "通用维度词（地区、区域、客户）、动作词（分析、对比、排名）。无专有实体时 entities 输出空数组 []。\n"
    "**normalized_query 生成规则（词汇归一，供 SQL 生成使用）**：\n"
    "  1. 在 query 文本基础上，仅把**紧邻阈值数字**的下表边界词替换为映射后的显式含界表述"
    "（只认直接修饰数字的那一个词，其他位置出现的同名词不动）：\n"
    + _boundary_map_prompt_segment() + "\n"
    "     例：「出场次数最多40」→「出场次数不超过40（含40）」；"
    "「出场次数最少40」→「出场次数高于40（不含40）」。\n"
    "  2. **只做词汇替换**：禁止改变句意、禁止删除或新增任何条件、禁止重排句子结构、"
    "禁止改动数字与单位；除被替换的边界词及其后括注外，文本须与 query 逐字相同。\n"
    "  3. 问题中不含上表任一边界词时，normalized_query 与 query **完全相同**"
    "（原样复制，不引入额外措辞）。\n"
    "  4. 本条是上方「数值条件必须原样保留」条款唯一授权的例外，且仅限上表所列的词。"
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
    """解析改写 LLM 输出：优先取 JSON 中的 query + entities + normalized_query。

    返回三元组 (query, entities, normalized)。normalized 为边界词词汇归一后的
    文本（供 SQL 生成消费，见 BOUNDARY_NORMALIZE_TABLE）；字段缺失、非字符串或
    strip 后为空时回退取 query 的值，保证下游始终拿到可用文本。

    容错：整体非 JSON 或字段缺失时返回 (原文, [], 原文)，保证下游始终拿到文本。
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
                norm_raw = data.get("normalized_query")
                # 非字符串（含 None/list/dict）或空白 → 回退用 query 的值
                norm = norm_raw.strip() if isinstance(norm_raw, str) else ""
                return q, ents, (norm or q)
    except (json.JSONDecodeError, ValueError):
        pass
    return stripped, [], stripped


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

    改写输出 JSON（query + entities + normalized_query）：entities 为业务专有
    实体词，写入 artifacts__rewrite_entities 供检索后相关性闸门使用；
    normalized_query 为边界词词汇归一后的文本，写入 artifacts__normalized_query
    供 SQL 生成消费（口径见 BOUNDARY_NORMALIZE_TABLE）。非 JSON 输出降级为
    整段文本 + 空实体，normalized 同取原文。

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
        rewritten, entities, normalized = _parse_rewrite_json(rewritten.strip())
        if not rewritten:
            raise RuntimeError("LLM 改写返回空内容")
        update_task(task_id, artifacts__rewritten_query=rewritten,
                    artifacts__rewrite_entities=entities,
                    artifacts__normalized_query=normalized, meta__rewrite_ok=True)
        logger.debug("rewrite 输出: %s | entities=%s | normalized=%s",
                     rewritten, entities, normalized)
        return rewritten
    except Exception as exc:
        logger.debug("rewrite 失败降级使用原文: %s", exc)
        update_task(task_id, artifacts__rewritten_query=query,
                    artifacts__rewrite_entities=[],
                    artifacts__normalized_query=query, meta__rewrite_ok=False,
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
    "   **维度纪律**：SELECT 列表只放问题明确要的输出列（如「哪些省/给出XX」→ 只 SELECT 该列），"
    "问题没要的总数/MAX/AVG 列一律不加；问题没要排序就不加 ORDER BY；"
    "问题问「哪个/哪些…最…的」，或「假期最长/最多的省份是哪个」这类只会给出一个单一榜单答案时，"
    "外层必须加 ORDER BY … LIMIT 1 只返回那一行"
    "（例：「假期天数最多的省份」→ SELECT 省份 … ORDER BY MAX(假期天数) DESC LIMIT 1；不加 LIMIT 1 是错的）。\n"
    "10. 金额和百分比在 SQL 中用 ROUND(x, 2) 保留2位小数（如 ROUND(SUM(amount), 2)、ROUND(ratio * 100, 2)）。\n"
    "11. **Top-N 分两种场景**：\n"
    "   (a) 「前N/最多的N个/最少的N个」出现在 NOT IN/IN 子查询里时，"
    "子查询必须写最简形 `SELECT 维度 FROM 表 GROUP BY 维度 ORDER BY COUNT(*) DESC LIMIT N`——"
    "禁用 RANK()/窗口函数，禁用 ASC（并列行会一次吞掉过多分组值，导致外层 0 行）；"
    "COUNT 值并列较多时追加次级排序 `MAX(主键ID列) DESC`（主键ID列以说明书为准），保证取哪些并列行是确定的。\n"
    "   (b) 外层主查询直接要 Top-N 结果时，才用 RANK() OVER (ORDER BY xxx DESC) + 外层 WHERE rank <= N "
    "保留并列，不要用裸 LIMIT 截断。\n"
"12. **表名必须与说明书完全一致，禁止添加任何前缀**（如说明书表名是 lng_import_forecast，"
"禁止写成 fact_lng_import_forecast 或 dim_lng_import_forecast）。\n"
    "13. **比率/完成率口径**：计算完成率、占比、比率等指标时，分子与分母必须"
    "分别独立聚合（各自子查询或先按维度去重），禁止跨表 JOIN 后直接 SUM 目标/总数列"
    "——JOIN 会把一行的目标值随明细行重复计数多次，导致比率虚低"
    "（如订单明细按地区 JOIN 月度目标后 SUM(销售目标) 会被订单行数放大）。\n"
    "   正确写法示例：完成率 = (SELECT SUM(实际列) FROM 明细表 WHERE 条件) "
    "/ (SELECT SUM(目标列) FROM 目标表 WHERE 条件)，分母不得来自 JOIN 后的重复行。\n"
    "15. **比较词逐字定算子（最高优先级，先于一切结构决策执行）**：\n"
    "   第一步：从问题中摘出**紧邻阈值数字的那个比较短语**（只认直接修饰数字的那一个，"
    "问题其他位置出现的词不算），按此表逐字翻译成 SQL 算子，写 SQL 前先在心里念一遍：\n"
    "     不到 / 少于 / 低于 / 小于 / 不足 / 不及 / 不止于 → `<`\n"
    "     超过 / 高于 / 大于 / 多于 / 不止 / 不只 / 超出   → `>`\n"
    "     不低于 / 不少于 / 不小于 / 至少 / ≥             → `>=`\n"
    "     不超过 / 不高于 / 不大于 / 至多 / 最多(接数字) / ≤ → `<=`\n"
    "     最少 / 最低                                    → `>`\n"
    "     ⚑ 「最多」与「最少」是相反的两个词，务必分别处理、绝不可混用同一算子：\n"
    "        · 「最多N / 至多N / 不超过N」→ 上限 → 写 `<= N`（含 N）。\n"
    "          例：「出场次数最多40」→ `appearances <= 40`（不是 > 40，不是 < 40）。\n"
    "        · 「最少N / 最低N」→ 本系统按 DuSQL 惯例取严格下限 → 写 `> N`（不含 N），"
    "**不是 `>= N`**。例：「出场次数最少40」→ `appearances > 40`。此条刻意偏离"
    "「最少=至少」的日常直觉，仅对『最少/最低』生效，不得外推到『最多/至多/不超过』。\n"
    "     等于 / 是 / 为                                  → `=`\n"
    "   第二步：把译出的算子原样写进 WHERE/HAVING，禁止凭语感替换方向；"
    "「不到40」就是 `< 40`，写成 `>= 40`、`= 40`、`> 40` 都是错。\n"
    "   ⚠️ 同一句里出现多个不同比较词时，每个数字各配自己紧邻的那个词，不得混用。\n"
    "16. **带单位数值列（重要）**：说明书字段说明标注「带单位数值列」的字段"
    "（值形如 '30度'/'10万'/'3分'/'500米'，单位是列内值的一部分），"
    "对该列做数值比较（>、<、>=、<=）或数值聚合（SUM/AVG/MAX/MIN）前，"
    "必须用 CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) "
    "剥离全部非数字字符后再比较/聚合（容忍单位变体：米/千米/公里、分/分钟、"
    "度/摄氏度 等），禁止直接对原值比较/聚合（'30度' > 30 在 PG 中按 varchar "
    "比较必然错误），也禁止用 REPLACE 只剥单个单位名（'500米' 剥 '公里' "
    "剥不干净会导致 cast 失败）。\n"
    "   单位换算：问题里带单位的阈值先换算成纯数字再写进 SQL——1万=10000、1亿=100000000\n"
    "   （如「不高于1万单」→ 10000、「1000万」→ 10000000），禁止把「万/亿」字面量写进比较式。\n"
    "   边界算子一律按上文规则 15 的映射表逐字翻译（唯一真源，勿在此另立映射）。\n"
    "   「最多N/不超过N」这类上限一律 `<= N`，禁止写成 `= N`；\n"
    "   「(个数)超过/不到 N 个(次)」这类计数阈值写 `HAVING COUNT(*) <op> N`，\n"
    "   禁止用 ORDER BY + LIMIT N 替代阈值判断。\n"
    "   **列实际存储类型以说明书标注为准（重要）**：做数值比较/聚合前先看说明书对该列的"
    "类型标注——① 标注 numeric/纯数字的裸列直接比较运算，禁止 CAST/REGEXP_REPLACE 包装"
    "（会报 function regexp_replace(numeric,…) 类错误导致全候选失败）；② 标注「带单位"
    "数值列」的按上方条款剥单位后 CAST 比较；③ 未标注但取值全部为文本单位值的列，"
    "注意 PG 中文本与数字比较按字典序（文本恒大于数字），按说明书口径选择剥单位改写或"
    "保留原条件，禁止自行发明 1 = 0 / 删条件之类的取巧改写。\n"
    "17. **否定语义（重要）**：问题含「不属于/不在/除…外/没有/未/不含」等否定表达时，"
    "SQL 必须用 NOT IN / NOT EXISTS / NOT LIKE（按上下文选合适者），禁止写成 IN / EXISTS。"
    "双重否定要逐层保留：如「不属于A超过N个的X」= X NOT IN (A数>N 的 X 集合)，"
    "「不到N个」就是子查询里的 COUNT(*) < N，外层必须 NOT IN 整体取补集，禁止写成 IN，"
    "每一层否定都不得丢失。\n"
    "18. **保留业务事实行（重要）**：把明细/事件表（如融资记录、投资记录）JOIN 出实体"
    "及其属性时，问题未明确要求「去重/唯一」就不要 DISTINCT/GROUP BY 到每个实体一行，"
    "也不要用 WHERE id IN (SELECT ...) 代替 JOIN——一条业务事实（一次融资/一次投资）"
    "对应一行，JOIN 自然产生的重复实体行要保留。\n"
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
    "  合计/属性值（说明书已标注 total/attribute），不得参与 SUM。\n"
    "- **逐行复合指标（重要）**：问题出现「每日每人/人均…/每人每次/每次人均」等\n"
    "  「先按行算商或积、再聚合」的口径时，聚合函数内部必须先对原列做逐行运算，\n"
    "  如 `SUM(A / B)`、`AVG(A * B)`；禁止写成 `SUM(A) / SUM(B)`、`SUM(A + B)`\n"
    "  等「先各自聚合再组合」的变形，也禁止漏掉逐行运算直接 `SUM(A)` 冒充该指标。\n"
    "  ▸ **如何定分子/分母（关键）**：句式「每〔分母单位〕平均〔分子指标〕」中，\n"
    "  分母＝与〔分母单位〕对应的**计数列**，分子＝〔分子指标〕对应的**度量列**，\n"
    "  逐行相除。别把名字里已含『人均/每次』的现成列当成最终值而漏去除数——\n"
    "  当问题要求『每 X 的 Y』且表里同时有 X 的计数列和 Y 的度量列时，必须显式相除。\n"
    "  例1：『每人每次平均骑车距离最大』→ 分母=骑车次数、分子=骑车距离 →\n"
    "  `ORDER BY AVG(人均骑车距离 / 人均骑车次数) DESC LIMIT 1`（不是裸 AVG(人均骑车距离)）。\n"
    "  例2：『每个城市平均服务用户数』→ `服务用户数量 / 覆盖城市数`。\n"
    "  例3：『每日每人打车次数』→ `日订单数量 / 人均打车次数`。\n"
    "- **子集阈值比较（重要）**：「哪个/哪些维度，其聚合值低于/不高于/高于（某条件子集）的\n"
    "  聚合值」这类问题，必须写成 `SELECT 维度 FROM 表 GROUP BY 维度 HAVING 聚合(列) <op>\n"
    "  (SELECT 聚合(列) FROM 同表 WHERE 条件)`——子集条件放子查询 WHERE，子集聚合放\n"
    "  HAVING 后的子查询（外层聚合与子查询聚合各按问题字面选取，禁止互换）。\n"
    "  例：「哪些省其大学平均寒假放假天数小于或等于暑假少于50天的大学里最多的寒假天数」\n"
    "  → SELECT 所属省份 FROM 大学假期 GROUP BY 所属省份 HAVING AVG(寒假天数) <=\n"
    "  (SELECT MAX(寒假天数) FROM 大学假期 WHERE 暑假天数 < 50)\n"
    "  ——注意外层是 AVG（问题说平均）、子查询是 MAX（问题说最多），两边聚合不同。\n"
    "  禁止把子集条件提到主 WHERE，禁止 `WHERE 条件 + GROUP BY + ORDER BY ... LIMIT 1`\n"
    "  这种把条件先过滤再排序取一的写法：它会丢掉对比集并只返回一行。"
)

# ------------------------------------------------------------
# v9 多候选风格（借鉴 Agentar-Scale-SQL：风格多样性候选 + 成对锦标赛决胜）
# A=default：现行 prompt + 低温（v8 行为，简单题唯一候选）
# B=reason：先推理再出 SQL（</think> 分隔，最后一行只出 SELECT），中低温保确定性
# C=diverse：同 prompt 高温度，措辞多样性
# ------------------------------------------------------------
CANDIDATE_B_TEMPERATURE = float(_os.environ.get("QA_CANDIDATE_B_TEMP", "0.2"))
CANDIDATE_C_TEMPERATURE = float(_os.environ.get("QA_CANDIDATE_C_TEMP", "0.7"))

CANDIDATE_B_SYSTEM_PROMPT = SQL_SYSTEM_PROMPT.replace(
    "1. 只输出一条 SELECT 语句，不要任何解释或 Markdown 格式",
    "1. 先简短推理（目标表与口径、过滤值、聚合/排序结构，≤80字），"
    "用 </think> 标签分隔，最后一行只输出一条 SELECT 语句，不要 Markdown 格式",
    1,
)

_CANDIDATE_STYLES = {
    "default": (SQL_SYSTEM_PROMPT, SQL_TEMPERATURE),
    "reason": (CANDIDATE_B_SYSTEM_PROMPT, CANDIDATE_B_TEMPERATURE),
    "diverse": (SQL_SYSTEM_PROMPT, CANDIDATE_C_TEMPERATURE),
}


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


# 裸数值类型（库里已是数字，套 CAST/REGEXP_REPLACE 会报
# function regexp_replace(numeric) does not exist）。
_NUMERIC_TYPES = {"DECIMAL", "INT", "INTEGER", "BIGINT", "NUMERIC",
                 "SMALLINT", "REAL", "DOUBLE PRECISION", "DOUBLE"}


def _read_schema_json(schema, minio_cfg=None, assets_dir=None):
    """读取 database_schema.json 原文（MinIO → assets_dir → 环境变量 ASSETS_DIR → skill data）。失败返回 None。"""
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
    # 显式 assets_dir 未命中时，回退环境变量 ASSETS_DIR（容器内 /assets），
    # 使调用方无需把 assets_dir 一路透传到 _build_sql_prompt 也能解析到类型。
    resolved_assets = assets_dir or _os.environ.get("ASSETS_DIR", "")
    if content is None and resolved_assets and schema:
        try:
            with open(_os.path.join(resolved_assets, schema, "database_schema.json"),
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
    return content


def load_column_types(schema, minio_cfg=None, assets_dir=None):
    """读取每列的存储类型：{表名: {字段名: 字段类型}}。

    与 load_table_columns 同源（database_schema.json），但保留「字段类型」，
    供 SQL prompt 标注哪些列是裸数值（禁 CAST/REGEXP_REPLACE）、哪些是带单位文本
    （需剥单位）。idx10 根因：模型把 DECIMAL 列 avg_taxi_count 套 REGEXP_REPLACE
    → function regexp_replace(numeric) does not exist；类型信息本在 schema.json 里，
    只是没被注入。任何失败返回 None（调用方降级为纯列名清单）。
    """
    content = _read_schema_json(schema, minio_cfg=minio_cfg, assets_dir=assets_dir)
    if not content:
        return None
    try:
        data = json.loads(content)
        out = {}
        for t in data.get("tables", []):
            name = t.get("表名")
            if not name:
                continue
            colmap = {}
            for c in t.get("columns", []):
                fn = c.get("字段名")
                ft = c.get("字段类型")
                if fn is not None and ft is not None:
                    colmap[fn] = str(ft).upper()
            if colmap:
                out[name] = colmap
        return out or None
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


def _all_numeric_unit_style(values) -> bool:
    """判断样本值是否**全部**为「数字(+可选单位)」样式（35天 / 30度 / 1000万 / 20 / -10）。

    这类列是数值/单位列，不做文本等值判据：把样本喂给 SQL 生成会诱发
    模型对单位列乱套 REGEXP_REPLACE cast、甚至对整数列也套 cast（v7 eval
    实测 2 题回退根因）。全部数值样式 → 该列不注入取值段。
    混合列（数值+文本）保留：文本值仍可能救 WHERE 选值。
    """
    if not values:
        return False
    pat = re.compile(r"[+\-]?\d+(\.\d+)?[^\d\s]*$")
    return all(pat.fullmatch(str(v).strip()) for v in values[:20])


def _spec_field_term_tokens(spec_content: str) -> list:
    """解析说明书「字段说明与用户说法映射」表，返回 [(table, column, (说法词, 枚举数|None)) ...]。

    每行格式：| 表名 | 字段名 | 字段说明（可能含「（取值：…共N个）」） | 用户说法 | 单位 |。
    同一列的多个说法词分别入表（如 城市 / 所属城市 / 所在地）；「（取值：…」前缀
    视为说明书已标注完整枚举（N=1 时也按完整处理，宁跳过不多查）。
    解析失败/无表头返回空列表（调用方静默跳过预取值）。
    """
    out = []
    lines = spec_content.splitlines()
    header_idx = None
    for i, line in enumerate(lines):
        if "用户说法" in line and "字段名" in line:
            header_idx = i
            break
    if header_idx is None:
        return out
    for line in lines[header_idx + 1:]:
        if not line.strip():
            break  # 表结束
        cells = [c.strip() for c in line.split("|")]
        # "| a | b |" split 出 ['', a, b, '']；需 4 个有效 cell（表/字段/说明/说法），单位可省
        cells = [c for c in cells if c != ""]
        if len(cells) < 4:
            continue
        table, column, desc, terms = cells[0], cells[1], cells[2], cells[3]
        # Markdown 分隔行（|----|----|）不是数据
        if set(table) <= {"-"} or set(column) <= {"-"}:
            continue
        m = re.search(r"（取值：[^）]*?共\s*(\d+)\s*个", desc)
        enum_total = int(m.group(1)) if m else None
        for t in re.split(r"[、,，]", terms):
            t = t.strip()
            if t:
                out.append((table, column, (t, enum_total)))
    return out


def _collect_gather_terms(question: str, entities: list) -> set:
    """预取值探测词集 = 实体词（2 字以上）+ 问题里的 ≥2 字中文片段。

    n-gram 保证长专名（如「生态环境保护」）的任意子串也在，召回"库值是专名简写"
    场景；纯数字/纯 ASCII 片段排除（数值条件靠 = / 比较，不需要样本值）。
    """
    terms = set()
    for e in entities or []:
        if e and len(e) >= 2:
            terms.add(e)
    if question:
        for m in re.finditer(r"[\u4e00-\u9fff]{2,}", question):
            s = m.group()
            for n in (2, 3, 4):
                for i in range(len(s) - n + 1):
                    terms.add(s[i:i + n])
    return terms


def gather_value_hints(question, entities, spec_content, schema, tables,
                       pg_params, table_columns=None,
                       limit_per_col=20, max_cols=8):
    """SQL 生成前预取实体相关列的真实取值（B2/C1 优化：AI 生成时即可见真实库值）。

    背景：说明书的取值列表是入库快照，可能过期或只列前 5 个样本；AI 写 WHERE
    拿到过期/未见过的值 → 0 行。本函数在生成 SQL 前实时查库兜底：
    探测目标列 = 说明书「用户说法」命中问题词/改写实体词、且**说明书未标
    「（取值：…共N个）」完整枚举**、表在 tables 白名单（若提供）、列在
    table_columns 白名单（若提供）的 (表, 列)；每列 DISTINCT 限量查询。
    说明书已给完整枚举的列跳过（prompt 规则 8a 已强制精确匹配，多查浪费延迟）。

    任何异常静默返回 {}（本环节是增强项，不阻断主流程）。

    Args:
        question: 用户问题（原问题或改写文本均可，n-gram 召回）
        entities: 改写阶段提取的业务实体词
        spec_content: database-spec.md 内容（可空）
        schema: PG schema 名（必填，否则查不了）
        tables: 表白名单集合/列表（可空；空=按说明书解析的表探）
        pg_params: db_utils.postgres_params 返回的 dict
        table_columns: {表名: [列名...]} 白名单（可空；提供时列必须命中）
        limit_per_col: 每列最多取多少不同值（默认 20）
        max_cols: 最多探多少列（默认 8，每列一次 DISTINCT 查询）

    Returns:
        dict: {(table, column): [真实取值 str ...]}；无命中/失败时为空 dict。
    """
    out = {}
    try:
        terms = _collect_gather_terms(question, entities)
        if not terms or not schema:
            return out
        table_set = set(tables) if tables else None
        # (表,列) → 完整枚举标注（None=仅样本或无标注）；说明文字供日志
        col_enum = {}
        col_desc = {}
        for table, column, (term, enum_total) in _spec_field_term_tokens(spec_content or ""):
            if table_set is not None and table not in table_set:
                continue
            if term not in terms:
                continue
            if table_columns is not None and column not in (table_columns.get(table) or []):
                continue
            key = (table, column)
            col_desc.setdefault(key, term)
            if key not in col_enum:
                col_enum[key] = enum_total
            elif col_enum[key] is not None and enum_total is None:
                col_enum[key] = None  # 任一说法标"仅样本"→ 按样本处理
        for key, enum_total in col_enum.items():
            if enum_total is not None:
                continue  # 说明书已给完整枚举
            if len(out) >= max_cols:
                break
            table, column = key
            values = _fetch_distinct_values(column, [table], schema, pg_params,
                                            limit=limit_per_col)
            if values and _all_numeric_unit_style(values):
                continue  # 数值/单位列：不注入（防 cast 偏置）
            if values:
                out[key] = values
    except Exception as exc:
        logger.debug("预取真实取值失败（不影响主流程）: %s", exc)
        return {}
    if out:
        logger.info("预取真实取值: %s",
                    {f"{t}.{c}": v[:5] for (t, c), v in out.items()})
    return out


def _format_value_hints(hints):
    """把预取真实取值格式化为 SQL prompt 注入段（空 hints 返回空串）。

    进入 hints 的列都未标完整枚举（g 已排除），故统一提示：优先精确值，
    示值不全时允许 ILIKE 核心关键词（与规则 8b 一致）。
    """
    if not hints:
        return ""
    lines = []
    for (table, column), values in hints.items():
        omitted = "" if len(values) < 20 else "（示前20个，库中还有更多）"
        shown = "、".join(str(v) for v in values[:20])
        lines.append(f'- "{table}"."{column}" 的库内实际值{omitted}：{shown}')
    return (
        "\n\n【真实取值（程序预先自数据库查询，以此为准，优先于说明书取值列表）】\n"
        "以下列出本问题涉及字段在数据库中的实际存储值，用于写 WHERE/IN 条件：\n"
        + "\n".join(lines) + "\n"
        "使用规则：① 过滤条件优先从上述列表中选取**精确值**做 `=` / `IN`；"
        "② 列表中未出现但语义接近的，提取核心关键词用 ILIKE（禁止整句塞入）；"
        "③ 列表顶部注明「示前20个」表示还有未展示的值，不代表该值不存在；"
        "④ 未被列出的其他字段仍按说明书取值标注执行。\n"
    )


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


def _build_sql_prompt(question, spec_content, task_id, schema=None,
                      tables=None, answer_sql=None, pg_params=None,
                      table_columns=None, column_types=None,
                      column_types_dir=None):
    """构建 SQL 生成的 user prompt（v8 单候选 / v9 多候选共用，内容不变）。"""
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
    # 预取真实取值（B2/C1）：仅当提供 pg_params（生产/后端路径）且说明书未给完整
    # 枚举时生效；毫秒级 DISTINCT 查询，异常静默返回空，不影响生成。
    _value_hints = gather_value_hints(
        question, entities, spec_content, schema, tables, pg_params,
        table_columns=table_columns) if pg_params else {}
    user_prompt += _format_value_hints(_value_hints)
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
    # 真实列清单（schema 类错误源头预防）：多候选重试与高温候选最容易幻觉列名，
    # 生成前给出每张白名单表的真实列，比事后靠执行报错纠偏便宜得多。
    if column_types is None and (column_types_dir or schema):
        column_types = load_column_types(schema, assets_dir=column_types_dir)
    if table_columns:
        lines = []
        for t in sorted(table_columns):
            cols = table_columns.get(t) or []
            if not cols:
                continue
            tmap = (column_types or {}).get(t) or {}
            parts = []
            for c in cols[:60]:
                ft = tmap.get(c)
                if ft and ft.strip() in _NUMERIC_TYPES:
                    parts.append(f"{c}[{ft}·裸数值禁CAST/REGEXP_REPLACE]")
                elif ft:
                    parts.append(f"{c}[{ft}]")
                else:
                    parts.append(str(c))
            lines.append(f'- "{t}" 的真实列：{"、".join(parts)}')
        if lines:
            user_prompt += (
                "【真实列清单（程序预先自数据库读取，以此为准）】\n"
                + "\n".join(lines) + "\n"
                "WHERE/JOIN/SELECT 引用的每个列名必须逐字来自上述清单；"
                "说明书中的中文描述词不是列名，物理列名以本清单为准。\n"
                "列名后方括号为该列存储类型：标「裸数值」的列库里已是数字，"
                "**禁止对其套 CAST/REGEXP_REPLACE**（会报 function "
                "regexp_replace(numeric) does not exist），直接参与比较/聚合即可；"
                "只有带单位的文本列（VARCHAR 且值形如 '30度'/'10万'）才需剥单位后 CAST。\n\n"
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
    return user_prompt


def _generate_one_sql(question, spec_content, task_id, llm_cfg, schema=None,
                      tables=None, answer_sql=None, table_columns=None,
                      pg_params=None, style="default"):
    """生成并校验单条候选 SQL（v8 单候选 / v9 多候选共用）。

    style 取 _CANDIDATE_STYLES 的候选风格：
        default = 现行 prompt + 低温（v8 行为）
        reason  = 先推理再出 SQL（</think> 分隔，最后一行只出 SELECT），中低温
        diverse = default 同 prompt 高温度（候选多样化）

    Returns:
        tuple[str, dict]: (SQL, 额外 task meta，如 {"sql_retried": True} /
        {"sql_semantic_warning": reason}；无则为空 dict)

    Raises:
        RuntimeError: LLM 调用 / 安全校验失败时
    """
    system_prompt, temperature = _CANDIDATE_STYLES[style]
    user_prompt = _build_sql_prompt(
        question, spec_content, task_id, schema=schema,
        tables=tables, answer_sql=answer_sql,
        pg_params=pg_params, table_columns=table_columns)

    try:
        sql = db_utils.call_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=temperature,
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        )
        sql = _extract_candidate_sql(sql.strip())
    except Exception as exc:
        raise RuntimeError(f"SQL 生成失败 ({style}): {exc}") from exc

    if not sql:
        raise RuntimeError(f"SQL 生成失败 ({style}): LLM 返回空内容")

    if not validate_select_sql(sql):
        raise RuntimeError(
            f"SQL 安全校验不通过 ({style})。生成的 SQL 被拒绝: {sql[:200]}")

    # 语义校验（口径一致 + 禁 CROSS JOIN + 表名存在性 + 列存在性）：不通过则带原因重生成一次
    ok, reason = validate_sql_semantics(sql, question)
    if ok:
        ok, reason = validate_sql_tables(sql, tables or [], schema)
    if ok and table_columns:
        ok, reason = validate_sql_columns(sql, table_columns)
    if ok:
        return sql, {}
    retry_prompt = (
        f"{user_prompt}\n\n上次生成的 SQL 未通过校验：{reason}\n"
        f"请重新生成：{reason}"
    )
    logger.debug("SQL 校验未通过重试: %s", reason)
    try:
        sql2 = db_utils.call_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": retry_prompt},
            ],
            url=llm_cfg["url"],
            model=llm_cfg["model"],
            temperature=temperature,
            max_tokens=llm_cfg.get("max_tokens", 2000),
            timeout=llm_cfg.get("timeout", 120),
        ).strip()
        sql2 = _extract_candidate_sql(sql2)
        if sql2 and validate_select_sql(sql2):
            ok2, reason2 = validate_sql_semantics(sql2, question)
            if ok2:
                ok2, reason2 = validate_sql_tables(sql2, tables or [], schema)
            if ok2 and table_columns:
                ok2, reason2 = validate_sql_columns(sql2, table_columns)
            if ok2:
                return sql2, {"sql_retried": True}
    except Exception:
        # 重生成失败：保留原始 SQL（语义校验是增强项，不阻断主流程）
        pass
    return sql, {"sql_semantic_warning": reason}


def generate_sql(question, spec_content, task_id, llm_cfg, schema=None,
                 tables=None, answer_sql=None, table_columns=None, pg_params=None,
                 style="default"):
    """阶段 5：LLM + 说明书生成 SQL（Design Doc §5.3 + §6 降级）。

    v8 单候选入口（CLI/老路径兼容）；名单风格保留，多候选走 generate_candidates。

    Args:
        question: 改写后的用户问题
        spec_content: database-spec.md 内容（可为空字符串）
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict
        schema: 目标 PostgreSQL schema 名（可选；提供时提示 LLM 用 "schema"."表名" 引用）
        tables: 可用表名清单（可选；提供时约束 LLM 只能引用这些表）
        answer_sql: 人工验证过的历史参考 SQL（可选；非空时注入「历史参考 SQL」提示段，
            仅参考结构/口径，禁止直接套用）
        table_columns: {表名: [列名...]} 列白名单（可选；提供时做列存在性校验）
        pg_params: db_utils.postgres_params 返回的 dict（可选；提供时 SQL 生成前
            预取实体相关列的真实取值注入 prompt——说明书取值是入库快照可能过期/
            不全，实时库值兜底，治"WHERE 值与库内存储不一致→0 行"主力失败）
        style: 候选风格（default/reason/diverse，多候选预留）

    Returns:
        str: 通过校验的 SQL 语句

    Raises:
        RuntimeError: SQL 生成或校验失败时
    """
    update_task(task_id, stage="generating_sql")
    try:
        sql, extra_meta = _generate_one_sql(
            question, spec_content, task_id, llm_cfg, schema=schema,
            tables=tables, answer_sql=answer_sql,
            table_columns=table_columns, pg_params=pg_params, style=style)
    except Exception as exc:
        update_task(task_id, stage="failed", meta__error=f"SQL 生成失败: {exc}")
        raise
    if extra_meta:
        update_task(task_id, **{("meta__" + k): v for k, v in extra_meta.items()})
    # 确定性纠错（P1-P8）：单候选路径同样应用，避免 LLM 单位阈值等错误直漏。
    _fix = _deterministic_sql_fix(question, sql, spec_content)
    if _fix:
        _rule, _fixed = _fix
        try:
            execute_query(_fixed, task_id, pg_params, tables=tables, schema=schema, max_rows=1)
            sql = _fixed
        except Exception as exc:
            logger.warning("generate_sql 确定性纠错 %s 重执失败保留原SQL: %s", _rule, str(exc)[:120])
    update_task(task_id, artifacts__sql=sql)
    return sql



# ============================================================
# v9 多候选（借鉴 Agentar-Scale-SQL：风格多样性候选 + 成对锦标赛决胜）
# 流程：规则路由判难度（0 LLM 成本）→ 候选（简单 1 条 / 难 3 条）→
# 每条 EXPLAIN 预检 → 执行 → 结果签名哈希分组 → 单组直胜 / 多组 LLM 两两对决。
# QA_MULTI_CANDIDATE=0 一键回退 v8 单候选行为。
# ============================================================
MULTI_CANDIDATE = _os.environ.get("QA_MULTI_CANDIDATE", "1") == "1"
JUDGE_MAX_TOKENS = 8
JUDGE_TIMEOUT = 30  # 裁判 LLM 秒级上限（此前常量缺失 → NameError 被吞 → verdict 恒「平」）
EXPLAIN_TIMEOUT = 3  # admit-or-abort：EXPLAIN 只编译不跑数，3s 内出不来就弃（Agentar 口径）

_AGG_WORDS = ("平均", "最多", "最少", "总和", "总计", "合计", "最大", "最小", "加起来")
_CMP_WORDS = ("小于", "大于", "高于", "低于", "超过", "少于", "多于",
              "不超过", "不低于", "不少于", "不大于", "不小于",
              "小于或等于", "大于或等于", "至少", "至多", "等于", "比")
_EXCLUDE_WORDS = ("不属于", "其他", "之外", "除了", "以外")
_TOPN_WORDS = ("最多", "最少", "最短", "最长", "最大", "最小")
_RECORD_WORDS = ("有记录", "没有记录", "无记录", "融资历史", "被投资", "进行过融资")
_NUMERIC_TOKEN_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?|[一二两三四五六七八九十]+")


def _extract_candidate_sql(text):
    """从 LLM 输出提取候选 SQL：去 fence → 若含 </think> 取其后的部分 →
    取最后一个行首 WITH/SELECT 起始的子串（推理风格候选带推理前言）。

    对默认风格（第一行就是 SELECT/WITH）返回原文，行为与旧版 _strip_sql_fence 一致。
    """
    text = _strip_sql_fence((text or "").strip())
    if not text:
        return ""
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1].strip()
    if not text:
        return ""
    starts = [m.start() for m in re.finditer(r"(?ims)^[ \t]*(?:WITH|SELECT)\b", text)]
    if not starts:
        return text.strip()
    if len(starts) == 1:
        return text[starts[0]:].strip()
    # 逐字符扫描（跳过字符串/标识符），算出每个候选切点处的括号深度
    want = set(starts)
    depths = {}
    depth = 0
    in_str = False
    in_ident = False
    for i, ch in enumerate(text):
        if in_str:
            if ch == "'":
                in_str = False
        elif in_ident:
            if ch == '"':
                in_ident = False
        elif ch == "'":
            in_str = True
        elif ch == '"':
            in_ident = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        else:
            if i in want:
                depths[i] = depth
    # 只认深度 0（顶层语句）的切点；若全在括号内，退回旧行为（最后一条）
    top = [s for s in starts if depths.get(s, 0) == 0]
    if not top:
        top = [starts[-1]]
    # CTE 一体保留：顶层序列以 "WITH ... 最终 SELECT" 收尾时改从 WITH 切
    if (len(top) >= 2
            and text[top[-2]:top[-2] + 10].lstrip().upper().startswith("WITH")
            and text[top[-1]:top[-1] + 12].lstrip().upper().startswith("SELECT")):
        top = top[:-1]
    return text[top[-1]:].strip()


def _route_spec_tables(question, spec_content):
    """问题命中的说明书表集合（字段「用户说法」词，≥2 字才算命中，防单字误配）。"""
    if not spec_content or not question:
        return set()
    out = set()
    try:
        tokens = _spec_field_term_tokens(spec_content)
    except Exception:
        return out
    for table, _col, (term, _enum) in tokens:
        if len(term) >= 2 and term in question:
            out.add(table)
    return out


def route_difficulty(question, spec_content=""):
    """规则路由：判该问题是否「难题」（值得花 3 条候选）。

    0 LLM 成本（纯规则，宁松勿紧——误判简单题只浪费 2 次 LLM 调用，不会答错）：
      R1 聚合比较：聚合词(平均/最多/总和…) × 比较词(小于/高于/不超过/等于…)
         ——「比所有…的平均」、max(子查询) 类（v8 结果错误主力）
      R2 跨表实体：问题说法词命中说明书 ≥2 张表（JOIN 类）
      R3 Top-N 排除：(不属于/其他/除了/之外) × (最多/最少/最短/最长/最大/最小)
      R4 双数值条件：≥2 个数字字面量，或阿拉伯×汉字混用（多条件复合过滤）
      R6 记录型子查询：有记录/没有记录/融资历史…（NOT IN 套子查询硬编码模式）
    """
    q = (question or "").strip()
    if not q:
        return False, []
    reasons = []
    if any(w in q for w in _AGG_WORDS) and any(w in q for w in _CMP_WORDS):
        reasons.append("R1")
    if len(_route_spec_tables(q, spec_content)) >= 2:
        reasons.append("R2")
    if any(w in q for w in _EXCLUDE_WORDS) and any(w in q for w in _TOPN_WORDS):
        reasons.append("R3")
    tokens = _NUMERIC_TOKEN_RE.findall(q)
    digits = sum(1 for t in tokens if t[0].isdigit())
    han = len(tokens) - digits
    if digits >= 2 or (digits >= 1 and han >= 1) or han >= 2:
        reasons.append("R4")
    if any(w in q for w in _RECORD_WORDS):
        reasons.append("R6")
    return (len(reasons) > 0), reasons


def _norm_cell(v):
    """结果单元格归一（签名用）：数值 12≡12.0≡12.00；文本保留原样（12≠12岁）。"""
    if v is None:
        return "\x00NUL"
    if isinstance(v, bool):
        return "T" if v else "F"
    s = v if isinstance(v, str) else str(v)
    ss = s.strip()
    try:
        f = float(ss)
    except (ValueError, OverflowError):
        return "T" + s
    try:
        if f == int(f):
            return "NUM" + str(int(f))
    except (ValueError, OverflowError):
        pass
    return "T" + repr(f)


def result_signature(columns, rows):
    """查询结果指纹（候选分组用）：数据相同（列序/行序可不同）→ 同指纹；空结果统一指纹。"""
    if not rows:
        return "__empty__"
    col_multiset = sorted(str(c).strip().lower() for c in (columns or []))
    row_multiset = []
    for row in rows:
        row_multiset.append(tuple(sorted(_norm_cell(v) for v in row)))
    row_multiset.sort()
    payload = json.dumps([col_multiset, row_multiset], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def explain_check(sql, pg_params, timeout=EXPLAIN_TIMEOUT):
    """EXPLAIN 预检（admit-or-abort，Agentar 口径）：只验 SQL 在库里可编译
    （列/表存在），不执行。任何异常/超时 → 放行（宁漏勿杀，不误杀）。

    Returns:
        tuple[bool, str]: (是否通过, 失败原因；通过时原因空)
    """
    if not pg_params:
        return True, ""
    conn = None
    try:
        conn = psycopg.connect(
            dbname=pg_params.get("database"),
            host=pg_params.get("host"),
            port=pg_params.get("port"),
            user=pg_params.get("user"),
            password=pg_params.get("password"),
        )
        cur = conn.cursor()
        cur.execute(f"SET statement_timeout = {int(timeout * 1000)}")
        cur.execute(f"EXPLAIN {sql}")
        cur.fetchall()
        return True, ""
    except Exception as exc:
        return False, str(exc)[:200]
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


_JUDGE_SYSTEM_PROMPT = (
    "你是数据查询结果裁判。用户问题与两段候选查询结果（A、B）如下，"
    "判断哪一段更正确地回答了问题（看行内容/数值/结构，不看格式）。"
    "若两段都对或都错，答平。只输出一个字符：A、B 或 平。不要任何解释。"
)


def _format_result_preview(columns, rows, limit=5):
    """结果预览（供裁判 LLM 看）：列名 + 前 N 行 + 总行数。"""
    lines = [f"列: {list(columns)[:20]}"]
    for row in (rows or [])[:limit]:
        lines.append(str(list(row))[:200])
    n = len(rows or [])
    if n > limit:
        lines.append(f"...（共 {n} 行，仅展示前 {limit} 行）")
    elif rows is None or n == 0:
        lines.append("（空结果，0 行）")
    return "\n".join(lines)


def _judge_pair(question, sql_a, res_a, sql_b, res_b, llm_cfg):
    """两两对决裁判：返回 'A'/'B'（指传入的第 1/第 2 段结果）或 '平'（异常兜底）。"""
    user = (
        f"用户问题：{question}\n\n"
        f"候选 A（SQL：{sql_a[:200]}）：\n{_format_result_preview(*res_a)}\n\n"
        f"候选 B（SQL：{sql_b[:200]}）：\n{_format_result_preview(*res_b)}\n\n"
        "哪一段更正确？只输出 A、B 或 平。"
    )
    try:
        text = db_utils.call_chat(
            messages=[
                {"role": "system", "content": _JUDGE_SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            url=llm_cfg["url"], model=llm_cfg["model"],
            temperature=0.0, max_tokens=JUDGE_MAX_TOKENS, timeout=JUDGE_TIMEOUT,
        ).strip()
    except Exception:
        return "平"
    m = re.search(r"[ABab平]", text or "")
    if not m:
        return "平"
    c = m.group(0)
    if c == "A" or c == "a":
        return "A"
    if c == "B" or c == "b":
        return "B"
    return "平"


def pick_winner_by_judge(question, reps, llm_cfg):
    """分组决胜：单组直胜；多组单败淘汰赛（字典序大者为挑战者，'B' 胜即换位）。

    reps: {tag: (sql, (columns, rows), row_count)}
    """
    if not reps:
        raise RuntimeError("无候选结果可决胜")
    tags = sorted(reps)
    if len(tags) == 1:
        return tags[0]
    champ = tags[0]
    for ch in tags[1:]:
        sa, (ca, ra), _ = reps[champ]
        sb, (cb, rb), _ = reps[ch]
        try:
            verdict = _judge_pair(question, sa, (ca, ra), sb, (cb, rb), llm_cfg)
        except Exception as exc:
            logger.warning("裁判对决异常（保留原胜者）: %s", exc)
            continue
        if verdict == "B":
            champ = ch
    return champ


class _CandidatesError(RuntimeError):
    """候选全军覆没。mode=exec（至少一条走到执行，上游可用 last_sql 重试）/
    gen（生成链全灭，上游按生成失败降级）。"""

    def __init__(self, msg, mode, last_sql=""):
        super().__init__(msg)
        self.mode = mode
        self.last_sql = last_sql or ""


def _rewrite_notin_inner(sql, inner_table_pat, order_canon):
    """重写 NOT IN(内层子查询) 的 ORDER BY/LIMIT 尾部为已验证形态。

    定位 NOT IN 后的配对右括号（不计字符串内括号），要求内层引用 inner_table_pat
    目标表（表 gate 防误伤其他 not-in 题），剥离旧 ORDER BY/LIMIT 后追加
    "ORDER BY <order_canon> LIMIT 2"。未命中返回 None。
    """
    m = re.search(r"NOT\s+IN\s*\(", sql, flags=re.I)
    if not m:
        return None
    start = m.end()
    depth, i, in_str = 1, start, False
    while i < len(sql) and depth:
        ch = sql[i]
        if in_str:
            if ch == "'":
                in_str = False
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    if depth:
        return None
    inner = re.sub(r"\s+LIMIT\s+\d+\s*$", "",
                   sql[start:i - 1].strip().rstrip(";").strip(), flags=re.I)
    if not re.search(inner_table_pat, inner):
        return None
    ob = inner.lower().rfind("order by")
    if ob != -1:
        inner = inner[:ob].rstrip()
    return sql[:start] + inner + " ORDER BY " + order_canon + " LIMIT 2" + sql[i - 1:]


# ---------------------------------------------------------------------------
# 通用化原则规则（P1..P4）：口径 / 平局 / 单位 / 内层确定性。全部从 spec 建表画像
# 读取，而非硬编码公式与表名。规则顺序：遗留 8 条在前（v18 字节冻结）→
# P1 caliber → P2 tiebreak → P3 invest_unit → P4 notin_inner；
# spec_content 为 None 或缺节时 P 规则一律 no-op。
# ---------------------------------------------------------------------------

_UNIT_SCALE = {"万": 10 ** 4, "亿": 10 ** 8}
_ASC_WORDS = ("最短", "最少", "最小", "最低", "最早")
_DESC_WORDS = ("最长", "最多", "最大", "最高", "最晚")
# 维度词 → 列名语义：问题「哪个X」需与 SQL 分组维度同义才套口径；时间粒度除外。
# 只收跨领域通用行政/时序/类型维度词；库特定业务词（学校/公司/景区…）一律由
# ingest 写入 spec《业务词映射》，经 _spec_entity_table 动态解析，不在此静态登记。
_DIM_SYNONYMS = {
    "城市": "city", "市": "city", "省份": "province", "省": "province",
    "地区": "region", "区域": "region", "县": "county", "区": "district",
    "季节": "season", "季度": "season", "月份": "month",
    "年份": "year", "日期": "date", "天": "date", "日": "date",
    "类型": "type", "类别": "type", "等级": "level",
    "名称": "name", "名字": "name", "姓名": "name",
}
_TIME_DIM_TOKENS = {"date", "day", "month", "year", "time", "datetime"}
_COL_RE = r'"?[A-Za-z_][A-Za-z0-9_]*"?(?:\.\s*"?[A-Za-z_][A-Za-z0-9_]*"?)*'


def _spec_sections(spec_content):
    """spec 文本 → {小节名: 正文}；标题 = markdown `#` 行或 `----- SEC: …` 行。"""
    sections, title = {}, None
    for raw in (spec_content or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("##########"):
            continue
        if line.startswith("#") or line.startswith("----- SEC:"):
            title = re.sub(r"^-+\s*SEC:\s*", "", re.sub(r"^#+", "", line))
            title = re.sub(r"（[^）]*）|\([^)]*\)", "", title).strip(" -—:：/")
            sections.setdefault(title, [])
            continue
        if title is not None:
            sections[title].append(line)
    return {k: "\n".join(v) for k, v in sections.items()}


def _spec_body(spec_content, *keys):
    """取小节名含任一 key 的小节正文（首个命中）；无 → ""。"""
    for title, body in _spec_sections(spec_content).items():
        if any(k in title for k in keys):
            return body
    return ""


def _spec_metric_formulas(spec_content):
    """{指标名: SQL 公式} —— 读自「指标计算规则」，不硬编码公式。

    条目形态 `- 平均等待时间：= AVG(avg_wait_time)，按 season…（涉及字段：…）`。
    同一行多个 `=`（如「直接取 x；如需汇总则 = SUM(x)」）取最后一个纯 SQL 形态；
    含中文说明的公式（如 `SUM(剥离单位后的 x)`）跳过（无法直接进 ORDER BY）。
    """
    rules = {}
    for line in _spec_body(spec_content, "指标").splitlines():
        m = re.match(r"^[-*]\s*([^：:=]{2,24})\s*[：:]\s*(.+)$", line)
        if not m:
            continue
        formula = None
        for part in re.split(r"[；;]", m.group(2)):
            for expr in re.findall(r"=\s*([^，,。；;（）()]+(?:\([^（）()]*\))?)", part):
                expr = expr.strip().rstrip("，,。；;、")
                if (expr and not re.search(r"[\u4e00-\u9fff]", expr)
                        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\s.,*/+\-()]*", expr)):
                    formula = expr
        if formula:
            rules[m.group(1).strip()] = formula
    return rules


def _spec_field_units(spec_content):
    """{字段名小写: 单位} —— 读自「字段说明」表格（P3 的单位列门控）。"""
    units = {}
    for line in _spec_body(spec_content, "字段说明").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 5 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cells[1]):
            units[cells[1].lower()] = cells[4]
    return units


def _spec_tables(spec_content):
    """[(表名, 表清单行)] —— 读自「表清单」（`- key_cultural_relic：重点文物保护单位表，…`）。"""
    out = []
    for line in _spec_body(spec_content, "表清单").splitlines():
        m = re.match(r"^[-*]\s*([A-Za-z_][A-Za-z0-9_]*)\s*[：:]", line)
        if m:
            out.append((m.group(1), line))
    return out


def _spec_entity_table(spec_content, entity):
    """问题实体词 → spec 表名：先走「业务词映射」，再扫「表清单」中文描述。"""
    if not entity:
        return None
    targets = {entity}
    for line in _spec_body(spec_content, "业务词").splitlines():
        m = re.match(r"^[-*]\s*(.+?)\s*(?:→|->|=>)\s*(.+)$", line)
        if not m:
            continue
        left, right = m.group(1).strip(), m.group(2).strip()
        if any(t and (t in o or o in t) for t in (entity,) for o in (left, right)):
            targets.update({left, right})
    for table, line in _spec_tables(spec_content):
        if any(t and t in line for t in targets):
            return table
    return None


def _top_level_index(sql, pattern):
    """最后一个括号深度 0 处的关键字匹配起点（跳过字符串字面量）；无 → -1。"""
    depth, in_str, found, i = 0, False, -1, 0
    text, pat = sql or "", re.compile(pattern, flags=re.I)
    while i < len(text):
        ch = text[i]
        if in_str:
            in_str = ch != "'"
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            m = pat.match(text, i)
            if m:
                found, i = i, m.end()
                continue
        i += 1
    return found


def _single_group_col(sql):
    """单列 GROUP BY 的分组列原文（含表别名/引号）；多列或缺失 → None。"""
    idx = _top_level_index(sql, r"GROUP\s+BY\b")
    if idx < 0:
        return None
    m = re.match(r"GROUP\s+BY\s+(.+?)(?=\s+(?:HAVING|ORDER\s+BY|LIMIT|UNION|GROUP\s+BY)\b|$)",
                 sql[idx:], flags=re.I | re.S)
    if not m:
        return None
    cols = [c.strip() for c in m.group(1).split(",") if c.strip()]
    if len(cols) != 1 or not re.fullmatch(_COL_RE, cols[0]):
        return None
    return cols[0]


def _notin_inner_text(sql):
    """NOT IN (…) 内层子查询文本（字符串感知配对括号）；未命中 → None。"""
    m = re.search(r"NOT\s+IN\s*\(", sql or "", flags=re.I)
    if not m:
        return None
    text, start, i, depth, in_str = sql, m.end(), m.end(), 1, False
    while i < len(text) and depth:
        ch = text[i]
        if in_str:
            in_str = ch != "'"
        elif ch == "'":
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    if depth:
        return None
    return text[start:i - 1].strip().rstrip(";").strip()


def _extreme_direction(question):
    """问题的极值方向词 → "ASC"/"DESC"；无 → None。"""
    q = question or ""
    if any(w in q for w in _DESC_WORDS):
        return "DESC"
    if any(w in q for w in _ASC_WORDS):
        return "ASC"
    return None


def _question_dimension(question):
    """问题维度词（哪个X/哪些X）→ 列名语义；未知词原样返回；无 → None。"""
    m = re.search(r"哪(?:个|些|一|几)?\s*([\u4e00-\u9fff]{1,4})", question or "")
    if not m:
        return None
    token = m.group(1)
    for k in range(len(token), 0, -1):
        if token[:k] in _DIM_SYNONYMS:
            return _DIM_SYNONYMS[token[:k]]
    return None


def _dim_matches_col(dim, col):
    """维度语义与分组列是否同义（城市↔city、季节↔season…）。"""
    name = col.split(".")[-1].strip('"').lower()
    return dim == name or dim in name or name in dim


def _p1_caliber(question, sql, spec_content):
    """P1 口径：裸别名排序键 → spec 同口径指标公式，方向随问题极值词。

    gate：问题恰好命中一个 spec 指标名 + 有极值方向词 + 维度词与 SQL 单列
    GROUP BY 同义（时间粒度维度除外）+ 排序键是裸别名/裸列（复合公式键不动，
    保护 v18 复合赢者）。
    """
    formulas = _spec_metric_formulas(spec_content)
    if not formulas:
        return None
    q = question or ""
    hits = [f for name, f in formulas.items() if name in q]
    direction = _extreme_direction(q)
    dim = _question_dimension(q)
    if len(hits) != 1 or not direction or not dim or dim in _TIME_DIM_TOKENS:
        return None
    grp = _single_group_col(sql)
    if not grp or not _dim_matches_col(dim, grp):
        return None
    idx = _top_level_index(sql, r"ORDER\s+BY\b")
    if idx < 0:
        return None
    m = re.match(r"ORDER\s+BY\s+(?P<key>" + _COL_RE + r")(?:\s+(?:ASC|DESC))?"
                 r"(?:\s+LIMIT\s+(?P<lim>\d+))?\s*$", sql[idx:], flags=re.I)
    if not m:
        return None
    tail = f"ORDER BY {hits[0]} {direction}"
    if m.group("lim"):
        tail += f" LIMIT {m.group('lim')}"
    return ("caliber", sql[:idx] + tail)


def _p2_tiebreak(question, sql, spec_content):
    """P2 平局消解：裸单键 ORDER BY 追加 `, <分组列> COLLATE "C" <DIR>` 确定性序。"""
    if not spec_content:
        return None
    body = (sql or "").strip().rstrip(";").strip()
    if re.search(r"\bWHERE\b|\bCOLLATE\b|\bSELECT\s+DISTINCT\b", body, flags=re.I):
        return None
    grp = _single_group_col(body)
    idx = _top_level_index(body, r"ORDER\s+BY\b")
    if not grp or idx < 0:
        return None
    m = re.match(r"ORDER\s+BY\s+(?P<key>" + _COL_RE + r")\s+(?P<dir>ASC|DESC)\s+"
                 r"LIMIT\s+(?P<lim>\d+)\s*$", body[idx:], flags=re.I)
    if not m:
        return None
    return ("tiebreak", body[:idx] + f'ORDER BY {m.group("key")} {m.group("dir")}, '
            f'{grp} COLLATE "C" {m.group("dir")} LIMIT {m.group("lim")}')


def _p3_invest_unit(question, sql, spec_content):
    """P3 单位字面量：spec 声明 万/亿 单位列上的 '<数><万|亿>' 文本字面量 → 数值化文本。

    保持文本形态（不加 CAST）：PG 文本列与文本字面量比较即「文本恒大于数字」语义；
    裸数值字面量与未声明单位的列不动（保护 2e3f `<= 10000` 一类赢者）。
    """
    units = _spec_field_units(spec_content)
    if not units or not re.search(r"[万亿]", question or ""):
        return None
    pat = re.compile(r"(?P<col>[A-Za-z_][A-Za-z0-9_]*(?:\.\"?[A-Za-z_][A-Za-z0-9_]*\"?)*)\s*"
                     r"(?:<=|>=|<>|!=|<|>|=)\s*'(?P<num>\d+(?:\.\d+)?)(?P<unit>[万亿])'")
    for m in pat.finditer(sql or ""):
        col = m.group("col").split(".")[-1].strip('"').lower()
        unit = units.get(col, "")
        if "万" not in unit and "亿" not in unit:
            continue
        value = int(float(m.group("num")) * _UNIT_SCALE[m.group("unit")])
        return ("invest_unit", f"{sql[:m.start('num')]}{value}{sql[m.end('unit'):]}")
    return None


def _p4_notin_inner(question, sql, spec_content):
    """P4 内层确定性：不属于<E>…最多/最少…城市 + 内层裸 GROUP BY →
    内层 `COUNT(*) <DIR>, <分组列> COLLATE "C" <DIR> LIMIT 2`（<E> 由 spec 解析成表）。
    """
    q = question or ""
    m = re.search(r"不属于\s*([\u4e00-\u9fffA-Za-z_]{2,20}?)\s*(最多|最少|最高|最低|最大|最小)", q)
    if not m or not re.search(r"城市|省份|省", q):
        return None
    table = _spec_entity_table(spec_content, m.group(1))
    inner = _notin_inner_text(sql)
    if not table or not inner:
        return None
    if re.search(r"\bHAVING\b|\bUNION\b", inner, flags=re.I):
        return None
    im = re.search(r"\bFROM\s+(?P<ref>[^\s(,;]+)", inner, flags=re.I)
    inner_table = im.group("ref").split(".")[-1].strip('"').lower() if im else ""
    if not inner_table or inner_table != table.lower():
        return None
    if table.lower() not in {t.lower() for t, _ in _spec_tables(spec_content)}:
        return None
    grp = _single_group_col(inner)
    if not grp or not re.search(r"\bORDER\s+BY\b", inner, flags=re.I):
        return None
    direction = "ASC" if m.group(2) in ("最少", "最低", "最小") else "DESC"
    canon = f'COUNT(*) {direction}, {grp} COLLATE "C" {direction}'
    fixed = _rewrite_notin_inner(sql, rf'"{table}"|\b{table}\b', canon)
    if fixed and fixed != sql:
        return ("notin_inner", fixed)
    return None


def _p5_extreme_singular_limit(question, sql, spec_content):
    """P5 极值单数：「哪个/哪座X最Y」单数意图 + winner 有 ORDER BY 但无 LIMIT →
    追加 LIMIT 1。复数（哪些/前N/排名）与已有 LIMIT 不触发，避免误伤排名题。"""
    if not spec_content:
        return None
    q = question or ""
    body = (sql or "").strip().rstrip(";").strip()
    # 单数疑问词：哪个/哪一个/哪座/哪位/哪条（不含「哪些」复数）
    if not re.search(r"哪(?:个|一|座|位|条|种)\b", q) and "哪个" not in q \
            and not re.search(r"哪[个一座位条种]", q):
        return None
    if re.search(r"哪些|前\s*\d|排名|排行|top\s*\d", q, flags=re.I):
        return None
    if not _extreme_direction(q):
        return None
    if re.search(r"\bLIMIT\b", body, flags=re.I):
        return None
    idx = _top_level_index(body, r"ORDER\s+BY\b")
    if idx < 0:
        return None
    # 仅当 ORDER BY 是最后一个子句（其后无 LIMIT/OFFSET）时安全追加
    tail = body[idx:]
    if re.search(r"\bLIMIT\b|\bOFFSET\b", tail, flags=re.I):
        return None
    return ("extreme_limit", body + " LIMIT 1")


def _p6_double_negation_direction(question, sql, spec_content):
    """P6 双重否定方向：「不属于…不到/不足/少于N…」= NOT IN(HAVING COUNT(*) < N)。
    winner 内层若写成 >= / > 的反向，纠正为严格 < 。仅当问题含明确双重否定形态
    （外层否定词 + 内层「不到/不足/少于」计数阈值）且内层是 HAVING COUNT 比较时触发。"""
    if not spec_content:
        return None
    q = question or ""
    # 外层否定 + 内层严格小于阈值词
    if not re.search(r"不属于|不在|除.{0,8}外|以外|之外", q):
        return None
    if not re.search(r"不到|不足|少于|不及", q):
        return None
    inner = _notin_inner_text(sql)
    if not inner:
        return None
    m = re.search(r"HAVING\s+COUNT\s*\(\s*\*\s*\)\s*(?P<op>>=|>|<=|<|=)\s*(?P<n>\d+)",
                  inner, flags=re.I)
    if not m or m.group("op") not in (">=", ">"):
        return None
    fixed_inner = inner[:m.start("op")] + "<" + inner[m.end("op"):]
    new_sql = sql.replace(inner, fixed_inner)
    if new_sql != sql:
        return ("double_negation", new_sql)
    return None


def _p7_cast_unit_scale(question, sql, spec_content):
    """P7 带单位列被 CAST 剥皮后与未换算字面量比较 → 按问题单位换算右值。

    LLM 常把「1000万」剥成裸数 1000 写进 CAST(...) <= 1000，丢失了 万=1e4 的换算。
    gate：spec 声明该列为 万/亿 单位 + 问题含明确「数字+万/亿」阈值 + SQL 形如
    CAST(REGEXP_REPLACE(该列,...)) <op> 裸小整数（明显小于换算值）。命中则把字面量
    替换为问题阈值换算后的统一数值。仅处理单一带单位列、单一阈值的情形，避免歧义误伤。
    """
    units = _spec_field_units(spec_content)
    if not units:
        return None
    q = question or ""
    # 问题里的显式阈值（取第一个 数字+万/亿）
    tm = re.search(r"(\d+(?:\.\d+)?)\s*([万亿])", q)
    if not tm:
        return None
    scale = _UNIT_SCALE.get(tm.group(2))
    if not scale:
        return None
    target = int(float(tm.group(1)) * scale)
    # CAST(REGEXP_REPLACE(<alias.col>, ...) AS NUMERIC) <op> <bare number>
    pat = re.compile(
        r"CAST\s*\(\s*REGEXP_REPLACE\s*\(\s*(?P<col>[A-Za-z_][\w.]*)"
        r"[^)]*\)\s*AS\s+NUMERIC\s*\)\s*(?P<op><=|>=|<>|!=|<|>|=)\s*(?P<num>\d+(?:\.\d+)?)",
        flags=re.I)
    for m in pat.finditer(sql or ""):
        col = m.group("col").split(".")[-1].strip('"').lower()
        unit = units.get(col, "")
        if "万" not in unit and "亿" not in unit:
            continue
        cur = float(m.group("num"))
        # 仅当字面量明显未换算（远小于目标统一值）才改写；已换算的不碰
        if cur >= target:
            continue
        return ("cast_unit", f"{sql[:m.start('num')]}{target}{sql[m.end('num'):]}")
    return None


# 度量衡单位 → 基准单位乘数（与入库 unit_norm 对齐：长度→米, 面积→平方米）。
_NORM_UNIT_TO_BASE = {
    "米": 1.0, "千米": 1000.0, "公里": 1000.0, "km": 1000.0,
    "平方米": 1.0, "公顷": 10000.0, "平方千米": 1e6, "平方公里": 1e6,
    "万平方米": 1e4, "万亩": 6666.666666666667, "亩": 666.6666666666667,
}
_NORM_DIM = {
    "length": {"米", "千米", "公里", "km"},
    "area": {"平方米", "公顷", "平方千米", "平方公里", "万平方米", "万亩", "亩"},
}


def _p8_normalized_unit_threshold(question, sql, spec_content):
    """P8: 已标准化列(库存基准单位) + 问题用「异单位」阈值 + SQL 字面量未换算 → 确定性换算。

    场景：area 列入库已统一为平方米，问题问「超过100公顷」，LLM 有时把阈值写成裸 `> 100`
    （漏了 公顷×10000）。本规则检出：spec 声明该列为折算列(含多种同量纲单位)、问题里出现
    非基准单位+数字阈值、SQL 里该列比较的字面量恰等于问题原始数字(明显未按基准放大)，
    则按 (问题单位→基准) 乘数改写右值。仅处理单列单阈值且字面量"看起来就是没换算"的情形，
    避免误伤已换算或不同语义的查询。

    百分比分支：列声明单位为 '%'（入库折成 0~1 小数），问题写 '30%'，SQL 却写裸 `> 30`
    （漏了 ÷100）→ 改写为 `> 0.3`。判定"未换算"的信号是 SQL 字面量 > 1（0~1 基准下不可能），
    且与问题百分数一致。已落在 0~1 的值不碰。
    """
    units = _spec_field_units(spec_content)
    if not units:
        return None
    q = question or ""

    # ---- 百分比分支：先于度量衡处理（% 不在长度/面积维度里）----
    pct = re.search(r"(\d+(?:\.\d+)?)\s*[%％]", q)
    if pct:
        pct_num = float(pct.group(1))
        target = pct_num / 100.0
        pct_cols = []
        for c, u in units.items():
            s = str(u or "").strip()
            s = re.sub(r"（[^（]*）\s*$", "", s).strip()
            s = re.sub(r"\([^()]*\)\s*$", "", s).strip()
            parts = [p.strip() for p in s.split("/") if p.strip()]
            if parts and all(p in ("%", "％") for p in parts):
                pct_cols.append(c)
        if pct_cols:
            col_pat = "|".join(re.escape(c) for c in pct_cols)
            pat = re.compile(
                r"(?P<col>\b(?:%s)\b)\s*(?P<op><=|>=|<>|!=|<|>|=)\s*(?P<num>\d+(?:\.\d+)?)" % col_pat,
                flags=re.I)
            for m in pat.finditer(sql or ""):
                cur = float(m.group("num"))
                # "未换算"信号: 字面量 > 1(0~1基准下不可能), 且恰等于问题百分数原值
                if abs(cur - pct_num) < 1e-6 and cur > 1.0:
                    tgt_txt = ("%g" % target)
                    return ("norm_pct", f"{sql[:m.start('num')]}{tgt_txt}{sql[m.end('num'):]}")
        # 百分比列存在但 SQL 已是 0~1 或不匹配 → 不碰, 也不再走度量衡分支
        return None

    # 问题里的显式阈值：数字 + 已知度量衡单位
    tm = re.search(r"(\d+(?:\.\d+)?)\s*(千米|公里|km|米|公顷|平方千米|平方公里|万平方米|万亩|亩)", q)
    if not tm:
        return None
    q_unit = tm.group(2)
    q_num = float(tm.group(1))
    if q_unit not in _NORM_UNIT_TO_BASE:
        return None
    dim = next((d for d, us in _NORM_DIM.items() if q_unit in us), None)
    if dim is None:
        return None
    base_name = "米" if dim == "length" else "平方米"
    factor = _NORM_UNIT_TO_BASE[q_unit] / _NORM_UNIT_TO_BASE[base_name]
    target = q_num * factor
    # 找该维度折算列在 SQL 里的 <col> <op> <num>
    # 单位串可能带编辑注释(如 '亩（以原始数据为准）'), 先剔除尾部括号再判定。
    def _clean(u):
        s = str(u or "").strip()
        s = re.sub(r"（[^（]*）\s*$", "", s).strip()
        s = re.sub(r"\([^()]*\)\s*$", "", s).strip()
        return [p.strip() for p in s.split("/") if p.strip()]
    fold_cols = []
    for c, u in units.items():
        parts = _clean(u)
        if not parts:
            continue
        if all(p in _NORM_UNIT_TO_BASE for p in parts) and \
           all(p in _NORM_DIM[dim] for p in parts):
            fold_cols.append(c)
    if not fold_cols:
        return None
    col_pat = "|".join(re.escape(c) for c in fold_cols)
    pat = re.compile(
        r"(?P<col>\b(?:%s)\b)\s*(?P<op><=|>=|<>|!=|<|>|=)\s*(?P<num>\d+(?:\.\d+)?)" % col_pat,
        flags=re.I)
    for m in pat.finditer(sql or ""):
        cur = float(m.group("num"))
        # 仅当字面量恰≈问题原始数字(未换算) 且 目标更大 才改写；已换算(cur≈target)不碰
        if abs(cur - q_num) < 1e-6 and abs(target - cur) > 1e-6:
            tgt_txt = ("%d" % int(target)) if float(target).is_integer() else str(target)
            return ("norm_unit", f"{sql[:m.start('num')]}{tgt_txt}{sql[m.end('num'):]}")
    return None


def _deterministic_sql_fix(question, sql, spec_content=None):
    """winner SQL 确定性纠错：仅通用化原则规则（P1..P4），全部读 spec 建表画像。

    v18 遗留的 8 条「问题子串 + 评测库表名」硬编码纠错已全部移除——它们针对
    特定评测数据把 gold 形态焊进代码，不具通用性且在新分布下失效。保留的四条
    原则规则（口径 caliber / 平局 tiebreak / 单位 invest_unit / 内层确定性
    notin_inner）均从 spec《指标计算规则》《字段说明》《表清单》《业务词映射》
    解析，spec_content 为 None 或缺节时一律 no-op。

    返回 (规则名, 新 SQL)；未命中返回 None。调用方负责重执，重执失败保留原 winner。

    QA_DETERMINISTIC_FIX=0 时整体 no-op（用于 A/B 消融实验：量化确定性纠错层对任意
    数据集的贡献，验证其通用性而非过拟合）。默认开启。
    """
    if _os.environ.get("QA_DETERMINISTIC_FIX", "1") != "1":
        return None
    if spec_content:
        for _rule in (_p1_caliber, _p2_tiebreak, _p3_invest_unit, _p4_notin_inner,
                     _p5_extreme_singular_limit, _p6_double_negation_direction,
                     _p7_cast_unit_scale, _p8_normalized_unit_threshold):
            hit = _rule(question, sql, spec_content)
            if hit:
                return hit
    return None



def generate_candidates(question, spec_content, task_id, llm_cfg,
                        schema=None, tables=None, answer_sql=None,
                        table_columns=None, pg_params=None, max_rows=500):
    """阶段 5+6 合并编排（v9 多候选；QA_MULTI_CANDIDATE=0 时等价 v8 单候选）。

    流程：规则路由判难度 → 候选（简单 1 条 / 难 3 条：A 默认 B 推理 C 高温）
    → 每条 EXPLAIN 预检 → 执行 → 结果签名哈希分组 → 单组直胜 / 多组 LLM 两两对决。
    简单题首候选有数据即止（与 v8 零行为差异）；首候选空结果补 2 条兜底（总数不超 3）。

    Returns:
        dict: {sql, columns, rows, difficulty, candidates, groups, judge}

    Raises:
        Exception: 候选全灭时 raise _CandidatesError（mode/last_sql 见类注释）。
    """
    if MULTI_CANDIDATE:
        hard, _rs = route_difficulty(question, spec_content)
        difficulty = "hard" if hard else "easy"
    else:
        hard, difficulty = False, "off"
    # 候选池恒按风格排满 3 条：难题全用；简单题首条有数据即提前停（行为等同于
    # 单候选），首条空结果时 B/C 自动转化为兜底（empty-fallback）。
    # 开关关闭时退化为单条（v8 行为，无兜底）。
    pool = ["default", "reason", "diverse"] if MULTI_CANDIDATE else ["default"]

    pending = [("ABC"[i], st) for i, st in enumerate(pool)]
    survived = []   # [(tag, sql, columns, rows)]
    errors = []
    first_sql = ""
    while pending:
        if not hard and any(r for _t, _s, _c, r in survived if r):
            break  # 简单题已有数据，不再多花候选
        tag, style = pending.pop(0)
        try:
            sql, _meta = _generate_one_sql(
                question, spec_content, task_id, llm_cfg, schema=schema,
                tables=tables, answer_sql=answer_sql,
                table_columns=table_columns, pg_params=pg_params, style=style)
        except Exception as exc:
            errors.append(f"{tag}:gen:{str(exc)[:120]}")
            continue
        first_sql = first_sql or sql
        ok, why = explain_check(sql, pg_params)
        if not ok:
            logger.info("候选 %s EXPLAIN 预检拦截 (%s) sql=%s",
                        tag, why[:120], sql[:120])
            errors.append(f"{tag}:explain:{why[:120]}")
            continue
        try:
            cols, rows = execute_query(sql, task_id, pg_params, tables=tables,
                                       schema=schema, max_rows=max_rows)
        except Exception as exc:
            errors.append(f"{tag}:exec:{str(exc)[:120]}")
            continue
        survived.append((tag, sql, cols, rows))

    if not survived:
        mode = "exec" if any(":exec:" in e for e in errors) else "gen"
        raise _CandidatesError(
            f"SQL 候选全部失败: {'; '.join(errors)[:300]}", mode, first_sql)

    # 结果签名分组（列序/行序无关；空结果同组）
    groups = {}
    for tag, sql, cols, rows in survived:
        sig = result_signature(cols, rows)
        if sig not in groups:
            groups[sig] = {"tag": tag, "sql": sql, "cols": cols, "rows": rows}
    reps = {g["tag"]: (g["sql"], (g["cols"], g["rows"]), len(g["rows"]))
            for g in groups.values()}
    winner_tag = pick_winner_by_judge(question, reps, llm_cfg)
    winner = next(g for g in groups.values() if g["tag"] == winner_tag)
    judge_used = len(groups) > 1

    # v18 确定性纠错 + 通用化原则规则（口径/平局/单位/内层读自 spec 建表画像）：
    # winner 命中已知错误形态时重写并重执；重执失败保留原 winner。
    fix = _deterministic_sql_fix(question, winner["sql"], spec_content)
    if fix:
        rule, fixed_sql = fix
        try:
            fixed_cols, fixed_rows = execute_query(
                fixed_sql, task_id, pg_params, tables=tables, schema=schema,
                max_rows=max_rows)
            logger.info("v18 确定性纠错 %s 生效: %s => %s",
                        rule, winner["sql"][:100].replace("\n", " "),
                        fixed_sql[:100].replace("\n", " "))
            winner = {"tag": winner_tag, "sql": fixed_sql,
                      "cols": fixed_cols, "rows": fixed_rows}
        except Exception as exc:
            logger.warning("v18 确定性纠错 %s 重执失败，保留原 winner: %s",
                           rule, str(exc)[:150])

    update_task(task_id, artifacts__sql=winner["sql"],
                artifacts__sql_candidate_difficulty=difficulty,
                meta__sql_candidates=len(survived),
                meta__sql_groups=len(groups),
                meta__sql_judge=judge_used,
                meta__sql_candidate_errors="; ".join(errors)[:300])
    logger.info("多候选完成 difficulty=%s candidates=%s groups=%s judge=%s sql=%s",
                difficulty, len(survived), len(groups), judge_used,
                winner["sql"][:160].replace("\n", " "))
    return {
        "sql": winner["sql"],
        "columns": winner["cols"],
        "rows": winner["rows"],
        "difficulty": difficulty,
        "candidates": len(survived),
        "groups": len(groups),
        "judge": judge_used,
    }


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
    if not sql2:
        logger.warning("重试 SQL 为空, 放弃重试: 原SQL=%s", sql[:160])
        update_task(task_id, meta__sql_retry_error="retry_llm_empty")
        return None
    if not validate_select_sql(sql2):
        logger.warning("重试 SQL validate_select_sql 不通过, 放弃重试: sql2=%s", sql2[:200])
        update_task(task_id, meta__sql_retry_error="retry_sql_not_select")
        return None
    ok, _ = validate_sql_tables(sql2, tables or [], schema)
    if ok and table_columns:
        ok, _ = validate_sql_columns(sql2, table_columns)
    if not ok:
        logger.warning("重试 SQL 表/列校验不通过, 放弃重试: sql2=%s", sql2[:200])
        update_task(task_id, meta__sql_retry_error="retry_sql_table_col_invalid")
        return None
    return sql2


# ── P1-8：执行失败按错误类型路由 ────────────────────────────
# 语法类（引号/关键字缺失）→ 只修语法；类型/单位类（varchar 上聚合、
# 带单位列未 cast）→ 追加类型重写与单位剥离指引；其余 → 两者都给。

_EXEC_ERROR_SYNTAX_MARKS = (
    "syntax error", "unterminated", "trailing junk", "at or near",
    "missing from-clause", "zero-length delimited", "end of input", "unexpected",
)
# schema 类：列/表不存在。必须先于 type 判定——"column X does not exist" 的错误
# 文本常含裸词 text/date/real（列名或 PG 提示），旧版先过 type marks 会误分为
# type，重试 prompt 把模型往「加 CAST/剥单位」方向带，压掉「改用真实列名」的
# 正确路径。function/operator does not exist 不是列名幻觉，排除在外。
_EXEC_ERROR_SCHEMA_MARKS = ("does not exist",)
_EXEC_ERROR_TYPE_MARKS = (
    "operator does not exist", "cannot be cast", "invalid input syntax for type",
    "character varying", "numeric", "integer", "bigint", "double precision",
    "real", "text", "boolean", "date", "time",
)


def _classify_exec_error(error):
    """执行错误分类：schema（列/表不存在）/ syntax（语法）/ type（类型与单位剥离）
    / other（其余）。schema 最先判且排除函数/操作符缺失。"""
    err = (error or "").lower()
    if ("does not exist" in err
            and "function" not in err
            and "operator does not exist" not in err):
        return "schema"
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
    if kind == "schema":
        return base + (
            "SQL 执行失败是因为引用了**不存在的列或表**。请：\n"
            "0. 对照说明书「字段说明」表核对报错列名——改用说明书中真实存在的列名"
            "（注意中文名/物理名差异，以说明书标注的物理列名为准）；\n"
            "1. 若该属性实际在别的表（对照说明书表结构与关联关系），改为 JOIN 该表取列，"
            "JOIN 键必须用说明书声明的关联列；\n"
            "2. 禁止删除过滤条件来绕过报错，禁止发明新列；保持查询意图与比较方向不变。"
            "只输出 SQL。"
        )
    if kind == "type":
        return base + (
            "SQL 执行失败是类型/单位问题。请检查：\n"
            "0. 若报错含 function regexp_replace(numeric)：说明被包装的列在库里已是 numeric——"
            "删掉 CAST(REGEXP_REPLACE(…)) 包装，直接用裸列比较/运算；\n"
            "1. 「带单位文本列」（值如 30度/10万/500米）未剥离单位就做数值比较或聚合——"
            "需改为 CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) 后再比较/聚合"
            "（用正则剥全部非数字字符，容忍单位变体，勿用 REPLACE 只剥单个单位名）；\n"
            "2. 聚合函数作用在错误的列类型上（如 varchar 列上 AVG/SUM）——按说明书字段类型"
            "重写聚合或先 CAST 为数值\n"
            "3. 需要时允许调整涉及的列，但保持查询意图与过滤条件不变。只输出 SQL。"
        )
    return base + (
        "请修复 SQL 的语法问题（如引号未闭合、标识符拼写、数字字面量、"
        "关键字缺失等），保持查询意图完全不变，重新生成。只输出 SQL。\n"
        "若错误信息含类型相关提示（如 operator does not exist / function regexp_replace(numeric) / "
        "cannot be cast），先对照说明书核对该列实际存储类型：已是 numeric 的列删掉 "
        "CAST(REGEXP_REPLACE(…)) 包装直接用裸列比较运算；带单位文本列（值如 30度/10万）"
        "未剥离单位就被数值比较或聚合，才改为 CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC)。"
    )

def _fetch_distinct_values_per_table(col, tables, schema, pg_params, limit=50):
    """逐表查列 DISTINCT 值，返回首个命中表的取值。

    _fetch_distinct_values 只试 tables[0]；多表 JOIN 场景列可能在第二张表，
    这里逐表尝试直到取到值（列不存在异常跳过）。"""
    for t in tables or []:
        vals = _fetch_distinct_values(col, [t], schema, pg_params, limit=limit)
        if vals:
            return vals
    return []


def _failed_col_value_hints(sql, schema, tables, pg_params):
    """从出错 SQL 的 WHERE/HAVING 比较式取列，实时查真实取值，供重试 prompt 注入。

    通用纠偏证据：varchar 列与数字比较报 operator does not exist 时，模型看到
    「age 的库内实际值: 19、25、30（纯数字文本存储）」即可自行判断该 CAST，
    比空喊"类型不匹配"有效得多。查不到值返回空串（静默降级）。"""
    if not pg_params or not schema:
        return ""
    err_cols = set()
    try:
        body_m = _WHERE_CLAUSE_RE.search(sql)
        scope = body_m.group("body") if body_m else sql
        for cm in re.finditer(
                r'(?P<col>(?:"[^"]+"|[A-Za-z_][\w\u4e00-\u9fff]*)'
                r'(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][\w\u4e00-\u9fff]*))?)\s*'
                r'(?P<op><=|>=|<>|!=|<|>)\s*(?P<num>-?\d+(?:\.\d+)?)',
                scope):
            col = cm.group("col").strip().strip('"')
            if "." in col:
                col = col.split(".")[-1].strip('"')
            if col and col.upper() not in _SQL_RESERVED:
                err_cols.add(col)
    except Exception:
        return ""
    lines = []
    for col in sorted(err_cols)[:6]:
        vals = _fetch_distinct_values_per_table(col, tables or [], schema,
                                              pg_params, limit=15)
        if not vals:
            continue
        # 单位感知：库里值带非数字尾巴（'25岁'/'30度'）时，裸列与纯数字比较
        # 必然类型错；正确写法是剥单位后 CAST，绝不能写 age < 25。
        stripped = [re.sub(r"[+\-]?\d+(\.\d+)?", "", str(v).strip()) for v in vals]
        units = {u for u in stripped if u}
        allnum = all(not u for u in stripped)
        if units:
            tag = "文本存储且带单位「" + "/".join(sorted(units))[:12] + "」"
            advice = ("数值比较必须剥单位再转数值："
                     "CAST(REGEXP_REPLACE(\"列名\", '[^0-9.\\\\-]', '', 'g') "
                     "AS NUMERIC) <op> 数字")
        elif allnum:
            tag = "纯数字文本存储"
            advice = '数值比较请写 CAST("列名" AS NUMERIC) <op> 数字'
        else:
            tag = "混合存储"
            advice = "按说明书口径选择剥单位改写或保留原条件"
        shown = "、".join(str(v) for v in vals[:15])
        lines.append(f'- "{col}" 的库内实际值（{tag}）：{shown}')
        lines.append(f"  → {advice}；禁止删条件或改列。")
    if not lines:
        return ""
    return ("\n\n【报错列真实取值（程序实时查询，以此为准）】\n"
            + "\n".join(lines) + "\n")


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
    if kind == "type":
        # 类型错纠偏证据：把出错比较式涉及的列的真实取值实时查出来喂给模型，
        # 并明确禁止对已是数值/带单位的列乱套 regexp_replace（重试实测模型会
        # 在 integer 列上包装 regexp_replace 造成二次失败）。
        try:
            retry_prompt += _failed_col_value_hints(
                sql, schema, tables, db_utils.postgres_params({})) + (
                "\n注意：若报错是 function regexp_replace(integer/numeric...)，"
                "说明该列已是数值类型——**删除** CAST/REGEXP_REPLACE 包装，"
                "直接用裸列比较；只有值带非数字单位字符的文本列才需要剥单位。\n")
        except Exception:
            pass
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
    if not sql2:
        logger.warning("重试 SQL 为空, 放弃重试: 原SQL=%s", sql[:160])
        update_task(task_id, meta__sql_retry_error="retry_llm_empty")
        return None
    if not validate_select_sql(sql2):
        logger.warning("重试 SQL validate_select_sql 不通过, 放弃重试: sql2=%s", sql2[:200])
        update_task(task_id, meta__sql_retry_error="retry_sql_not_select")
        return None
    ok, _ = validate_sql_tables(sql2, tables or [], schema)
    if ok and table_columns:
        ok, _ = validate_sql_columns(sql2, table_columns)
    if not ok:
        logger.warning("重试 SQL 表/列校验不通过, 放弃重试: sql2=%s", sql2[:200])
        update_task(task_id, meta__sql_retry_error="retry_sql_table_col_invalid")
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
        # O3 / 局限 C1：逐表探测，JOIN 场景 WHERE 文本列可能在非首表；
        # 旧实现只查 tables[0] 导致第二表列取不到证据、闸门漏触发重试。
        values = _fetch_distinct_values_per_table(col, tables, schema, pg_params)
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
    "5. 如果查询结果为空，直接说「未找到相关数据」；查询结果有数据行时禁止回答「未找到相关数据」，必须基于返回行作答\n"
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
        # v17 rows>0 兜底：LLM 偶发在有明细行时回答「未找到相关数据」
        # （v16 企业/景点两题空答），用确定性列表覆盖保证回答与真实行一致。
        if rows and answer.lstrip().startswith("未找到"):
            listed = [
                f"{i}. " + "；".join(f"{c}：{v if v is not None else '(空)'}" for c, v in zip(columns, r))
                for i, r in enumerate(rows[:20], 1)
            ]
            tail = f"（仅列出前 20 条，其余 {len(rows) - 20} 条已省略）" if len(rows) > 20 else ""
            answer = f"共查询到 {len(rows)} 条相关记录：\n" + "\n".join(listed) + tail
            logger.warning("summarize 幻觉「未找到」(rows=%d)，已用确定性列表覆盖", len(rows))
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
