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
