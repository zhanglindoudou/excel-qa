"""从 sqlite 直接导出为多 Sheet Excel（每表一 Sheet，含表头）。

用法:
  python3 -m scripts.eval.build_excel_from_sqlite <db名> <输出xlsx路径> [库根目录]

库根目录缺省为 DuSQL 的 db_build 产物；BIRD 传
  data/bird/minidev/MINIDEV/dev_databases
（其内部结构 <root>/<db>/<db>.sqlite 与 DuSQL 一致，故同一脚本可用）。

max_rows：单表最多导出行数（按主键/rowid 顺序截断），None 表示全量。
用于大库（BIRD financial 108 万行等）控制入库体量。**注意**：Excel 被截断后
金标 SQL 仍跑在未截断的 gold sqlite 上，两者结果集必然不一致——所以 max_rows
只应用于「测入库/检索链路能否扛住大表」，不能用于准确率测评。准确率测评请用
未截断的小库。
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


def build(db_name: str, out_path: Path, root: Path | None = None,
          max_rows: int | None = None) -> int:
    root = root or DB_ROOT
    sq = root / db_name / f"{db_name}.sqlite"
    if not sq.exists():
        raise FileNotFoundError(sq)
    con = sqlite3.connect(f"file:{sq}?mode=ro", uri=True)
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
        sql = f'SELECT * FROM "{t}"'
        if max_rows is not None:
            sql += f" LIMIT {int(max_rows)}"
        for row in cur.execute(sql).fetchall():
            vals = [_cell(v) for v in row]
            if all(v is None for v in vals):
                continue
            ws.append(vals)
            total += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_path))
    con.close()
    return total


if __name__ == "__main__":
    db = sys.argv[1]
    out = Path(sys.argv[2])
    root_arg = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    mx = int(sys.argv[4]) if len(sys.argv) > 4 else None
    n = build(db, out, root_arg, mx)
    print(f"{db}: {n} rows -> {out}")
