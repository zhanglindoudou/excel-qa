"""从 DuSQL 的 .sqlite 直接导出为多 Sheet Excel（每表一 Sheet，含表头）。
用法: python3 -m scripts.eval.build_excel_from_sqlite <db名> <输出xlsx路径>
"""
import sqlite3
import sys
from pathlib import Path
import openpyxl

DB_ROOT = Path(__file__).parent / "data" / "dusql" / "db_build" / "database"


def _cell(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    s = str(v).strip()
    if s == "":
        return None
    # keep as text to preserve original semantics (units, dates-as-text)
    return s


def build(db_name: str, out_path: Path) -> int:
    sq = DB_ROOT / db_name / f"{db_name}.sqlite"
    if not sq.exists():
        raise FileNotFoundError(sq)
    con = sqlite3.connect(str(sq))
    cur = con.cursor()
    tabs = [r[0] for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    total = 0
    for t in tabs:
        cols = [d[1] for d in cur.execute(f'PRAGMA table_info("{t}")').fetchall()]
        ws = wb.create_sheet(t[:31])
        ws.append(cols)
        for row in cur.execute(f'SELECT * FROM "{t}"').fetchall():
            vals = [_cell(v) for v in row]
            if all(v is None for v in vals):
                continue
            ws.append(vals)
            total += 1
    wb.save(str(out_path))
    con.close()
    return total


if __name__ == "__main__":
    db = sys.argv[1]
    out = Path(sys.argv[2])
    n = build(db, out)
    print(f"{db}: {n} rows -> {out}")
