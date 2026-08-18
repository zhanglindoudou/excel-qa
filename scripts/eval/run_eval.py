r"""Task 6: 编排 — 5 库 Excel 入库（真实系统 API）→ 抽样跑题 → 汇总 eval_results.json。

流程（main）：
1. 每库：api_client.ingest_upload(excel, 数据集名)；数据集名 = _safe_name(db)
   （清洗非法字符，满足 ^[\w一-鿿-]+$）
2. 入库成功后读 questions.json，sample_questions() 抽 ~10 道 gold SQL
   可执行的题（本地 sqlite 校验），逐题 api_client.ask_question（**不带
   dataset，走完整 RAG 检索路径**——设计约束：测系统真实跨库检索/rerank
   能力，不直连数据集）；入库失败记 ingest_failed 不跑题
3. 每库完成后立即写盘 config.EVAL_DIR / "eval_results.json"（断点续跑）：
   已有结果中 questions 非空的库视为已完成，下次运行自动跳过
"""
import json
import re
from pathlib import Path

from scripts.eval import api_client, config, db_gold, fetch_dusql

# 入库含 LLM 分析/建 schema，实测 5-15 分钟；客户端轮询超时放宽（config 默认 300s 过紧）
INGEST_TIMEOUT = 1800


def _safe_name(db: str) -> str:
    """数据集名清洗：去空格/括号/斜杠 → 下划线；空结果回退 dataset。"""
    name = re.sub(r"[\s（）()/\\]", "_", db)
    return name if name else "dataset"


def sample_questions(db: str, questions: list[dict], limit: int = 10) -> list[dict]:
    """按原顺序筛出 gold SQL 可执行的题，取前 limit 条（确定性，不随机）。

    可执行 = fetch_dusql.normalize_sql 规范化后 db_gold.run_gold 的 error is None；
    每题附加 "gold_sql_normalized" 字段（normalize 后的 SQL）。
    某库可执行题不足 limit 时取全部可执行题，不硬凑。
    """
    out: list[dict] = []
    for q in questions:
        if len(out) >= limit:
            break
        norm = fetch_dusql.normalize_sql(q["gold_sql"])
        res = db_gold.run_gold(db, norm)
        if res is not None and res.get("error") is None:
            item = dict(q)
            item["gold_sql_normalized"] = norm
            out.append(item)
    return out


def _ask_entry(q: dict) -> dict:
    """问一题：ask 结果按 {ok, info, error} 结构记录。

    设计约束：跑题一律 POST /api/ask 不带 dataset（测完整 RAG 检索路径）。
    """
    aok, ainfo = api_client.ask_question(q["question"])
    err = None if aok else (ainfo or {}).get("error")
    return {"question": q["question"], "gold_sql": q["gold_sql"],
            "gold_sql_normalized": q.get("gold_sql_normalized"),
            "ask": {"ok": aok, "info": ainfo, "error": err}}


def _run_one(db: str, excel: Path) -> dict:
    ok, info = api_client.ingest_upload(excel, _safe_name(db), timeout=INGEST_TIMEOUT)
    if not ok:
        return {"ok": False, "ingest_failed": True, "info": info}
    # dataset_id 仅作元数据记录（对应入库数据集），跑题不走直连（见 _ask_entry）
    dataset_id = info.get("dataset_id") if isinstance(info, dict) else None
    qf = config.EVAL_DIR / "subset" / db / "questions.json"
    if not qf.exists():
        return {"ok": True, "dataset_id": dataset_id, "info": info,
                "questions": [], "error": "questions.json 缺失"}
    qs = json.loads(qf.read_text(encoding="utf-8"))
    items = [_ask_entry(q) for q in sample_questions(db, qs)]
    return {"ok": True, "dataset_id": dataset_id, "info": info, "questions": items}


def main() -> list[dict]:
    out_path = config.EVAL_DIR / "eval_results.json"
    results = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else []
    # 断点续跑：questions 非空的库视为已跑过，整库跳过（不做题级断点）
    done = {r["db"] for r in results if r.get("questions")}
    for db in config.SELECTED_DBS:
        if db in done:
            continue
        excel = config.EVAL_DIR / "excel" / f"{db}.xlsx"
        entry = {"db": db}
        if not excel.exists():
            entry["error"] = "excel 缺失"
        else:
            entry.update(_run_one(db, excel))
        # 同库已有旧条目（如上次 ingest 失败/未跑完）则原地替换，避免重复累积
        for i, old in enumerate(results):
            if old["db"] == db:
                results[i] = entry
                break
        else:
            results.append(entry)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        print(f"[run_eval] {db}: {'ok' if entry.get('ok') else '失败'} "
              f"题数={len(entry.get('questions', []))}", flush=True)
    return results


if __name__ == "__main__":
    results = main()
    print(json.dumps(results, ensure_ascii=False, indent=1)[:2000])
    ok_n = sum(1 for r in results if r.get("ok"))
    q_n = sum(len(r.get("questions", [])) for r in results)
    print(f"SUMMARY 库数={len(results)} 入库成功={ok_n} 题数={q_n}")
