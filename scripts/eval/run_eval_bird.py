r"""BIRD Mini-Dev 测评编排：ingest → ask → 落盘 eval_results_bird.json。

与 run_eval / run_eval_new 的差别（只有两处，其余全部复用）：
1. **金标 SQL 不做 normalize_sql**：BIRD 官方 SQL 本身就是 SQLite 方言，直接可执行；
   DuSQL 那套 MySQL 风格规范化对 BIRD 是多余且有风险的。
2. **gold 目录指向 data/bird/gold**：db_gold.run_gold 默认读 DuSQL 的 gold/，
   这里用 _run_gold_on 显式指定库文件路径。

路由模式沿用 config.ROUTING_MODE（缺省 locked：每题带 dataset_id 直连目标库）。

用法:
  EVAL_BASE_URL=http://172.20.0.7:8000 python3 -m scripts.eval.run_eval_bird
  ... --per 10                 # 每库题数（缺省 10）
  ... --dbs superhero toxicology
  EVAL_ROUTING=routed ...       # 测跨库检索路由
"""
import json
import sqlite3
import sys
from pathlib import Path

from scripts.eval import api_client, config, fetch_bird, run_eval

EVAL_DIR = config.EVAL_DIR
EXCEL_DIR = fetch_bird.EXCEL_DIR
SUBSET_DIR = fetch_bird.SUBSET_DIR
GOLD_DIR = fetch_bird.GOLD_DIR
RESULTS = EVAL_DIR / "eval_results_bird.json"

INGEST_TIMEOUT = 1800


def run_gold_on(db_id: str, sql: str) -> dict | None:
    """在指定 BIRD 金标库上执行 gold SQL，返回 {rows, columns, error} 或 None（库缺失）。

    与 db_gold.run_gold 同构，但库路径来自 BIRD 的 gold 目录，且不做任何 SQL 改写。
    """
    db_path = GOLD_DIR / f"{db_id}.db"
    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cur = conn.execute(sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
            return {"columns": cols, "rows": [list(r) for r in rows],
                    "error": None}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 —— gold 执行失败要如实记录，不抛出
        return {"columns": [], "rows": [], "error": f"{type(e).__name__}: {e}"}


def sample_questions_bird(db_id: str, questions: list[dict], limit: int) -> list[dict]:
    """按 question_id 升序取前 limit 条「gold SQL 可执行」的题（确定性抽样）。"""
    out: list[dict] = []
    for q in questions:
        if len(out) >= limit:
            break
        res = run_gold_on(db_id, q["gold_sql"])
        if res is not None and res.get("error") is None:
            item = dict(q)
            item["gold_sql_normalized"] = q["gold_sql"]  # BIRD 无需规范化，原样透传
            out.append(item)
    return out


def main(per: int = 10, dbs: list[str] | None = None) -> list[dict]:
    dbs = dbs or list(config.SELECTED_BIRD_DBS)
    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else []
    done = {r["db"] for r in results if r.get("questions")}
    for db in dbs:
        if db in done:
            print(f"[run_eval_bird] 跳过已完成 {db}", flush=True)
            continue
        excel = EXCEL_DIR / f"{db}.xlsx"
        entry: dict = {"db": db}
        if not excel.exists():
            entry["error"] = f"excel 缺失: {excel}"
        else:
            ok, info = api_client.ingest_upload(
                excel, run_eval._safe_name(db), timeout=INGEST_TIMEOUT)
            if not ok:
                entry.update({"ok": False, "ingest_failed": True, "info": info})
            else:
                dataset_id = info.get("dataset_id") if isinstance(info, dict) else None
                qf = SUBSET_DIR / db / "questions.json"
                qs = json.loads(qf.read_text(encoding="utf-8")) if qf.exists() else []
                items = [run_eval._ask_entry(q, dataset_id)
                        for q in sample_questions_bird(db, qs, per)]
                entry.update({"ok": True, "dataset_id": dataset_id,
                            "info": info, "questions": items})
        for i, old in enumerate(results):
            if old.get("db") == db:
                results[i] = entry
                break
        else:
            results.append(entry)
        RESULTS.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                          encoding="utf-8")
        print(f"[run_eval_bird] {db}: {'ok' if entry.get('ok') else '失败'} "
              f"题数={len(entry.get('questions', []))}", flush=True)
    return results


if __name__ == "__main__":
    per = int(sys.argv[sys.argv.index("--per") + 1]) if "--per" in sys.argv else 10
    dbs_arg = None
    if "--dbs" in sys.argv:
        i = sys.argv.index("--dbs") + 1
        dbs_arg = []
        for a in sys.argv[i:]:
            if a.startswith("--"):
                break
            dbs_arg.append(a)
    main(per, dbs_arg)
