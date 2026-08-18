import csv
from pathlib import Path
import openpyxl

def build_excel(db_name: str, tables_dir: Path, out_path: Path) -> int:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    total = 0
    for csv_path in sorted(tables_dir.glob("*.csv")):
        sheet_name = csv_path.stem[:31]
        ws = wb.create_sheet(sheet_name)
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader)
            ws.append(header)
            for row in reader:
                if not any(row):        # 空行跳过
                    continue
                ws.append([_to_cell(v) for v in row])
                total += 1
    wb.save(out_path)
    return total

def _to_cell(v: str):
    v = v.strip()
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        return v
