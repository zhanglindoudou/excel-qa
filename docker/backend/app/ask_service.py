# docker/backend/app/ask_service.py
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
    from scripts import db_utils, rag_pipeline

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
