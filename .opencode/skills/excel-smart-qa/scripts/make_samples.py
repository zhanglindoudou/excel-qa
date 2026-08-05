# -*- coding: utf-8 -*-
"""生成 samples/ 下的样例 Excel（Task 7.2，可复现）。"""
import os
import sys

import openpyxl

SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "samples")


def make_wide_sample(path):
    """宽表_合并单元格.xlsx：表头非首行、合并单元格表头、宽表多列、空值与混合类型。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "运量统计"
    ws.append(["2025 年度货物运量统计表"])
    ws.append(["单位：万吨"])
    ws.merge_cells("A3:D3")
    ws["A3"] = "核心指标"
    ws.append(["地区", "运量", "日期", "备注"])
    ws.append(["华东", 120, "2025-01-01", ""])
    ws.append(["华北", None, "2025-02-01", "含中转"])
    ws.append(["华南", "90.5", "2025-03-01", None])
    wb.save(str(path))


def make_long_sample(path):
    """长表_合计与其中_多Sheet.xlsx：长表、合计行与其中行、多 Sheet、日期列。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "月度明细"
    ws.append(["月份", "地区", "指标", "数值"])
    ws.append(["2025-01", "华东", "运量", 100])
    ws.append(["2025-01", "华东", "其中：铁路", 60])
    ws.append(["2025-01", "合计", "运量", 200])
    ws.append(["2025-02", "华北", "运量", 80])
    ws2 = wb.create_sheet("口径说明")
    ws2.append(["指标", "口径"])
    ws2.append(["运量", "月度总运量"])
    wb.save(str(path))


if __name__ == "__main__":
    os.makedirs(SAMPLES, exist_ok=True)
    make_wide_sample(os.path.join(SAMPLES, "宽表_合并单元格.xlsx"))
    make_long_sample(os.path.join(SAMPLES, "长表_合计与其中_多Sheet.xlsx"))
    print(f"样例已生成: {SAMPLES}")
