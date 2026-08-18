import csv, sqlite3, threading
from pathlib import Path
from scripts.eval import config

GOLD_DIR = config.EVAL_DIR / "gold"

def build_sqlite(db_name: str, tables_dir: Path, db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        for csv_path in sorted(tables_dir.glob("*.csv")):
            rows = list(csv.reader(csv_path.open(encoding="utf-8-sig", newline="")))
            header = [f'"{h}"' for h in rows[0]]
            conn.execute(f'CREATE TABLE "{csv_path.stem}" ({", ".join(header)})')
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
