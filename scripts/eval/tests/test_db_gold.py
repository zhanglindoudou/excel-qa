import sqlite3
import scripts.eval.db_gold as db_gold
from scripts.eval.db_gold import build_sqlite, run_gold

# 注：run_gold 按接口约定只读 EVAL_DIR/gold/{db_name}.db（brief 接口定义），
# 故测试将 GOLD_DIR 指向 tmp_path 并把库建在其中，断言与 brief 完全一致。

def test_build_and_query(tmp_path, monkeypatch):
    gold_dir = tmp_path / "gold"
    monkeypatch.setattr(db_gold, "GOLD_DIR", gold_dir)
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "orders.csv").write_text("id,amount\n1,100\n2,200\n", encoding="utf-8-sig")
    dbp = gold_dir / "orders.db"
    build_sqlite("orders", tdir, dbp)
    res = run_gold("orders", "SELECT SUM(amount) AS total FROM orders")
    assert res["error"] is None
    assert res["rows"] == [[300]]

def test_bad_sql_reports_error(tmp_path, monkeypatch):
    gold_dir = tmp_path / "gold"
    monkeypatch.setattr(db_gold, "GOLD_DIR", gold_dir)
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "t.csv").write_text("a\n1\n", encoding="utf-8-sig")
    build_sqlite("t", tdir, gold_dir / "t.db")
    res = run_gold("t", "SELECT * FROM missing_table")
    assert res["error"] is not None
