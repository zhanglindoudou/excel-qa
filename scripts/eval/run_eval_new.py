r"""新一批评测集（DuSQL 另外 5 库）编排：清库 → 入库新 Excel → 逐题问答 → 汇总。
复用 run_eval 的 _ask_entry / sample_questions，但 excel/questions/results 指向 *_new 目录。

用法:
  EVAL_ROUTING=locked python3 -m scripts.eval.run_eval_new            # 全量(每库10题)
  EVAL_ROUTING=locked python3 -m scripts.eval.run_eval_new --per 12   # 每库题数
"""
import json
import sys
from pathlib import Path

from scripts.eval import api_client, config, run_eval

EVAL_DIR = config.EVAL_DIR
EXCEL_DIR = EVAL_DIR / "excel_new"
SUBSET_DIR = EVAL_DIR / "subset_new"
GOLD_DIR = EVAL_DIR / "gold"
RESULTS = EVAL_DIR / "eval_results_new.json"

NEW_DBS = ["中国旅行社", "互联网企业", "毕业生薪资", "诺贝尔奖项", "医院"]


def sample_questions_new(db, questions, limit):
    """同 run_eval.sample_questions 逻辑，但用新 gold 目录。"""
    from scripts.eval import db_gold, fetch_dusql
    out = []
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


def main(per=10):
    results = RESULTS.read_text(encoding="utf-8") if RESULTS.exists() else "[]"
    results = json.loads(results)
    done = {r["db"] for r in results if r.get("questions")}
    for db in NEW_DBS:
        if db in done:
            continue
        excel = EXCEL_DIR / f"{db}.xlsx"
        entry = {"db": db}
        if not excel.exists():
            entry["error"] = "excel 缺失"
        else:
            ok, info = api_client.ingest_upload(excel, run_eval._safe_name(db),
                                               timeout=run_eval.INGEST_TIMEOUT)
            if not ok:
                entry.update({"ok": False, "ingest_failed": True, "info": info})
            else:
                dataset_id = info.get("dataset_id") if isinstance(info, dict) else None
                qf = SUBSET_DIR / db / "questions.json"
                qs = json.loads(qf.read_text(encoding="utf-8")) if qf.exists() else []
                items = [run_eval._ask_entry(q, dataset_id)
                        for q in sample_questions_new(db, qs, per)]
                entry.update({"ok": True, "dataset_id": dataset_id,
                            "info": info, "questions": items})
        for i, old in enumerate(results):
            if old["db"] == db:
                results[i] = entry
                break
        else:
            results.append(entry)
        RESULTS.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                          encoding="utf-8")
        print(f"[run_eval_new] {db}: {'ok' if entry.get('ok') else '失败'} "
              f"题数={len(entry.get('questions', []))}", flush=True)
    return results


if __name__ == "__main__":
    per = 10
    if "--per" in sys.argv:
        per = int(sys.argv[sys.argv.index("--per") + 1])
    main(per)
