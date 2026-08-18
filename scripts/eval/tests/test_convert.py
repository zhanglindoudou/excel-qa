import csv
import openpyxl
from scripts.eval.convert_to_excel import build_excel

def test_build_excel(tmp_path):
    tdir = tmp_path / "tables"
    tdir.mkdir()
    (tdir / "orders.csv").write_text("id,amount\n1,100\n2,200\n", encoding="utf-8-sig")
    out = tmp_path / "db.xlsx"
    n = build_excel("orders_db", tdir, out)
    assert n == 2                       # 2 行数据
    wb = openpyxl.load_workbook(out)
    assert "orders" in wb.sheetnames
    rows = list(wb["orders"].iter_rows(values_only=True))
    assert rows[0] == ("id", "amount")
    assert rows[1] == (1, 100)          # 数字保持数字
