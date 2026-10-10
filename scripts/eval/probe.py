r"""单题探针工具：入库一次 + 逐题独立计时问答，替代整库重跑。

用法（都在仓库根目录）：
  PY=/data/tianjin/searchapi/y/bin/python3
  export EVAL_BASE_URL=http://172.20.0.7:8000

  # 1) 一次性把 5 个 Excel 全部入库（已入库的走服务端去重，秒过）
  $PY -m scripts.eval.probe ingest

  # 2) 单题探针：不带 dataset，走完整 RAG 链路，打印耗时/SQL/答案/meta
  $PY -m scripts.eval.probe ask "出场次数不到40场且年龄不到25岁的篮球运动员是谁"

  # 2b) 指定库直连（跳过跨库路由，排障更干净）
  $PY -m scripts.eval.probe ask "..." --db 运动员比赛记录

  # 3) 同一题连打 N 次看稳定性（默认 3 次），每次独立计时
  $PY -m scripts.eval.probe repeat "问题" --n 3 [--db 库名]

  # 4) 某库抽样的 ~10 道 gold 可执行题全测一遍（只问不判分，快）
  $PY -m scripts.eval.probe sweep 运动员比赛记录
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from pathlib import Path

from scripts.eval import api_client, config, db_gold, fetch_dusql

EXCEL_DIR = config.EVAL_DIR / "excel"


def _safe_name(db: str) -> str:
    return db


# ---------------------------------------------------------------- ingest once
def cmd_ingest() -> int:
    print(f"[probe] base={config.BASE_URL}")
    for db in config.SELECTED_DBS:
        xlsx = EXCEL_DIR / f"{db}.xlsx"
        if not xlsx.exists():
            print(f"[probe] {db}: excel 缺失 {xlsx}")
            continue
        t0 = time.monotonic()
        ok, info = api_client.ingest_upload(xlsx, _safe_name(db), timeout=1800)
        dt = time.monotonic() - t0
        dsid = (info or {}).get("dataset_id")
        dedup = (info or {}).get("dedup")
        tag = "去重命中" if dedup else ("成功" if ok else "失败")
        print(f"[probe] {db}: {tag} {dt:.1f}s dataset_id={dsid}"
              + ("" if ok else f" err={str(info)[:160]}"))
    return 0


# ------------------------------------------------------------------ helpers
def sample_questions(db: str, limit: int = 10) -> list[dict]:
    """按原顺序筛出 gold SQL 可执行的题，取前 limit 条（确定性）。"""
    qf = config.EVAL_DIR / "subset" / db / "questions.json"
    qs = json.loads(qf.read_text(encoding="utf-8"))
    out: list[dict] = []
    for q in qs:
        if len(out) >= limit:
            break
        norm = fetch_dusql.normalize_sql(q["gold_sql"])
        res = db_gold.run_gold(db, norm)
        if res is not None and res.get("error") is None:
            item = dict(q)
            item["gold_sql_normalized"] = norm
            out.append(item)
    return out


def _db_to_dataset_id(db: str) -> str | None:
    try:
        from scripts.eval.api_client import _get
        rows = _get(f"{config.BASE_URL}/api/datasets")
        for r in rows:
            if r.get("name") == db:
                return r.get("dataset_id")
    except Exception as exc:
        print(f"[probe] 查 dataset_id 失败: {exc}")
    return None


def one_ask(question: str, db: str | None = None) -> dict:
    dataset = _db_to_dataset_id(db) if db else None
    t0 = time.monotonic()
    ok, info = api_client.ask_question(question, dataset=dataset)
    dt = time.monotonic() - t0
    art = (info or {}).get("artifacts", {}) or {}
    meta = (info or {}).get("meta", {}) or {}
    return {
        "question": question,
        "db": db,
        "seconds": round(dt, 1),
        "ok": ok,
        "answer": art.get("answer"),
        "sql": art.get("sql"),
        "row_count": len(art.get("rows") or []),
        "difficulty": art.get("sql_candidate_difficulty"),
        "candidates": meta.get("sql_candidates"),
        "groups": meta.get("sql_groups"),
        "judge": meta.get("sql_judge"),
        "no_data": meta.get("no_data"),
        "retried_error": meta.get("sql_retried_error"),
        "retried_empty": meta.get("sql_retried_empty"),
    }


def show(r: dict) -> None:
    bad = (not r["ok"]) or (r.get("no_data")) or \
          ((r.get("answer") or "").startswith("未找到"))
    print("=" * 78)
    print(f"[{'FAIL' if bad else 'PASS'}] {r['seconds']}s  db={r['db'] or '自动路由'}")
    print(f"Q: {r['question']}")
    print(f"A: {(r.get('answer') or '')[:200]}")
    print(f"SQL: {(r.get('sql') or '').replace(chr(10), ' ')[:300]}")
    print(f"rows={r['row_count']} diff={r['difficulty']} cand={r['candidates']}"
          f" groups={r['groups']} judge={r['judge']}"
          f" no_data={r['no_data']} retry_err={r['retried_error']}"
          f" retry_empty={r['retried_empty']}")


# ------------------------------------------------------------------- commands
def cmd_ask(question: str, db: str | None) -> int:
    show(one_ask(question, db))
    return 0


def cmd_repeat(question: str, db: str | None, n: int) -> int:
    results = [one_ask(question, db) for _ in range(n)]
    for i, r in enumerate(results, 1):
        print(f"\n----- 第 {i}/{n} 次 -----")
        show(r)
    bad = sum(1 for r in results
              if (not r["ok"]) or r.get("no_data")
              or (r.get("answer") or "").startswith("未找到"))
    avg = sum(r["seconds"] for r in results) / max(len(results), 1)
    print(f"\n[repeat] 共 {n} 次：失败 {bad} 次，平均 {avg:.1f}s")
    return 0


def cmd_sweep(db: str) -> int:
    qs = sample_questions(db)
    print(f"[probe] sweep {db}: {len(qs)} 题")
    fails = 0
    for q in qs:
        r = one_ask(q["question"], db)
        bad = (not r["ok"]) or r.get("no_data") \
            or (r.get("answer") or "").startswith("未找到")
        fails += bad
        print(f"[{'FAIL' if bad else 'PASS'}] {r['seconds']:>5}s | "
              f"{q['question'][:46]}")
    print(f"\n[sweep] {db}: {len(qs)} 题，明显失败 {fails} 题")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.eval.probe")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ingest", help="一次性入库全部 5 库")

    p = sub.add_parser("ask", help="单题探针")
    p.add_argument("question")
    p.add_argument("--db", default=None)

    p = sub.add_parser("repeat", help="同题连打 N 次看稳定性")
    p.add_argument("question")
    p.add_argument("--db", default=None)
    p.add_argument("--n", type=int, default=3)

    p = sub.add_parser("sweep", help="某库抽样题全测（只问不判分）")
    p.add_argument("db")

    a = ap.parse_args(argv)
    if a.cmd == "ingest":
        return cmd_ingest()
    if a.cmd == "ask":
        return cmd_ask(a.question, a.db)
    if a.cmd == "repeat":
        return cmd_repeat(a.question, a.db, a.n)
    if a.cmd == "sweep":
        return cmd_sweep(a.db)
    return 2


if __name__ == "__main__":
    sys.exit(main())
