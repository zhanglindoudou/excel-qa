# -*- coding: utf-8 -*-
"""RAG 问答 6 阶段纯业务流水线（Design Doc §3 数据流 + §6 降级矩阵）。

无 HTTP/argparse 依赖；所有外部调用通过 db_utils/rerank_client 完成。
每个阶段函数接受 task_id 参数，通过 rag_task_store.update_task 更新状态。
"""

import json
import re

import psycopg

import os as _os

from scripts import db_utils
from scripts.rag_task_store import update_task

REWRITE_SYSTEM_PROMPT = (
    "你是一个数据分析查询改写助手。将用户的自然语言问题改写为适合数据库检索与SQL生成的查询描述，"
    "保留核心业务语义（如地区、指标、时间范围、对象），去除无关语气词，"
    "并适当扩写：补充业务同义词与描述性上下文（如「确认收入/营业收入/营收」「区域/地区/大区」），"
    "使改写结果能覆盖更广的检索表达。"
    "输出一段 40-120 字的中文检索描述，不要任何解释。"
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


def retrieve_top5(query, dataset, task_id, pg_params, embed_cfg,
                  threshold=None, top_k=None):
    """阶段 2：向量检索 top-5（复用 vector_search_core.search）。

    Args:
        query: 改写后的查询文本
        dataset: 数据集标识（可选）
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        embed_cfg: embedding_params() 返回的配置 dict
        threshold: 相似度阈值（None 用默认 0.6；embedding 服务区分度低时可调低）
        top_k: 返回最大结果数（None 用默认 5）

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
        top_k=top_k or 5,
        threshold=0.6 if threshold is None else threshold,
        params=pg_params,
        embed_url=embed_cfg["url"],
        model=embed_cfg["model"],
    )
    if not candidates:
        update_task(task_id, stage="failed", meta__error="无可匹配的检索结果")
        raise RuntimeError("无相关命中：向量检索 top-5 结果为空")
    update_task(task_id, artifacts__candidates=candidates)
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
        best_index = scored[0]["index"]
        best = candidates[best_index]
        update_task(task_id, artifacts__best=best, meta__rerank_used=True)
        return best
    except (RerankError, Exception):
        # 降级：使用向量检索 top-1
        best = candidates[0]
        update_task(task_id, artifacts__best=best, meta__rerank_used=False)
        return best


def locate_spec(candidates, task_id, minio_cfg=None):
    """阶段 4：按命中 chunk 的 dataset_id 定位数据库说明书（Design Doc §5.5）。

    查找规则（MinIO 优先，本地回退）：
    1. 从 candidates 提取 dataset_id（chunk 的 files 字段记录 database-spec.md 相对路径，
       实际对象为 MinIO 的 {bucket}/{dataset_id}/database-spec.md）
    2. MinIO 读取失败或未配置时，回退 skill 根目录本地 data/{dataset_id}/database-spec.md
    3. 仍不存在则尝试 data/{source_excel 去扩展名}/database-spec.md

    Args:
        candidates: 检索候选结果列表
        task_id: 任务 ID
        minio_cfg: db_utils.minio_params() 返回的配置 dict（含 endpoint/access_key/secret_key/bucket）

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


# SQL 黑名单关键字（负向断言，非单词边界匹配）
_SQL_BLACKLIST = re.compile(
    r"(?<!\w)(?:DROP|INSERT|UPDATE|DELETE|ALTER|TRUNCATE|CREATE|GRANT|COPY|VACUUM)(?!\w)",
    re.IGNORECASE,
)
# SQL 注入敏感模式（负向断言）
_SQL_INJECTION = re.compile(
    r"(?<!\w)(?:INTO\s+OUTFILE|pg_sleep|information_schema)(?!\w)",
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
    # 必须以 SELECT 开头，或 WITH ... SELECT（CTE）
    upper = stripped.upper()
    if upper.startswith("WITH"):
        # 要求 CTE 定义后存在主 SELECT
        last_paren = stripped.rfind(")")
        if last_paren == -1:
            return False
        after_paren = stripped[last_paren + 1:].strip()
        if not re.search(r"\bSELECT\b", after_paren, re.IGNORECASE):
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
    "2. 表名和列名必须与说明书完全一致（区分大小写时用双引号包裹）\n"
    "3. 使用 COALESCE/SUM/AVG/COUNT 等聚合函数时写好 GROUP BY\n"
    "4. 必要时用 LIMIT 控制返回行数\n"
    "5. 不得包含 DROP/INSERT/UPDATE/DELETE/ALTER/TRUNCATE/CREATE 等写操作\n"
    "6. 排序/过滤字段必须与用户问题的指标口径一致：问哪个指标最高/最多/占比，"
    "就用该指标字段做 ORDER BY/WHERE（如问「确认收入最高」则 ORDER BY 确认收入，"
    "不得改用折后销售额/销售额等近似字段）\n"
    "7. 禁止 CROSS JOIN 不同维度：多维度分析（如先定位 Top 实体再分别下钻其渠道、"
    "会员画像）应分别 GROUP BY 查询，不得用 CROSS JOIN 产生笛卡尔积"
)

# 常见业务指标关键词 → 用于口径一致性校验（从问题中提取，检查 SQL 是否命中）
_METRIC_KEYWORDS = [
    "确认收入", "营业收入", "销售额", "折后销售额", "毛利", "利润", "交易金额",
    "房费", "收入", "订单数", "订单量", "单量", "订单总量", "数量", "总量",
]


def _extract_metric_keywords(question):
    """从问题文本中提取指标关键词（去重，按长度降序以优先长词）。"""
    found = []
    for kw in _METRIC_KEYWORDS:
        if kw in question:
            found.append(kw)
    return sorted(set(found), key=len, reverse=True)


def validate_sql_semantics(sql, question):
    """SQL 语义校验：口径一致 + 禁 CROSS JOIN。

    规则：
    1. 含 CROSS JOIN → 拒绝（多维度下钻应用独立 GROUP BY 查询）
    2. 问题中出现指标关键词时，SELECT/ORDER BY 部分必须包含其中之一
       （避免问「确认收入最高」却按「折后销售额」排序）

    Args:
        sql: 生成的 SQL 文本
        question: 用户原始问题（或改写后问题）

    Returns:
        tuple[bool, str]: (是否通过, 未通过原因；通过时原因为空)
    """
    if not sql:
        return False, "SQL 为空"
    upper = sql.upper()
    if "CROSS JOIN" in upper:
        return False, "SQL 含 CROSS JOIN（多维度下钻应用独立 GROUP BY 查询）"

    kws = _extract_metric_keywords(question)
    if kws:
        upper_sql = sql.upper()
        if "ORDER BY" in upper_sql:
            # 有排序时：排序口径必须与问题指标一致（防「问确认收入却按折后销售额排序」）
            order_part = upper_sql.split("ORDER BY")[1]
            hit = any(kw in order_part for kw in kws)
            if not hit:
                return False, f"问题含指标词 {kws}，但 SQL 的 ORDER BY 未命中任一指标字段（排序口径与问题不一致）"
        else:
            # 无排序时：SELECT 必须命中指标词
            select_part = upper_sql.split("FROM")[0] if "FROM" in upper_sql else upper_sql
            hit = any(kw in select_part for kw in kws)
            if not hit:
                return False, f"问题含指标词 {kws}，但 SQL 的 SELECT 未命中任一指标字段"
    return True, ""


def generate_sql(question, spec_content, task_id, llm_cfg, schema=None, tables=None):
    """阶段 5：LLM + 说明书生成 SQL（Design Doc §5.3 + §6 降级）。

    Args:
        question: 改写后的用户问题
        spec_content: database-spec.md 内容（可为空字符串）
        task_id: 任务 ID
        llm_cfg: llm_params() 返回的配置 dict
        schema: 目标 PostgreSQL schema 名（可选；提供时提示 LLM 用 "schema"."表名" 引用）
        tables: 可用表名清单（可选；提供时约束 LLM 只能引用这些表）

    Returns:
        str: 通过校验的 SQL 语句

    Raises:
        RuntimeError: SQL 生成或校验失败时
    """
    update_task(task_id, stage="generating_sql")
    user_prompt = f"用户问题：{question}\n\n"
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

    # 语义校验（口径一致 + 禁 CROSS JOIN）：不通过则带原因重生成一次
    ok, reason = validate_sql_semantics(sql, question)
    if not ok:
        ok2 = False
        retry_prompt = (
            f"{user_prompt}\n\n上次生成的 SQL 未通过校验：{reason}\n"
            f"请重新生成：{reason}"
        )
        try:
            sql2 = db_utils.call_chat(
                messages=[
                    {"role": "system", "content": SQL_SYSTEM_PROMPT},
                    {"role": "user", "content": retry_prompt},
                ],
                url=llm_cfg["url"],
                model=llm_cfg["model"],
                temperature=llm_cfg.get("temperature", 0.3),
                max_tokens=llm_cfg.get("max_tokens", 2000),
                timeout=llm_cfg.get("timeout", 120),
            ).strip()
            if sql2.startswith("```"):
                lines = sql2.split("\n")
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                sql2 = "\n".join(lines).strip()
            if sql2 and validate_select_sql(sql2):
                ok2, reason2 = validate_sql_semantics(sql2, question)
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

    Args:
        sql: 原始 SQL
        tables: 候选表名列表（来自检索 chunk 的 tables 字段）
        schema: 目标 PostgreSQL schema 名

    Returns:
        str: 表名已限定的 SQL
    """
    qualified = sql
    for t in tables or []:
        if not t:
            continue
        esc = re.escape(t)
        # 匹配裸表名：前后不是标识符字符、引号或点号（避免误替换列名/字符串/已限定名）
        pattern = re.compile(
            r"(?<![A-Za-z0-9_\"'\u4e00-\u9fff.])" + esc + r"(?![A-Za-z0-9_\"'\u4e00-\u9fff])"
        )
        qualified = pattern.sub(f'"{schema}"."{t}"', qualified)
    return qualified


def execute_query(sql, task_id, pg_params, tables=None, schema=None):
    """阶段 6：在 excel_qa 库执行 SELECT（Design Doc §5.3 + §6 降级）。

    Args:
        sql: 通过校验的 SELECT 语句
        task_id: 任务 ID
        pg_params: postgres_params() 返回的配置 dict
        tables: 候选表名列表（可选；提供时对 SQL 裸表名做 schema 限定兜底）
        schema: 目标 PostgreSQL schema 名（可选，配合 tables 使用）

    Returns:
        tuple[list[str], list[list]]: (列名列表, 行数据列表)

    Raises:
        RuntimeError: 查询执行失败时
    """
    update_task(task_id, stage="executing_sql")
    if tables and schema:
        sql = qualify_table_names(sql, tables, schema)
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
