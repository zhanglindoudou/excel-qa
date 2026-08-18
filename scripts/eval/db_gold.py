import csv, re, sqlite3, threading
from pathlib import Path
from scripts.eval import config

GOLD_DIR = config.EVAL_DIR / "gold"

# 官方列类型白名单（schema.sql 中的类型声明）；不在白名单的列按无类型
# （BLOB affinity）处理，与 db_build 官方建表语义一致。
TYPED_KEYWORDS = ("int", "integer", "real", "float", "double", "numeric",
                  "text", "char", "clob", "blob", "time", "binary", "date")


def parse_schema_sql(schema_text: str) -> dict[str, list[tuple[str, str]]]:
    """解析 DuSQL 官方 schema.sql（Gyyz/DuSQL_DB_build 格式）→
    {表名: [(列名, 类型), ...]}。

    仅提取 CREATE TABLE 主体内的列定义行（`"列名" 类型`）；跳过
    primary key / foreign key / constraint 等非列定义行。
    """
    tables: dict[str, list[tuple[str, str]]] = {}
    cur: str | None = None
    for line in schema_text.splitlines():
        line = line.strip()
        m = re.match(r'CREATE TABLE "([^"]+)"', line, re.IGNORECASE)
        if m:
            cur = m.group(1)
            tables[cur] = []
            continue
        if cur is None:
            continue
        if line.startswith(")"):
            cur = None
            continue
        if re.match(r"(primary|foreign|unique|constraint|check)\b", line,
                    re.IGNORECASE):
            continue
        m = re.match(r'"([^"]+)"\s*([a-zA-Z0-9_ ]*)', line)
        if m:
            col, typ = m.group(1), m.group(2).strip().lower()
            tables[cur].append((col, typ if typ in TYPED_KEYWORDS else ""))
    return tables


def build_sqlite(db_name: str, tables_dir: Path, db_path: Path,
                 schema: dict[str, list[tuple[str, str]]] | None = None) -> None:
    """按 CSV 建库。schema 给定（parse_schema_sql 产物）时按官方列类型建表
    （INTEGER/REAL/NUMERIC/TEXT affinity），CSV 值原样入库，由 SQLite
    affinity 转换：纯数字串转数值、带单位串（'30度'）保持 TEXT——与
    DuSQL 官方 typed sqlite 完全一致；不带 schema 时保持旧行为（无类型，
    BLOB affinity，全 TEXT）。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        for csv_path in sorted(tables_dir.glob("*.csv")):
            rows = list(csv.reader(csv_path.open(encoding="utf-8-sig", newline="")))
            types = dict(schema.get(csv_path.stem, [])) if schema else {}
            cols = [f'"{h}" {types.get(h, "")}'.rstrip() for h in rows[0]]
            conn.execute(f'CREATE TABLE "{csv_path.stem}" ({", ".join(cols)})')
            conn.executemany(
                f'INSERT INTO "{csv_path.stem}" VALUES ({", ".join("?" * len(rows[0]))})',
                [tuple(r) for r in rows[1:]],
            )
        conn.commit()
    finally:
        conn.close()


def _extract_create_tables(schema_text: str) -> list[str]:
    """抽取 schema.sql 中完整的 CREATE TABLE 语句（含表级 primary key /
    foreign key 约束行），原样返回，保证与官方建表结构完全一致。"""
    stmts: list[str] = []
    buf: list[str] = []
    for line in schema_text.splitlines():
        if line.strip().upper().startswith("CREATE TABLE"):
            buf = [line]
            continue
        if buf:
            buf.append(line)
            if line.strip().startswith(")"):
                stmts.append("\n".join(buf).rstrip().rstrip(";"))
                buf = []
    return stmts


def build_typed_gold(db_name: str, tables_dir: Path, db_path: Path,
                     schema_sql_path: Path) -> None:
    """用官方 schema.sql 重建 typed 金标库：逐条执行官方 CREATE TABLE
    （保留列类型与 primary key / foreign key 完整结构），CSV 数据按表名
    原样入库——纯数字串由 SQLite affinity 转数值、带单位串（'30度'）保持
    TEXT，与 DuSQL 官方 typed sqlite 完全一致（含行序）。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        for stmt in _extract_create_tables(
                schema_sql_path.read_text(encoding="utf-8")):
            conn.execute(stmt)
        for csv_path in sorted(tables_dir.glob("*.csv")):
            rows = list(csv.reader(csv_path.open(encoding="utf-8-sig", newline="")))
            conn.executemany(
                f'INSERT INTO "{csv_path.stem}" VALUES ({", ".join("?" * len(rows[0]))})',
                [tuple(r) for r in rows[1:]],
            )
        conn.commit()
    finally:
        conn.close()

# ---------------- CLI：typed 金标重建/校验入口（README 步骤 1 可照做） ----------------

SCHEMA_ROOT = config.EVAL_DIR / "dusql" / "db_build" / "database"


def _main(argv: list[str] | None = None) -> int:
    """`python -m scripts.eval.db_gold rebuild [--dbs 库...] [--out 目录]`

    用官方 schema.sql 原文建表（Gyyz/DuSQL_DB_build 构建产物，
    `data/dusql/db_build/database/{库}/schema.sql`）+ subset CSV 原样入库
    （SQLite affinity 转换），重建 typed 金标 sqlite——与官方 typed sqlite
    语义一致。缺省重建全部 5 库、产物写 `data/gold/`；`check` 子命令打印
    各库表清单用于确认。
    """
    import argparse

    p = argparse.ArgumentParser(
        prog="python -m scripts.eval.db_gold",
        description="DuSQL typed 金标 sqlite 重建/校验。")
    sub = p.add_subparsers(dest="cmd", required=True)

    rb = sub.add_parser("rebuild", help="重建 typed 金标库（缺省 5 库全量）")
    rb.add_argument("--dbs", nargs="*", default=None,
                    help="库名清单（缺省=config.SELECTED_DBS 全部）")
    rb.add_argument("--out", type=Path, default=None,
                    help="输出目录（缺省=data/gold）")
    rb.add_argument("--tables-root", type=Path, default=None,
                    help="subset 根目录（缺省=data/subset）")
    rb.add_argument("--schema-root", type=Path, default=None,
                    help="官方 schema 根目录（缺省=data/dusql/db_build/database）")

    chk = sub.add_parser("check", help="校验 typed 金标库并打印表清单")
    chk.add_argument("--dbs", nargs="*", default=None,
                     help="库名清单（缺省=config.SELECTED_DBS 全部）")
    chk.add_argument("--out", type=Path, default=None,
                     help="金标目录（缺省=data/gold）")

    args = p.parse_args(argv)
    dbs = args.dbs or list(config.SELECTED_DBS)
    out = args.out or config.EVAL_DIR / "gold"

    if args.cmd == "rebuild":
        tables_root = args.tables_root or config.EVAL_DIR / "subset"
        schema_root = args.schema_root or SCHEMA_ROOT
        fail = 0
        for db in dbs:
            tables_dir = tables_root / db / "tables"
            schema_path = schema_root / db / "schema.sql"
            if not tables_dir.is_dir() or not schema_path.is_file():
                print(f"[db_gold] 跳过 {db}: 缺少 {tables_dir} 或 {schema_path}",
                      flush=True)
                fail = 1
                continue
            db_path = out / f"{db}.db"
            build_typed_gold(db, tables_dir, db_path, schema_path)
            n = len(list(tables_dir.glob("*.csv")))
            print(f"[db_gold] 重建 {db}: {db_path}（{n} 表）", flush=True)
        print(f"[db_gold] rebuild 完成：{len(dbs)} 库 -> {out}", flush=True)
        return fail

    # check：确认各库 typed sqlite 已生成并打印表清单
    missing = 0
    for db in dbs:
        db_path = out / f"{db}.db"
        if not db_path.exists():
            print(f"[db_gold] 缺失 {db}: {db_path}", flush=True)
            missing += 1
            continue
        conn = sqlite3.connect(db_path)
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        finally:
            conn.close()
        print(f"[db_gold] {db}: {len(tables)} 表 -> {', '.join(tables)}", flush=True)
    print(f"[db_gold] check 完成：{len(dbs) - missing}/{len(dbs)} 库存在", flush=True)
    return 1 if missing else 0


def run_gold(db_name: str, gold_sql: str) -> dict | None:
    db_path = GOLD_DIR / f"{db_name}.db"
    if not db_path.exists():
        return None
    result = {}
    def _run():
        try:
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA query_only=1")
            cur = conn.execute(gold_sql)
            result["columns"] = [d[0] for d in cur.description]
            result["rows"] = [list(r) for r in cur.fetchall()]
            result["error"] = None
            conn.close()
        except Exception as e:
            result.update({"columns": [], "rows": [], "error": str(e)})
    t = threading.Thread(target=_run)
    t.start()
    t.join(10)
    if t.is_alive():
        return {"columns": [], "rows": [], "error": "timeout"}
    return result


if __name__ == "__main__":
    raise SystemExit(_main())
