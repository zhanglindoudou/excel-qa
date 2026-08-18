import sqlite3
import scripts.eval.db_gold as db_gold
from scripts.eval.db_gold import (build_sqlite, build_typed_gold,
                                  parse_schema_sql, run_gold)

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

# ---- T9: 官方 typed schema 重建（类型伪影修复） ----

def test_parse_schema_sql():
    sql = '''PRAGMA foreign_keys = ON;

CREATE TABLE "大学假期" (
"学校" text,
"寒假天数" int,
"暑假天数" int
);

CREATE TABLE "出行" (
"季节" text,
"温度" int,
"湿度" int,
"是否工作日" binary,
"始建时间" time,
primary key ("季节"),
foreign key("季节") references "其他"("季节")
);
'''
    schema = parse_schema_sql(sql)
    assert schema["大学假期"] == [("学校", "text"), ("寒假天数", "int"),
                                  ("暑假天数", "int")]
    # 表级 primary key / foreign key 行应被跳过，binary/time 类型保留
    assert schema["出行"] == [("季节", "text"), ("温度", "int"), ("湿度", "int"),
                              ("是否工作日", "binary"), ("始建时间", "time")]


def _typed_build(tmp_path, schema_sql: str, csvs: dict, monkeypatch):
    gold_dir = tmp_path / "gold"
    monkeypatch.setattr(db_gold, "GOLD_DIR", gold_dir)
    tdir = tmp_path / "tables"
    tdir.mkdir(exist_ok=True)
    for name, text in csvs.items():
        (tdir / name).write_text(text, encoding="utf-8-sig")
    (tmp_path / "schema.sql").write_text(schema_sql, encoding="utf-8")
    dbp = gold_dir / "t.db"
    build_typed_gold("t", tdir, dbp, tmp_path / "schema.sql")
    return dbp


def test_typed_numeric_comparison_matches_official_semantics(tmp_path, monkeypatch):
    """typed 重建后：int 列的纯数字串转数值，'20' >= 55 按数值语义为假
    （修复无类型金标中 '30' >= 55 为真的伪影）。"""
    dbp = _typed_build(
        tmp_path, 'CREATE TABLE "t" (\n"n" int\n)\n',
        {"t.csv": "n\n20\n55\n"}, monkeypatch)
    conn = sqlite3.connect(dbp)
    rows = conn.execute("SELECT n, typeof(n) FROM t").fetchall()
    assert rows == [(20, "integer"), (55, "integer")]
    assert conn.execute("SELECT count(*) FROM t WHERE n >= 55").fetchone()[0] == 1
    conn.close()


def test_typed_unit_string_stays_text_like_official(tmp_path, monkeypatch):
    """带单位串（'30度'）在 int 列中保持 TEXT（SQLite affinity 不转换），
    与官方 typed sqlite 的 typeof 行为一致（'30度' > 30 为真）。"""
    dbp = _typed_build(
        tmp_path, 'CREATE TABLE "t" (\n"温度" int\n)\n',
        {"t.csv": "温度\n-10\n30度\n"}, monkeypatch)
    conn = sqlite3.connect(dbp)
    rows = conn.execute("SELECT 温度, typeof(温度) FROM t").fetchall()
    assert rows == [(-10, "integer"), ("30度", "text")]
    assert conn.execute("SELECT count(*) FROM t WHERE 温度 > 30").fetchone()[0] == 1
    conn.close()


def test_typed_vs_untyped_artifact_demonstration(tmp_path, monkeypatch):
    """对照：同数据下无类型建表（旧金标行为）'20' >= 55 为真（类型伪影），
    typed 建表为假——验证类型化重建确实修正伪影。"""
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "t.csv").write_text("n\n20\n55\n", encoding="utf-8-sig")
    gold_dir = tmp_path / "gold"
    monkeypatch.setattr(db_gold, "GOLD_DIR", gold_dir)
    build_sqlite("t", tdir, gold_dir / "plain.db")
    # 无类型建表（旧金标）：全 TEXT，'20' >= 55 按存储类序为真 → 2 行（伪影）
    assert sqlite3.connect(gold_dir / "plain.db").execute(
        "SELECT count(*) FROM t WHERE n >= 55").fetchone()[0] == 2
    # typed 建表：20/55 转 INTEGER，数值比较只命中 55 → 1 行
    dbp = _typed_build(tmp_path, 'CREATE TABLE "t" (\n"n" int\n)\n',
                       {"t.csv": "n\n20\n55\n"}, monkeypatch)
    assert sqlite3.connect(dbp).execute(
        "SELECT count(*) FROM t WHERE n >= 55").fetchone()[0] == 1
    assert sqlite3.connect(dbp).execute(
        "SELECT n FROM t WHERE n >= 55").fetchall() == [(55,)]
