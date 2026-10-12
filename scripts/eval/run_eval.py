r"""Task 6: 编排 — 5 库 Excel 入库（真实系统 API）→ 抽样跑题 → 汇总 eval_results.json。

流程（main）：
1. 每库：api_client.ingest_upload(excel, 数据集名)；数据集名 = _safe_name(db)
   （清洗非法字符，满足 ^[\w一-鿿-]+$）
2. 入库成功后读 questions.json，sample_questions() 抽 ~10 道 gold SQL
   可执行的题（本地 sqlite 校验），逐题 api_client.ask_question。路由模式由
   config.ROUTING_MODE 控制：默认 **locked**（带 dataset_id 直连目标库，消除
   跨库 RAG 抖动，得到可归因于 SQL 层改动的干净 A/B）；设 EVAL_ROUTING=routed
   则不带 dataset，走完整跨库检索路径测端到端路由质量。入库失败记 ingest_failed 不跑题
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


def _ask_entry(q: dict, dataset_id: str | None = None) -> dict:
    """问一题：ask 结果按 {ok, info, error} 结构记录。

    路由模式由 config.ROUTING_MODE 决定（见 config.py）：
    - locked：带 dataset_id 直连目标库，消除跨库 RAG 抖动，得到干净可归因的 A/B；
    - routed：不带 dataset，走完整跨库检索路径，测端到端路由质量。
    locked 模式下若拿不到 dataset_id，回退 routed（不静默丢锁定意图）。
    """
    ds = dataset_id if config.ROUTING_MODE == "locked" else None
    aok, ainfo = api_client.ask_question(q["question"], dataset=ds)
    err = None if aok else (ainfo or {}).get("error")
    return {"question": q["question"], "gold_sql": q["gold_sql"],
            "gold_sql_normalized": q.get("gold_sql_normalized"),
            "ask": {"ok": aok, "info": ainfo, "error": err}}


def _run_one(db: str, excel: Path) -> dict:
    ok, info = api_client.ingest_upload(excel, _safe_name(db), timeout=INGEST_TIMEOUT)
    if not ok:
        return {"ok": False, "ingest_failed": True, "info": info}
    # dataset_id：locked 模式下用于跑题直连该库；routed 模式下仅作元数据记录
    dataset_id = info.get("dataset_id") if isinstance(info, dict) else None
    qf = config.EVAL_DIR / "subset" / db / "questions.json"
    if not qf.exists():
        return {"ok": True, "dataset_id": dataset_id, "info": info,
                "questions": [], "error": "questions.json 缺失"}
    qs = json.loads(qf.read_text(encoding="utf-8"))
    items = [_ask_entry(q, dataset_id) for q in sample_questions(db, qs)]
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


def ask_existing(db_dataset_ids: dict[str, str], out_path: Path | None = None) -> list[dict]:
    """锁定直连重问：复用已入库的 dataset（不重新入库），逐题走 locked 直连。

    用途：SQL 语义层改动后的**廉价干净 A/B**——免去每次 15 分钟重入库，直接对
    现有库带 dataset_id 重问全部抽样题，消除跨库路由抖动，结果可归因于代码改动。

    Args:
        db_dataset_ids: {库名: dataset_id}，来自当前活着的 asset_datasets。
        out_path: 结果写盘路径，默认 EVAL_DIR/eval_results.json。
    Returns: 与 main() 同构的 results 列表。
    """
    out_path = out_path or (config.EVAL_DIR / "eval_results.json")
    results = []
    for db in config.SELECTED_DBS:
        dsid = db_dataset_ids.get(db)
        qf = config.EVAL_DIR / "subset" / db / "questions.json"
        entry = {"db": db, "dataset_id": dsid}
        if not dsid:
            entry["ok"] = False
            entry["error"] = "缺 dataset_id（该库未入库）"
        elif not qf.exists():
            entry["ok"] = True
            entry["questions"] = []
            entry["error"] = "questions.json 缺失"
        else:
            qs = json.loads(qf.read_text(encoding="utf-8"))
            items = [_ask_entry(q, dsid) for q in sample_questions(db, qs)]
            entry["ok"] = True
            entry["questions"] = items
        results.append(entry)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1),
                            encoding="utf-8")
        print(f"[ask_existing] {db}: 题数={len(entry.get('questions', []))}", flush=True)
    return results


if __name__ == "__main__":
    results = main()
    print(json.dumps(results, ensure_ascii=False, indent=1)[:2000])
    ok_n = sum(1 for r in results if r.get("ok"))
    q_n = sum(len(r.get("questions", [])) for r in results)
    print(f"SUMMARY 库数={len(results)} 入库成功={ok_n} 题数={q_n}")
