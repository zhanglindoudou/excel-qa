import json

import scripts.eval.db_gold as db_gold
import scripts.eval.fetch_dusql as fetch_dusql
from scripts.eval import api_client, config, run_eval


def _make_dir(data_dir, db, questions):
    (data_dir / "excel").mkdir(parents=True, exist_ok=True)
    (data_dir / "subset" / db).mkdir(parents=True, exist_ok=True)
    (data_dir / "excel" / f"{db}.xlsx").write_bytes(b"xlsx-bytes")
    (data_dir / "subset" / db / "questions.json").write_text(
        json.dumps(questions), encoding="utf-8")


def test_safe_name():
    assert run_eval._safe_name("各学校假期") == "各学校假期"
    assert run_eval._safe_name("a b(c)/d") == "a_b_c__d"
    assert run_eval._safe_name("库（）名") == "库__名"
    assert run_eval._safe_name("") == "dataset"


def test_sample_questions_filters_and_truncates(monkeypatch):
    """抽样只含可执行题、截断到 limit、保持原顺序、提前停止扫描。"""
    calls = []

    def fake_run_gold(db, sql):
        calls.append(sql)
        if "GOOD" in sql:
            return {"columns": ["x"], "rows": [[1]], "error": None}
        return {"columns": [], "rows": [], "error": "syntax error"}

    monkeypatch.setattr(db_gold, "run_gold", fake_run_gold)
    qs = [
        {"question": "q1", "gold_sql": "SELECT 1 GOOD"},
        {"question": "q2", "gold_sql": "SELECT BAD"},
        {"question": "q3", "gold_sql": "SELECT 2 GOOD"},
        {"question": "q4", "gold_sql": "SELECT 3 GOOD"},
    ]
    sampled = run_eval.sample_questions("测试库", qs, limit=2)
    assert [s["question"] for s in sampled] == ["q1", "q3"]          # 顺序保持、截断
    assert all("gold_sql_normalized" in s for s in sampled)
    assert sampled[0]["gold_sql_normalized"] == "SELECT 1 GOOD"       # normalize 后 SQL
    assert calls == ["SELECT 1 GOOD", "SELECT BAD", "SELECT 2 GOOD"]  # q4 未扫描（提前停止）


def test_sample_questions_missing_gold_db(monkeypatch):
    """run_gold 返回 None（gold 库缺失）→ 视为不可执行，跳过。"""
    monkeypatch.setattr(db_gold, "run_gold", lambda db, sql: None)
    qs = [{"question": "q1", "gold_sql": "SELECT 1"}]
    assert run_eval.sample_questions("测试库", qs) == []


def test_sample_questions_take_all_when_short(monkeypatch):
    """可执行题不足 limit 时取全部，不硬凑。"""
    monkeypatch.setattr(db_gold, "run_gold",
                        lambda db, sql: {"error": None, "rows": []})
    qs = [{"question": f"q{i}", "gold_sql": f"SELECT {i}"} for i in range(3)]
    sampled = run_eval.sample_questions("测试库", qs, limit=10)
    assert len(sampled) == 3
    assert all(s["gold_sql_normalized"] for s in sampled)


def test_sample_questions_real_gold(tmp_path, monkeypatch):
    """真实 gold sqlite：小 CSV 建库，抽样只含可执行题（含 normalize 链路）。"""
    gold_dir = tmp_path / "gold"
    monkeypatch.setattr(db_gold, "GOLD_DIR", gold_dir)
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "t.csv").write_text("a\n1\n2\n3\n", encoding="utf-8-sig")
    db_gold.build_sqlite("测试库", tdir, gold_dir / "测试库.db")
    qs = [
        {"question": "q1", "gold_sql": "SELECT COUNT(*) FROM t"},
        {"question": "q2", "gold_sql": "SELECT * FROM missing_table"},
        {"question": "q3", "gold_sql": "SELECT SUM(a) FROM t"},
    ]
    sampled = run_eval.sample_questions("测试库", qs, limit=2)
    assert [s["question"] for s in sampled] == ["q1", "q3"]  # q2 不可执行被剔除
    assert sampled[0]["gold_sql_normalized"] == "SELECT COUNT(*) FROM t"


def test_main_flow_and_resume(tmp_path, monkeypatch):
    """main()：入库→抽样→跑题→写盘；续跑跳过已跑完库（不重复入库/跑题）。"""
    data_dir = tmp_path / "data"
    _make_dir(data_dir, "库甲", [{"question": "甲1", "gold_sql": "SELECT 1"}])
    _make_dir(data_dir, "库乙", [{"question": "乙1", "gold_sql": "SELECT 1"}])
    monkeypatch.setattr(config, "EVAL_DIR", data_dir)
    monkeypatch.setattr(run_eval.config, "SELECTED_DBS", ["库甲", "库乙"])
    # 抽样本地校验用假 run_gold，不依赖真实 gold 库
    monkeypatch.setattr(db_gold, "run_gold",
                        lambda db, sql: {"error": None, "rows": []})
    calls = {"ingest": 0, "ask": 0, "datasets": []}

    def fake_ingest(excel, name, timeout=0):
        calls["ingest"] += 1
        return True, {"dataset_id": f"did-{name}", "meta": {}}

    def fake_ask(query, dataset=None):
        # 默认 ROUTING_MODE=locked：跑题带 dataset_id 直连，记录之
        calls["ask"] += 1
        calls["datasets"].append(dataset)
        return True, {"artifacts": {"answer": "1"}, "meta": {}}

    monkeypatch.setattr(api_client, "ingest_upload", fake_ingest)
    monkeypatch.setattr(api_client, "ask_question", fake_ask)
    monkeypatch.setattr(run_eval.config, "ROUTING_MODE", "locked")

    results = run_eval.main()
    assert len(results) == 2
    assert results[0]["ok"] is True and results[1]["ok"] is True
    q0 = results[0]["questions"][0]
    assert q0["ask"] == {"ok": True, "info": {"artifacts": {"answer": "1"}, "meta": {}},
                         "error": None}
    assert q0["gold_sql_normalized"] == "SELECT 1"
    assert calls == {"ingest": 2, "ask": 2, "datasets": ["did-库甲", "did-库乙"]}
    assert results[0]["dataset_id"] == "did-库甲"  # dataset_id 仅作元数据记录

    # 断点续跑：questions 非空 → 整库跳过
    run_eval.main()
    assert calls == {"ingest": 2, "ask": 2, "datasets": ["did-库甲", "did-库乙"]}
    assert json.loads((data_dir / "eval_results.json").read_text(encoding="utf-8")) == results


def test_ask_entry_locked_passes_dataset(monkeypatch):
    """locked 模式：_ask_entry 把 dataset_id 透传给 ask_question（消路由噪声）。"""
    seen = {}

    def fake_ask(query, dataset=None):
        seen["query"], seen["dataset"] = query, dataset
        return True, {"artifacts": {"sql": "SELECT 1"}}

    monkeypatch.setattr(api_client, "ask_question", fake_ask)
    monkeypatch.setattr(run_eval.config, "ROUTING_MODE", "locked")
    R = run_eval._ask_entry({"question": "Q", "gold_sql": "g"}, "DS42")
    assert seen["dataset"] == "DS42"
    assert R["ask"]["ok"] is True


def test_ask_entry_routed_no_dataset(monkeypatch):
    """routed 模式：_ask_entry 不带 dataset，走完整跨库检索。"""
    seen = {}

    def fake_ask(query, dataset=None):
        seen["dataset"] = dataset
        return True, {"artifacts": {"sql": "SELECT 1"}}

    monkeypatch.setattr(api_client, "ask_question", fake_ask)
    monkeypatch.setattr(run_eval.config, "ROUTING_MODE", "routed")
    run_eval._ask_entry({"question": "Q", "gold_sql": "g"}, "DS42")
    assert seen["dataset"] is None


def test_ask_entry_locked_missing_id_falls_back(monkeypatch):
    """locked 但无 dataset_id：回退不带 dataset（不崩、不静默假装锁定成功）。"""
    seen = {}

    def fake_ask(query, dataset=None):
        seen["dataset"] = dataset
        return True, {"artifacts": {"sql": "SELECT 1"}}

    monkeypatch.setattr(api_client, "ask_question", fake_ask)
    monkeypatch.setattr(run_eval.config, "ROUTING_MODE", "locked")
    run_eval._ask_entry({"question": "Q", "gold_sql": "g"}, None)
    assert seen["dataset"] is None



def test_main_ingest_failed_retryable(tmp_path, monkeypatch):
    """入库失败 → ingest_failed 记录、不跑题；续跑会重试（可恢复）。"""
    data_dir = tmp_path / "data"
    _make_dir(data_dir, "库甲", [{"question": "甲1", "gold_sql": "SELECT 1"}])
    monkeypatch.setattr(config, "EVAL_DIR", data_dir)
    monkeypatch.setattr(run_eval.config, "SELECTED_DBS", ["库甲"])
    monkeypatch.setattr(api_client, "ingest_upload",
                        lambda excel, name, timeout=0: (False, {"error": "boom"}))
    monkeypatch.setattr(api_client, "ask_question",
                        lambda q: (_ for _ in ()).throw(AssertionError("不应跑题")))

    results = run_eval.main()
    assert results[0]["ok"] is False
    assert results[0]["ingest_failed"] is True
    assert "questions" not in results[0]

    # 入库恢复后重跑同一 main() 即继续（不重复依赖历史）
    def fake_ingest_ok(excel, name, timeout=0):
        return True, {"dataset_id": name}

    monkeypatch.setattr(api_client, "ingest_upload", fake_ingest_ok)
    monkeypatch.setattr(api_client, "ask_question",
                        lambda q, dataset=None: (True, {"artifacts": {"answer": "1"}, "meta": {}}))
    monkeypatch.setattr(db_gold, "run_gold", lambda db, sql: {"error": None, "rows": []})
    results = run_eval.main()
    assert results[0]["ok"] is True and results[0]["questions"][0]["ask"]["ok"] is True
    assert len(results) == 1  # 失败条目被重跑覆盖，不重复累积
