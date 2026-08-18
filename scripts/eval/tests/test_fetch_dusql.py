import json
from pathlib import Path

from scripts.eval import config, fetch_dusql


def test_export_subset_smoke():
    out = config.EVAL_DIR / "subset"
    stats = fetch_dusql.export_subset(config.EVAL_DIR / "dusql", config.SELECTED_DBS, out)
    assert len(stats) == 5                       # 5 个库
    for db, n in stats.items():
        assert n >= 5                            # 每库至少 5 题
        assert (out / db / "questions.json").exists()
        assert len(list((out / db / "tables").glob("*.csv"))) >= 1


def test_selected_dbs_filled():
    # Task 2 回填：5 个库名，且不重复
    assert len(config.SELECTED_DBS) == 5
    assert len(set(config.SELECTED_DBS)) == 5
    assert all(isinstance(db, str) and db for db in config.SELECTED_DBS)


def test_stats_json_matches():
    out = config.EVAL_DIR / "subset"
    stats_f = out / "stats.json"
    assert stats_f.exists()
    stats = json.loads(stats_f.read_text(encoding="utf-8"))
    assert stats["total_questions"] == sum(stats["dbs"].values())
    assert set(stats["dbs"]) == set(config.SELECTED_DBS)


def test_questions_json_schema():
    out = config.EVAL_DIR / "subset"
    for db in config.SELECTED_DBS:
        qs = json.loads((out / db / "questions.json").read_text(encoding="utf-8"))
        assert isinstance(qs, list) and len(qs) >= 5
        for item in qs:
            assert isinstance(item["question"], str) and item["question"]
            assert isinstance(item["gold_sql"], str) and item["gold_sql"]


def test_tables_csv_utf8sig_header():
    out = config.EVAL_DIR / "subset"
    for db in config.SELECTED_DBS:
        for csv_f in (out / db / "tables").glob("*.csv"):
            raw = csv_f.read_bytes()
            assert raw.startswith(b"\xef\xbb\xbf"), "CSV 必须为 utf-8-sig"
            header = raw[3:].decode("utf-8").splitlines()[0]
            assert header, "首行应为列名"


def test_normalize_sql():
    # == 运算符
    assert fetch_dusql.normalize_sql("a == b") == "a = b"
    # 别名后原表名限定列 → 别名限定
    q = ("select T2.名称 from 特色菜 as T1 join 饭店 as T2 "
         "on 特色菜.饭店id = 饭店.词条id where T1.月销售量 > 2000")
    nq = fetch_dusql.normalize_sql(q)
    assert "特色菜." not in nq and "饭店." not in nq
    assert "T1.月销售量 > 2000" in nq
    # 括号集合运算 → 去括号
    nq2 = fetch_dusql.normalize_sql(
        "( select 部门id from 部门人员 order by 年份 asc limit 3 ) "
        "except ( select 部门id from 部门人员 order by 员工数量 asc limit 5 )")
    assert nq2.startswith("select") and " except " in nq2 and "(" not in nq2
    # 子查询括号（in (select ...)）不得被剥离
    nq3 = fetch_dusql.normalize_sql(
        "select 名称 from 高校 where 词条id not in ( select 高校id from 奖项 )")
    assert "( select 高校id from 奖项 )" in nq3
