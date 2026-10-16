# docker/backend/app/ask_service.py
import json
import os
import sys
import threading
import time

from app.config import settings
from app.llm_client import chat
from app.logging_config import get_logger
from app.task_store import TaskStore

logger = get_logger(__name__)

# 注入 search skill 路径
sys.path.insert(0, settings.skill_search)


def json_safe(value):
    """把查询结果中的非 JSON 类型（Decimal/date 等）转为可序列化类型。"""
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    from decimal import Decimal
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):  # date/datetime
        return value.isoformat()
    return str(value)


_skill_llm_patched = False


def patch_skill_llm():
    """运行时替换 skill 的 db_utils.call_chat 为带认证的 LLM 客户端。

    原因：skill 的 call_chat 不支持 API key 认证（DeepSeek 等公网 API 需要
    Bearer 头）。通过 monkeypatch 注入，不改 skill 任何文件。
    惰性：仅当 skill 目录可导入时执行（测试环境无 skill 时不报错）。
    幂等：多次调用只替换一次。

    注意：透传 no_think 参数以关闭 thinking 模式。
    透传认证 key 以支持公网 API。
    """
    global _skill_llm_patched
    if _skill_llm_patched:
        return
    try:
        from scripts import db_utils
    except ImportError:
        return

    def _chat(messages, url=None, model=None, temperature=0.3,
              max_tokens=16000, timeout=120, no_think=True):
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        return chat(system, user, url=url, model=model,
                    api_key=settings.llm_api_key,
                    temperature=temperature, max_tokens=max_tokens,
                    no_think=no_think, timeout=timeout)

    db_utils.call_chat = _chat
    _skill_llm_patched = True


def resolve_schema(dataset: str | None, best: dict | None) -> str | None:
    """数据集显式指定用之；否则自动路由到 rerank best 的 dataset_id。"""
    if dataset:
        return dataset
    if best and best.get("dataset_id"):
        return best["dataset_id"]
    return None


def _sql_question_text(question: str, task_id: str) -> tuple[str, str]:
    """决定送进 SQL 生成的问题文本：优先改写阶段归一化文本，否则回退原文。

    返回 (文本, 来源标记)。开关 QA_REWRITE_LEXICAL_SQL != "1" 恒回退原文。
    护栏：normalized 缺失/空白/长度超 max(3×原问题长, 200) 视为不可信，回退。
    默认关闭：BIRD 消融无机制性正信号（裁定见
    docs/superpowers/reports/2026-10-16-rewrite-lexical-ablation.md），需要时显式置 "1"。
    """
    if os.environ.get("QA_REWRITE_LEXICAL_SQL", "0") != "1":
        return question, "original_switch_off"
    try:
        from scripts import rag_task_store
        rec = rag_task_store.get_task(task_id) or {}
        norm = (rec.get("artifacts") or {}).get("normalized_query") or ""
    except Exception:
        return question, "original_fallback"
    if not norm.strip() or len(norm) > max(len(question) * 3, 200):
        return question, "original_fallback"
    return norm, "normalized"


def _fetch_dataset_meta(dataset_id: str, pg_params: dict) -> dict:
    """从 asset_datasets 表查询数据集展示元数据（直连路径的 best 构造）。

    查询失败返回空兜底（topic/source_excel 显示未知，不影响主流程）。
    """
    try:
        import psycopg
        with psycopg.connect(
            dbname=pg_params.get("database", "excel_qa"),
            host=pg_params.get("host", "localhost"),
            port=pg_params.get("port", "5432"),
            user=pg_params.get("user", "postgres"),
            password=pg_params.get("password", ""),
            connect_timeout=5,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT dataset_name, source_file FROM public.asset_datasets WHERE dataset_id = %s",
                    (dataset_id,),
                )
                row = cur.fetchone()
                if row:
                    return {"dataset_id": dataset_id,
                            "topic": row[0] or "",
                            "source_excel": row[1] or ""}
    except Exception:
        pass
    return {"dataset_id": dataset_id, "topic": "", "source_excel": ""}


def _tables_from_schema_json(dataset_id: str) -> list[str]:
    """从 assets 的 database_schema.json 读取表名清单（直连路径的表名校验）。

    文件缺失/解析失败返回空列表（validate_sql_tables 空表清单直接通过，
    说明书表清单仍可支撑 SQL 生成）。
    """
    try:
        path = os.path.join(settings.assets_dir, dataset_id, "database_schema.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return sorted({t["表名"] for t in data.get("tables", [])})
    except Exception:
        return []


def _has_multi_topic_signal(question: str) -> bool:
    """检测问题是否包含跨数据集信号（并列连接词、多个问号等）。

    用于多数据集查询判定：只有问题明确涉及多个主题时才触发多schema查询，
    避免所有 dataset=None 的问题都走多数据集路径。
    """
    import re
    # 并列连接词：和、与、及、以及、各（如"各是多少"）
    if re.search(r'(和|与|及|以及|各是多少|分别)', question):
        return True
    # 多个问号：拆成多个问题
    if question.count("？") > 1 or question.count("?") > 1:
        return True
    return False


def _mirror_loop(task_id: str, store: TaskStore, stop: threading.Event):
    from scripts import rag_task_store
    while not stop.is_set():
        rec = rag_task_store.get_task(task_id)
        if rec:
            store.update(task_id, stage=rec.get("stage"),
                         meta={**rec.get("meta", {}), "artifacts": json_safe(rec.get("artifacts", {}))})
        if rec and rec.get("stage") in ("done", "failed"):
            break
        time.sleep(0.5)


def run_ask(task_id: str, question: str, dataset: str | None, store: TaskStore):
    """后台线程：执行 rag_pipeline 6 阶段并镜像状态到 Redis。

    无数据规则：查询结果为空（rows 为空）或 SQL 执行失败时，**不调用 LLM
    总结**（防止编造），直接返回「未找到相关数据」；只有确实查到数据才走
    summarize_answer。
    """
    patch_skill_llm()  # 惰性注入：首次调用时替换 skill 的 LLM 客户端
    from scripts import db_utils, rag_pipeline
    # 初始化 skill 内存任务（task_id 对齐）：rewrite/retrieve 等阶段的中间产物
    # （rewrite_entities/候选等）写入内存任务，供实体闸门等依赖——此前未创建
    # 导致 update 静默失败，实体闸门在生产链路从未生效（跨数据集串扰根因）
    rag_pipeline.create_task(question, dataset=dataset, task_id=task_id)

    llm_cfg = db_utils.llm_params({})
    pg_params = db_utils.postgres_params({})
    embed_cfg = db_utils.embedding_params({})
    rerank_cfg = db_utils.rerank_params({})
    minio_cfg = db_utils.minio_params({})

    stop = threading.Event()
    t = threading.Thread(target=_mirror_loop, args=(task_id, store, stop), daemon=True)
    t.start()

    try:
        logger.info("问答开始 task=%s dataset=%r query=%s", task_id, dataset, question[:100])
        if dataset:
            # 直连路径：dataset 指定，跳过 RAG 检索（省时 + 杜绝跨数据集串扰），
            # 保留改写（提取核心实体词供 SQL 过滤 + 同义词扩写辅助 SQL 生成），
            # 直接用该数据集的数据库说明书生成 SQL
            store.update(task_id, stage="rewriting")
            rewritten = rag_pipeline.rewrite_query(question, task_id, llm_cfg)
            logger.debug("直连 rewrite: %s", rewritten[:200])
            candidates = []
        else:
            store.update(task_id, stage="rewriting")
            rewritten = rag_pipeline.rewrite_query(question, task_id, llm_cfg)
            logger.debug("rewrite: %s", rewritten[:200])
            store.update(task_id, stage="retrieving")
            candidates = rag_pipeline.retrieve_top5(rewritten, dataset, task_id, pg_params, embed_cfg)
            logger.info("检索命中 %s 条（dataset=%r）", len(candidates), dataset)
            store.update(task_id, stage="reranking")

        # ── 多数据集检测（仅未指定 dataset 时）──
        detected = rag_pipeline.detect_datasets(candidates) if candidates else []
        # 改写失败时禁用多数据集路径：改写失败（LLM 不可用）意味着 entities 为空、
        # 实体闸门跳过，跨数据集候选未被相关性过滤——此时保守走单数据集
        # （rerank top-1 所属数据集），避免无关数据集混入汇总
        from scripts import rag_task_store
        _rec = rag_task_store.get_task(task_id)
        _rewrite_ok = bool(_rec and _rec.get("meta", {}).get("rewrite_ok", True))
        multi_schema = (
            dataset is None
            and len(detected) > 1
            and _has_multi_topic_signal(question)
            and _rewrite_ok
        )

        if multi_schema:
            # 多数据集：每个 schema 独立查询，最后汇总
            logger.info("检测到多数据集查询: %s", detected)
            all_results = []
            for schema in detected:
                best = rag_pipeline.get_best_for_schema(candidates, schema)
                if not best:
                    continue
                logger.debug("多数据集 best: schema=%s topic=%s answer_sql=%s",
                             schema, best.get("topic"), bool(best.get("answer_sql")))
                if best.get("answer_sql"):
                    logger.info("命中人工知识 chunk（answer_sql 参考已注入 SQL 生成）topic=%s",
                                best.get("topic"))
                try:
                    store.update(task_id, stage="generating_sql")
                    spec = rag_pipeline.locate_spec(candidates, task_id, minio_cfg, schema=schema)
                    tables = rag_pipeline.filter_tables_for_schema(candidates, schema)
                    table_columns = rag_pipeline.load_table_columns(
                        schema, minio_cfg, settings.assets_dir)
                    # v9 多候选（与单数据集路径一致；QA_MULTI_CANDIDATE=0 回退 v8 单候选）
                    sql_q, q_src = _sql_question_text(question, task_id)
                    logger.debug("SQL 问题文本来源: %s", q_src)
                    cand = rag_pipeline.generate_candidates(
                        sql_q, spec, task_id, llm_cfg,
                        schema=schema, tables=tables,
                        answer_sql=best.get("answer_sql"),
                        table_columns=table_columns, pg_params=pg_params,
                        max_rows=settings.max_query_rows)
                    sql = cand["sql"]
                    cols, rows = cand["columns"], cand["rows"]
                    store.update(task_id, stage="executing_sql")
                    retried = False
                    if not rows:
                        # 证据闸门 + LLM 重试（与单数据集路径一致）
                        should_retry, evidence = rag_pipeline.gate_empty_result(
                            sql, rewritten, schema, tables, pg_params)
                        logger.info("多数据集证据闸门: schema=%s should_retry=%s evidence_cols=%s",
                                    schema, should_retry, list(evidence.keys()) or "无")
                        if should_retry:
                            sql2 = rag_pipeline.regenerate_sql_with_values(
                                rewritten, spec, sql, evidence, task_id, llm_cfg,
                                schema=schema, tables=tables,
                                retry_model=settings.retry_llm_model or None,
                                table_columns=table_columns)
                            if sql2:
                                retried = True
                                cols2, rows2 = rag_pipeline.execute_query(
                                    sql2, task_id, pg_params, tables=tables,
                                    schema=schema, max_rows=settings.max_query_rows)
                                sql = sql2
                                cols, rows = cols2, rows2
                                logger.info("多数据集空结果重试成功 schema=%s rows=%s",
                                            schema, len(rows))
                    all_results.append({"schema": schema, "best": best, "sql": sql,
                                        "cols": cols, "rows": rows, "retried": retried,
                                        "tables": rag_pipeline.extract_table_names(sql)})
                    logger.info("多数据集 schema=%s rows=%s", schema, len(rows))
                except Exception as exc:
                    logger.warning("多数据集 schema=%s 查询失败: %s", schema, exc)
                    all_results.append({"schema": schema, "best": best, "sql": "",
                                        "cols": [], "rows": [],
                                        "error": str(exc)[:200], "tables": []})

            if not all_results:
                store.update(task_id, stage="done", status="success",
                             meta={"no_data": True, "no_data_reason": "多数据集查询全部失败"},
                             artifacts={"answer": "未找到相关数据：查询未能执行（涉及多个数据集，查询均失败）。",
                                        "sql": "", "columns": [], "rows": [],
                                        "source_excel": "", "topic": "", "dataset_id": ""})
                return

            store.update(task_id, stage="summarizing")
            answer = rag_pipeline.summarize_multi(all_results, question, task_id, llm_cfg)
            # 合并 artifacts（用第一个结果的主SQL和best）
            first = all_results[0]
            store.update(task_id, stage="done", status="success",
                         # 与单数据集路径一致：meta 记录空结果重试是否发生（Part D）
                         meta={"sql_retried_empty":
                               any(r.get("retried") for r in all_results)},
                         artifacts={"answer": answer,
                                    "sql": first.get("sql", ""),
                                    "columns": json_safe(first.get("cols", [])),
                                    "rows": json_safe(first.get("rows", [])),
                                    "source_excel": first.get("best", {}).get("source_excel", ""),
                                    "topic": first.get("best", {}).get("topic", ""),
                                    "dataset_id": first.get("schema", ""),
                                    "multi_schema": True,
                                    "all_schemas": detected,
                                    "tables": rag_pipeline.extract_table_names(first.get("sql", ""))})
            logger.info("多数据集问答完成 task=%s schemas=%s", task_id, detected)
        else:
            if dataset:
                # 直连：dataset 指定，跳过 rerank——best 从资产元数据构造，
                # 表清单从 database_schema.json 读取（保持表名校验不减弱）
                schema = dataset
                best = _fetch_dataset_meta(schema, pg_params)
                all_tables = _tables_from_schema_json(schema)
                table_columns = rag_pipeline.load_table_columns(
                    schema, minio_cfg, settings.assets_dir)
                logger.info("直连 dataset=%s tables=%s cols_map=%s",
                            schema, len(all_tables), bool(table_columns))
            else:
                # 单数据集：原有逻辑
                best = rag_pipeline.rerank_top1(candidates, rewritten, task_id, rerank_cfg)
                schema = resolve_schema(dataset, best)
                logger.info("rerank best topic=%s -> schema=%s", best.get("topic"), schema)
                logger.debug("best 详情: topic=%s similarity=%s answer_sql=%s source_excel=%s",
                             best.get("topic"), best.get("similarity"),
                             bool(best.get("answer_sql")), best.get("source_excel"))
                if best.get("answer_sql"):
                    logger.info("命中人工知识 chunk（answer_sql 参考已注入 SQL 生成）topic=%s",
                                best.get("topic"))
                all_tables = rag_pipeline.filter_tables_for_schema(candidates, schema)
            spec = rag_pipeline.locate_spec(candidates, task_id, minio_cfg, schema=schema)
            table_columns = rag_pipeline.load_table_columns(
                schema, minio_cfg, settings.assets_dir)
            # v9 多候选：规则路由判难 → 1~3 条候选 → EXPLAIN 预检 → 执行 →
            # 结果分组 → 单组直胜/多组 LLM 对决（简单题零行为差异，QA_MULTI_CANDIDATE=0 回退 v8）
            candidate_meta = {}
            exec_failed = False
            _exec_err = ""
            sql = ""
            columns, rows = [], []
            logger.debug("SQL 生成入参: schema=%s tables=%d answer_sql=%s spec_len=%d cols_map=%s",
                         schema, len(all_tables), bool(best.get("answer_sql")),
                         len(spec or ""), bool(table_columns))
            try:
                sql_q, q_src = _sql_question_text(question, task_id)
                logger.debug("SQL 问题文本来源: %s", q_src)
                cand = rag_pipeline.generate_candidates(
                    sql_q, spec, task_id, llm_cfg,
                    schema=schema, tables=all_tables,
                    answer_sql=best.get("answer_sql"),
                    table_columns=table_columns, pg_params=pg_params,
                    max_rows=settings.max_query_rows)
                sql = cand["sql"]
                columns, rows = cand["columns"], cand["rows"]
                # 确定性纠错：候选产出后立即过一遍（P1-P8），命中且可执行则替换。
                _fix = rag_pipeline._deterministic_sql_fix(rewritten, sql, spec)
                if _fix:
                    _rule, _fixed = _fix
                    try:
                        _fc, _fr = rag_pipeline.execute_query(
                            _fixed, task_id, pg_params, tables=all_tables,
                            schema=schema, max_rows=settings.max_query_rows)
                        logger.info("候选后确定性纠错 %s 生效: %s => %s",
                                    _rule, sql[:70].replace("\n", " "),
                                    _fixed[:70].replace("\n", " "))
                        sql, columns, rows = _fixed, _fc, _fr
                    except Exception as _e:
                        logger.warning("候选后确定性纠错 %s 重执失败保留原SQL: %s",
                                       _rule, str(_e)[:120])
                candidate_meta = {"sql_candidates": cand["candidates"],
                                  "difficulty": cand["difficulty"],
                                  "sql_judge": cand["judge"]}
                logger.info("SQL 候选完成 difficulty=%s candidates=%s judge=%s sql=%s",
                            cand["difficulty"], cand["candidates"], cand["judge"],
                            sql[:300].replace("\n", " "))
                store.update(task_id, stage="executing_sql")
                logger.info("SQL 执行成功 rows=%s", len(rows))
            except Exception as exc:
                # 候选链失败（含 explain/安全校验全灭 mode=gen）：只要留下过一条 SQL，
                # 就把错误喂回 LLM 重生一次（v8「执行失败重试」能力不丢）；
                # 完全没生成出 SQL（首生失败/安全校验挂）→ 外层 except 按生成失败处理。
                last_sql = getattr(exc, "last_sql", "")
                if not last_sql:
                    raise
                _exec_err = str(exc)
                sql = last_sql
                exec_failed = True
                logger.warning("SQL 候选链失败（进入重生一次）: %s", exc)
            if exec_failed:
                    logger.warning("SQL 执行失败（无数据规则）: %s", _exec_err)
                    # 执行失败重试一次：注入 PG 错误让 LLM 修复语法，避免
                    # 「未找到相关数据（查询未能执行）」的费解死路（如引号未闭合）
                    retried = False
                    try:
                        sql2 = rag_pipeline.regenerate_sql_with_error(
                            rewritten, spec, sql, _exec_err, task_id, llm_cfg,
                            schema=schema, tables=all_tables,
                            retry_model=settings.retry_llm_model or None,
                            table_columns=table_columns)
                        if sql2:
                            retried = True
                            columns, rows = rag_pipeline.execute_query(
                                sql2, task_id, pg_params, tables=all_tables,
                                schema=schema, max_rows=settings.max_query_rows)
                            sql = sql2
                            # 重生后同样过确定性纠错
                            _fix = rag_pipeline._deterministic_sql_fix(rewritten, sql, spec)
                            if _fix:
                                _rule, _fixed = _fix
                                try:
                                    _fc, _fr = rag_pipeline.execute_query(
                                        _fixed, task_id, pg_params, tables=all_tables,
                                        schema=schema, max_rows=settings.max_query_rows)
                                    sql, columns, rows = _fixed, _fc, _fr
                                except Exception:
                                    pass
                            logger.info("执行失败重试成功 rows=%s", len(rows))
                            store.update(task_id, stage="summarizing")
                            answer = rag_pipeline.summarize_answer(
                                rewritten, best, columns, rows, sql, task_id, llm_cfg)
                            store.update(task_id, stage="done", status="success",
                                         meta={"sql_retried_error": True, **candidate_meta},
                                         artifacts={"answer": answer, "sql": sql,
                                                    "columns": json_safe(columns),
                                                    "rows": json_safe(rows),
                                                    "source_excel": best.get("source_excel"),
                                                    "topic": best.get("topic"),
                                                    "dataset_id": schema,
                                                    "tables": rag_pipeline.extract_table_names(sql)})
                            return
                    except Exception as exc2:
                        logger.warning("执行失败重试仍失败: %s", exc2)
                    store.update(task_id, stage="done", status="success",
                                 meta={"no_data": True, "no_data_reason": _exec_err,
                                       "sql_retried_error": retried},
                                 artifacts={"answer": "未找到相关数据：查询未能执行（" + _exec_err[:200] + "）",
                                            "sql": sql, "columns": [], "rows": [],
                                            "source_excel": best.get("source_excel"),
                                            "topic": best.get("topic"), "dataset_id": schema})
                    return
            retried = False
            if not rows:
                logger.info("查询 0 行（无数据规则），进入证据闸门判断")
                # 证据闸门: 查 WHERE 文本列真实取值,判断是否命名差异
                should_retry, evidence = rag_pipeline.gate_empty_result(
                    sql, rewritten, schema, all_tables, pg_params)
                logger.info("证据闸门: should_retry=%s evidence_cols=%s",
                            should_retry, list(evidence.keys()) or "无")
                if should_retry:
                    sql2 = rag_pipeline.regenerate_sql_with_values(
                        rewritten, spec, sql, evidence, task_id, llm_cfg,
                        schema=schema, tables=all_tables,
                        retry_model=settings.retry_llm_model or None,
                        table_columns=table_columns)
                    if sql2:
                        retried = True
                        columns, rows = rag_pipeline.execute_query(
                            sql2, task_id, pg_params, tables=all_tables,
                            schema=schema, max_rows=settings.max_query_rows)
                        sql = sql2
                        logger.info("空结果重试成功 rows=%s", len(rows))
                if not rows:
                    # 注意: TaskStore.update 的 meta 是整体替换语义,须一次合并全部标记
                    meta = {"no_data": True, **candidate_meta}
                    if retried:
                        meta["sql_retried_empty"] = True
                    store.update(task_id, stage="done", status="success",
                                 meta=meta,
                                 artifacts={"answer": "未找到相关数据：查询执行成功，但没有找到符合条件的数据。",
                                            "sql": sql, "columns": columns, "rows": [],
                                            "source_excel": best.get("source_excel"),
                                            "topic": best.get("topic"), "dataset_id": schema,
                                            "tables": rag_pipeline.extract_table_names(sql)})
                    return
            store.update(task_id, stage="summarizing")
            # 确定性纠错最终闸：regenerate_* 产出的 SQL 未经 P1-P8，此处统一再过一遍，
            # 命中且可执行则替换（覆盖候选/重试/再生所有路径的单位阈值等错误）。
            _fix = rag_pipeline._deterministic_sql_fix(rewritten, sql, spec)
            if _fix:
                _rule, _fixed = _fix
                try:
                    _fc, _fr = rag_pipeline.execute_query(
                        _fixed, task_id, pg_params, tables=all_tables, schema=schema)
                    logger.info("ask_service 最终确定性纠错 %s 生效: %s => %s",
                                _rule, sql[:80].replace("\n", " "),
                                _fixed[:80].replace("\n", " "))
                    sql, columns, rows = _fixed, _fc, _fr
                except Exception as _e:
                    logger.warning("ask_service 最终确定性纠错 %s 重执失败保留原SQL: %s",
                                   _rule, str(_e)[:120])
            answer = rag_pipeline.summarize_answer(rewritten, best, columns, rows, sql, task_id, llm_cfg)

            logger.info("问答完成 task=%s answer=%s", task_id, answer[:100].replace("\n", " "))
            _meta = dict(candidate_meta)
            if retried:
                _meta["sql_retried_empty"] = True
            store.update(task_id, stage="done", status="success",
                         meta=_meta,
                         artifacts={"answer": answer, "sql": sql, "columns": json_safe(columns),
                                    "rows": json_safe(rows), "source_excel": best.get("source_excel"),
                                    "topic": best.get("topic"), "dataset_id": schema,
                                    "tables": rag_pipeline.extract_table_names(sql)})
    except Exception as exc:
        logger.error("问答失败 task=%s: %s\n%s", task_id, exc,
                     __import__("traceback").format_exc())
        store.update(task_id, stage="failed", status="error", error=str(exc))
    finally:
        stop.set()


def save_knowledge(task_id, store):
    """把人工认可的问答（问题+SQL）保存为向量库新 chunk。

    读取任务记录的 artifacts：sql/dataset_id/tables/source_excel，
    topic=原始问题、chunk_id='manual-qa'，embedding=问题向量。
    撞键（同数据集同问题）→ ON CONFLICT DO UPDATE 更新。

    Raises:
        ValueError: 任务无 SQL / 无 dataset_id / SQL 未通过安全校验
        RuntimeError: embedding 或数据库异常
    """
    from scripts import db_utils, rag_pipeline
    rec = store.get(task_id)
    if not rec or rec.get("kind") != "ask":
        raise ValueError("问答任务不存在")
    arts = rec.get("artifacts") or {}
    sql = arts.get("sql") or ""
    dataset_id = arts.get("dataset_id") or ""
    if not sql or not dataset_id:
        raise ValueError("该问答无可用 SQL")
    if not rag_pipeline.validate_select_sql(sql):
        raise ValueError("SQL 未通过安全校验，拒绝保存")
    question = rec.get("question") or ""
    if not question.strip():
        raise ValueError("问题为空，拒绝保存")
    logger.debug("保存知识入参: task=%s question=%s dataset=%s sql_len=%d",
                 task_id, question, dataset_id, len(sql))

    embed_cfg = db_utils.embedding_params({})
    embedding = db_utils.call_embedding(question, embed_cfg["url"],
                                        embed_cfg["model"])
    raw = json.dumps({"标题": question, "内容": question,
                      "可回答问题": [question]}, ensure_ascii=False)
    tables = json.dumps(arts.get("tables") or [], ensure_ascii=False)
    files = json.dumps([], ensure_ascii=False)
    pg = db_utils.postgres_params({})
    try:
        import psycopg
        with psycopg.connect(
            dbname=pg.get("database", "excel_qa"),
            host=pg.get("host", "localhost"),
            port=pg.get("port", "5432"),
            user=pg.get("user", "postgres"),
            password=pg.get("password", ""),
            connect_timeout=5,
        ) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO public.asset_chunk_vectors "
                    "(dataset_id, topic, chunk_id, content, embedding, "
                    " tables, files, source_excel, answer_sql, raw) "
                    "VALUES (%s, %s, %s, %s, %s::vector, %s::jsonb, "
                    "        %s::jsonb, %s, %s, %s::jsonb) "
                    "ON CONFLICT (dataset_id, topic, chunk_id) DO UPDATE "
                    "SET answer_sql = EXCLUDED.answer_sql, "
                    "    embedding = EXCLUDED.embedding, "
                    "    content = EXCLUDED.content, "
                    "    raw = EXCLUDED.raw, "
                    "    tables = EXCLUDED.tables, "
                    "    files = EXCLUDED.files, "
                    "    source_excel = EXCLUDED.source_excel",
                    (dataset_id, question, "manual-qa", question, embedding,
                     tables, files, arts.get("source_excel") or "",
                     sql, raw),
                )
    except Exception as exc:
        raise RuntimeError(f"保存知识失败: {exc}") from exc
    logger.info("知识已落库 topic=%s dataset=%s chunk_id=manual-qa", question, dataset_id)
    return {"saved": True, "dataset_id": dataset_id, "topic": question}
