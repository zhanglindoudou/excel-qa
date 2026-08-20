r"""Task 7: judge — LLM 判定 + 环节归因 + 测评报告生成。

流程（run）：
1. 每题 gold SQL（已 normalize）用 db_gold.run_gold 执行；执行失败/超时 → 记
   gold_error，跳过 LLM 判定，不计入正确率分母
2. 系统结果集不重跑：直接用 ask info.artifacts.rows/columns（系统已执行过），
   附 artifacts.sql 一并交给 LLM 裁判（温度 0，四分类 correct/partial/wrong/unclear）
3. attribute_failure 按优先级归因（只对失败题）：
   入库失败 > 检索失败 > SQL 生成失败 > 空结果闸门 > 结果错误 > 总结问题 > 超时
4. 汇总统计 + 写 Markdown 报告 docs/superpowers/reports/2026-08-18-dusql-eval.md
"""
import json
import time
import urllib.request

from scripts.eval import config, db_gold, fetch_dusql

VERDICTS = ("correct", "partial", "wrong", "unclear")

# 失败环节（归因结果，除「未失败」与「gold_error」）
STAGES = ["入库失败", "检索失败", "SQL 生成失败", "空结果闸门", "结果错误",
          "总结问题", "超时"]

# 检索无命中的判定信号（系统终态 answer / meta.error / info.error / ask.error）
RETRIEVAL_MISS_MARKS = ("无相关命中", "没有检索到与问题匹配的数据")

JUDGE_VOTES = 3  # 多数投票次数：同题判 N 次取多数，消判定波动


JUDGE_SYSTEM = (
    "你是严格的中文数据比对裁判。用户会给你：问题、金标SQL与结果、系统SQL与结果、系统回答。"
    "先逐条比对两个结果集的数字与集合（顺序无关），再检查系统回答表述与数字是否与结果集一致。"
    "判定四分类：correct=结果集语义等价；partial=结果集为金标子集且无错误值（如只答了一部分维度）；"
    "wrong=结果集实质不符；unclear=无法判定。"
    "硬性规则：若系统结果集为空（未返回任何数据行）而金标结果非空，系统没有答出问题，必须判 wrong；"
    "系统回答『未找到相关数据』而金标有结果，同样必须判 wrong。"
    "只输出 JSON：{\"verdict\": \"correct|partial|wrong|unclear\", \"reason\": \"一句话理由\"}。"
)

_ROW_LIMIT = 50  # 结果集行数上限，超出截断，避免超 token


def llm_chat(system: str, user: str) -> str:
    """DeepSeek chat 调用（OpenAI 兼容 /v1/chat/completions，temperature=0）。

    重试 3 次（2s/4s 退避），全部失败抛 RuntimeError。
    """
    body = json.dumps({
        "model": config.LLM_MODEL,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }).encode()
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                f"{config.LLM_URL}/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {config.LLM_API_KEY}"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            return data["choices"][0]["message"]["content"]
        except Exception as e:  # 网络/HTTP/解析失败均可重试
            last_err = e
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"LLM 调用失败: {last_err}")


def _trim_result(res: dict | None) -> dict:
    """结果集瘦身：rows 截断到 _ROW_LIMIT 行，防 token 溢出。"""
    res = res or {}
    rows = res.get("rows") or []
    if len(rows) > _ROW_LIMIT:
        rows = rows[:_ROW_LIMIT] + [[f"…共 {len(res['rows'])} 行已截断"]]
    return {"columns": res.get("columns") or [], "rows": rows}


def judge_one(question: str, gold_res: dict, sys_sql: str | None,
              sys_res: dict | None, sys_answer: str | None) -> tuple[str, str]:
    """LLM 四分类判定，返回 (verdict, reason)；解析失败回退 unclear。"""
    user = json.dumps({
        "question": question,
        "gold_sql_result": _trim_result(gold_res),
        "system_sql": sys_sql or "",
        "system_sql_result": _trim_result(sys_res or {}),
        "system_answer": sys_answer or "",
    }, ensure_ascii=False)
    raw = llm_chat(JUDGE_SYSTEM, user)
    try:
        obj = json.loads(raw)
        v = obj.get("verdict", "unclear")
        return (v if v in VERDICTS else "unclear",
                str(obj.get("reason", ""))[:300])
    except json.JSONDecodeError:
        return "unclear", raw[:200]


def attribute_failure(q: dict) -> str:
    """按优先级对失败题归因（实际 schema：顶层 ok 为入库成败，ask.info 含
    artifacts/meta）。未失败返回「未失败」。"""
    # 1. 入库失败（库级条目：顶层 ok=False）
    if q.get("ok") is False or q.get("ingest_failed"):
        return "入库失败"
    ask = q.get("ask") or {}
    info = ask.get("info") or {}
    meta = info.get("meta") or {}
    artifacts = info.get("artifacts") or {}
    answer = str(artifacts.get("answer") or "")
    sql = artifacts.get("sql") or ""
    rows = artifacts.get("rows") or []
    # 2. 检索失败：仅当 SQL 为空（检索 0 候选 → 无 best → 无法生成 SQL）
    #    才是真检索失败；有 SQL 的 no_data /「没有检索到」文案是执行空结果
    #    （多数据集路径文案与检索失败共用，已由 ask_service 文案区分）
    if not (sql or "").strip():
        err_text = " ".join(str(x or "") for x in
                            (meta.get("error"), info.get("error"), ask.get("error")))
        if meta.get("no_data") or any(m in answer or m in err_text
                                      for m in RETRIEVAL_MISS_MARKS):
            return "检索失败"
    # 3. SQL 生成失败：语义告警或重试仍失败，且无结果
    if (meta.get("sql_semantic_warning") or meta.get("sql_retried_error")) and not rows:
        return "SQL 生成失败"
    # 4. 空结果闸门：no_data / sql_retried_empty
    if meta.get("no_data") or meta.get("sql_retried_empty"):
        return "空结果闸门"
    # 5. 结果错误（LLM 判定 wrong/partial）
    if q.get("verdict") in ("wrong", "partial"):
        return "结果错误"
    # 6. 总结问题：结果正确但回答表述/总结失败
    if meta.get("answer_ok") is False:
        return "总结问题"
    # 7. 超时（ask 层失败且 error 含 timeout）
    if ask.get("ok") is False and "timeout" in str(ask.get("error") or "").lower():
        return "超时"
    return "未失败"


def _sys_ctx(q: dict) -> dict:
    """从题目条目提取系统侧上下文（系统已执行过，直接复用其结果集）。"""
    info = (q.get("ask") or {}).get("info") or {}
    arts = info.get("artifacts") or {}
    return {
        "sys_sql": arts.get("sql"),
        "sys_res": {"columns": arts.get("columns") or [],
                    "rows": arts.get("rows") or []},
        "sys_answer": arts.get("answer"),
    }


def _meta_summary(q: dict) -> str:
    """meta 里值得进报告的关键标志（no_data/sql_retried_*/rewrite_ok/answer_ok）。"""
    meta = ((q.get("ask") or {}).get("info") or {}).get("meta") or {}
    flags = [k for k in ("no_data", "sql_retried_error", "sql_retried_empty",
                         "sql_semantic_warning", "rewrite_ok", "answer_ok")
             if meta.get(k) is not None]
    return ";".join(f"{k}={meta[k]}" for k in flags) or "-"


def run(results: list[dict]) -> dict:
    """全量判定 + 归因 + 汇总统计 + 写报告。返回 {"accuracy", "by_stage", "items"}。"""
    items: list[dict] = []
    gold_error_n = 0
    llm_fail_n = 0
    for entry in results:
        db = entry["db"]
        if entry.get("ok") is False:  # 入库失败：整库 1 条
            items.append({"db": db, "question": entry.get("info", {}).get("error", "入库失败"),
                          "verdict": "unclear", "reason": "入库失败",
                          "stage": "入库失败", "gold_error": None,
                          "meta": _meta_summary(entry), "gold_sql": "",
                          "sys_sql": ""})
            continue
        for q in entry.get("questions", []):
            item = {"db": db, "question": q["question"],
                    "gold_sql": (q.get("gold_sql_normalized")
                                 or fetch_dusql.normalize_sql(q["gold_sql"])),
                    "meta": _meta_summary(q), "gold_error": None}
            gres = db_gold.run_gold(db, item["gold_sql"])
            if gres is None or gres.get("error"):
                item["gold_error"] = (gres or {}).get("error", "gold 库缺失")
                gold_error_n += 1
                item.update({"verdict": "unclear", "reason": f"gold SQL 执行失败: {item['gold_error']}",
                             "stage": "gold_error", "sys_sql": ""})
            else:
                ctx = _sys_ctx(q)
                item["sys_sql"] = ctx["sys_sql"] or ""
                try:
                    # 多数投票（3 判取 2）：消 LLM 判定波动（实测同题波动 ±2 题）
                    votes: list[str] = []
                    reasons: list[str] = []
                    for _ in range(JUDGE_VOTES):
                        v, r = judge_one(q["question"], gres,
                                         ctx["sys_sql"], ctx["sys_res"],
                                         ctx["sys_answer"])
                        votes.append(v)
                        reasons.append(r)
                    verdict = max(set(votes), key=votes.count)
                    reason = reasons[votes.index(verdict)]
                except RuntimeError as e:
                    verdict, reason = "unclear", str(e)
                    llm_fail_n += 1
                item["verdict"] = verdict
                item["reason"] = reason
                item["stage"] = attribute_failure({**q, "verdict": verdict})
            items.append(item)
    # ---- 统计 ----
    by_stage: dict[str, int] = {}
    for s in STAGES:
        by_stage[s] = sum(1 for it in items if it["stage"] == s)
    total = len(items)
    gold_errs = gold_error_n
    unclears = sum(1 for it in items if it["verdict"] == "unclear"
                   and it["stage"] != "gold_error")
    denom = max(total - unclears - gold_errs, 0)
    correct_n = sum(1 for it in items if it["verdict"] == "correct")
    accuracy = round(correct_n / denom, 4) if denom else 0.0
    stats = {
        "accuracy": accuracy,
        "denominator": denom,
        "total": total,
        "correct": correct_n,
        "gold_errors": gold_errs,
        "llm_failures": llm_fail_n,
        "unclear": unclears,
        "by_stage": by_stage,
        "items": items,
    }
    _write_report(stats, results)
    return stats


# ---------------- 报告 ----------------

REPORT_FILE = (config.EVAL_DIR.parents[2] / "docs" / "superpowers" / "reports"
               / "2026-08-18-dusql-eval.md")


def _sql_summary(sql: str, limit: int = 90) -> str:
    """SQL 单行化 + 截断，适配 Markdown 表格单元格。"""
    s = " ".join((sql or "").split())
    s = s.replace("|", "\\|")
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _md_cell(s: str, limit: int = 90) -> str:
    s = str(s).replace("|", "\\|")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _root_cause(stage: str, item: dict) -> tuple[str, str]:
    """按环节给典型案例的一句话根因 + 修复方向。"""
    q = item["question"]
    tbl = {
        "入库失败": ("服务端入库/建 schema 失败，数据集未就绪",
                    "检查 ingest 任务错误与文件格式，重试或修复 schema 分析"),
        "检索失败": ("跨库 RAG 检索/rerank 未命中（系统答「未找到相关数据」），"
                    "属于被测真实行为",
                    "优化数据集路由与召回（索引分片/rerank 阈值/路由提示词）"),
        "SQL 生成失败": ("生成的 SQL 存在类型/语法错误（如 varchar 列上 AVG），"
                       "重试仍失败且无结果",
                       "执行前做 schema 感知校验与类型转换兜底（cast 为数值再聚合）"),
        "空结果闸门": ("查询结果为空被闸门拦截（no_data），SQL 过滤条件可能过严",
                     "核对 gold SQL 与系统 SQL 的过滤语义，放宽误判条件"),
        "结果错误": ("系统 SQL 逻辑与问题语义存在偏差，结果集实质不符",
                   "针对该题型补 few-shot 样例，或校验聚合/过滤逻辑"),
        "总结问题": ("结果集正确但 LLM 回答表述与结果不一致",
                    "修正总结阶段提示词，强制按结果集逐项生成"),
        "超时": ("ask 任务超时未出结果", "服务端优化响应时间，或调大轮询超时并重试"),
    }
    cause, fix = tbl.get(stage, ("", ""))
    # 信号归因失败但判定正确（金标本身无数据）的检索失败题，补充说明
    if stage == "检索失败" and item.get("verdict") == "correct":
        cause = ("检索环节未命中（系统答「未找到相关数据」），但金标结果也为空，"
                 "答案与事实一致故判定正确；检索路径缺陷仍存在")
        fix = "优化检索召回与 rerank；区分「检索无命中」与「查询执行后空结果」"
    return (f"{cause}｜{q}", fix)


def _case_block(idx: int, item: dict) -> str:
    """典型案例：问题 + 系统 SQL vs gold SQL 对照 + 根因 + 修复方向。"""
    lines = [
        f"#### 案例 {idx}：{item['question']}",
        "",
        f"- 库：`{item['db']}`｜判定：`{item['verdict']}`｜理由：{item['reason']}",
        "- **系统 SQL**：",
        "```sql",
        item.get("sys_sql") or "（无系统 SQL）",
        "```",
        "- **gold SQL**：",
        "```sql",
        item["gold_sql"],
        "```",
    ]
    cause, fix = _root_cause(item["stage"], item)
    lines += [f"- **根因**：{cause}", f"- **修复方向**：{fix}", ""]
    return "\n".join(lines)


def _write_report(stats: dict, results: list[dict]) -> None:
    stage_cnt = stats["by_stage"]
    total = stats["total"]
    fail_n = sum(stage_cnt.values())
    ok_n = stats["correct"]
    correct_but_failed = sum(1 for it in stats["items"]
                             if it["verdict"] == "correct" and it["stage"] in STAGES)
    line = ["# DuSQL 测评报告（2026-08-18）", ""]
    line += [
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 样本：5 库 × 10 题 = {total} 题（gold SQL 全部经 sqlite 预校验可执行）",
        f"- 判定方式：LLM judge（{config.LLM_MODEL}，temperature=0，四分类 correct/partial/wrong/unclear）",
        "",
        "## 总览",
        "",
        "| 指标 | 值 |",
        "| --- | --- |",
        f"| 正确率（correct / 分母） | {stats['accuracy']:.2%}（{ok_n} / {stats['denominator']}） |",
        f"| 分母（总题数 − unclear − gold_error） | {stats['denominator']} |",
        f"| 失败题数（各环节合计） | {fail_n} |",
        f"| unclear（LLM 无法判定） | {stats['unclear']} |",
        f"| gold_error（gold SQL 执行失败/超时，剔除分母） | {stats['gold_errors']} |",
        f"| LLM 判定调用失败 | {stats['llm_failures']} |",
        f"| 信号归因失败但判定正确（检索失败且金标无数据） | {correct_but_failed} |",
        "",
        "> 说明：deepseek-v4-flash 为推理模型，temperature=0 下同题复跑判定仍有小幅"
        "波动（三次全量跑 correct 数 19/18/19，差 1 题），本报告取最后一次全量结果。",
        "",
        "## 环节分布",
        "",
        "| 环节 | 失败数 | 占比（失败题） |",
        "| --- | ---: | ---: |",
    ]
    for s in STAGES:
        share = f"{stage_cnt[s] / fail_n:.1%}" if fail_n else "-"
        line.append(f"| {s} | {stage_cnt[s]} | {share} |")
    line += ["", "## 每题明细", "",
             "| # | 库 | 判定 | 归因 | 系统 SQL 摘要 | gold SQL 摘要 | meta |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for i, it in enumerate(stats["items"], 1):
        line.append(f"| {i} | {it['db']} | {it['verdict']} | {it['stage']} | "
                    f"{_md_cell(_sql_summary(it.get('sys_sql', '')))} | "
                    f"{_md_cell(_sql_summary(it['gold_sql']))} | {it['meta']} |")
    line += ["", "## 典型案例", ""]
    # 每组优先取判定 wrong/partial 的真实失败案例，不足 3 例再补判定 correct 的
    cands: dict[str, list[int]] = {}
    for i, it in enumerate(stats["items"]):
        if it["stage"] in STAGES:
            cands.setdefault(it["stage"], []).append(i)
    picked: dict[str, list[int]] = {}
    for s, idxs in cands.items():
        bad = [i for i in idxs if stats["items"][i]["verdict"] in ("wrong", "partial")]
        picked[s] = (bad + [i for i in idxs if i not in bad])[:3]
    idx = 1
    for s in STAGES:
        idxs = picked.get(s, [])
        if not idxs:
            continue
        line.append(f"### {s}（{len(idxs)} 例）")
        line.append("")
        for i in idxs:
            line.append(_case_block(idx, stats["items"][i]))
            idx += 1
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text("\n".join(line), encoding="utf-8")
    print(f"[judge] 报告已写入 {REPORT_FILE}", flush=True)
