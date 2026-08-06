# -*- coding: utf-8 -*-
"""分析2 子步骤校验（各 part 门禁，analysis2-workflow Task 2）。

复用 validate_assets 的约束/纯净性校验，外加章节完整性、字段存在性、
用户说法数量、源列存在性检查。供 SKILL 在每步子步骤后调用。
"""

import argparse
import sys

from scripts import common
from scripts.validate_assets import _validate_chunk_purity, _validate_column_constraints


def _error(code, message):
    return {"severity": "error", "code": code, "message": message, "path": None}


def validate_part(part_name, data, structure, analysis1):
    """校验单个子步骤产物，返回 error 列表。"""
    errors = []
    if part_name == "structure":
        for k in ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]:
            if k not in data:
                errors.append(_error("MISSING_SECTION", f"结构骨架缺章节: {k}"))
    elif part_name == "fields":
        for k in ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]:
            if k not in data:
                errors.append(_error("MISSING_SECTION", f"字段细节缺章节: {k}"))
        model_fields = {f["字段名"] for t in analysis1.get("候选逻辑模型", []) for f in t.get("字段", [])}
        for f in data.get("字段说明与用户说法映射", []):
            if f.get("字段名") and f["字段名"] not in model_fields:
                errors.append(_error("UNKNOWN_FIELD", f"字段不存在: {f['字段名']}"))
            if len(f.get("用户说法", [])) < 3:
                errors.append(_error("FEW_ALIASES", f"用户说法不足 3 个: {f.get('字段名')}"))
    elif part_name == "schema":
        # _validate_column_constraints 接收含 数据库schema与入库材料 的 analysis2 结构
        _validate_column_constraints({"数据库schema与入库材料": data}, errors)
        cols = {c["name"] for s in structure["sheets"] for c in s["columns"]}
        for t in data.get("tables", []):
            for c in t.get("columns", []):
                if c.get("源列") and c["源列"] not in cols:
                    errors.append(_error("UNKNOWN_SOURCE", f"源列不存在: {c['源列']}"))
    elif part_name == "chunks":
        _validate_chunk_purity({"检索Chunk": data.get("检索Chunk", [])}, errors)
        for c in data.get("检索Chunk", []):
            if not c.get("topic"):
                errors.append(_error("EMPTY_TOPIC", "Chunk topic 为空"))
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description="分析2 子步骤校验")
    ap.add_argument("--part", required=True, choices=["structure", "fields", "schema", "chunks"])
    ap.add_argument("--data", required=True, help="子步骤 part JSON 路径")
    ap.add_argument("--structure", required=True, help="结构描述.json 路径")
    ap.add_argument("--analysis1", required=True, help="analysis1.json 路径")
    args = ap.parse_args(argv)

    data = common.load_json(args.data)
    structure = common.load_json(args.structure)
    analysis1 = common.load_json(args.analysis1)
    errors = validate_part(args.part, data, structure, analysis1)
    has_error = any(e["severity"] == "error" for e in errors)
    print(f"子步骤 [{args.part}] 校验: {len(errors)} 条（error={sum(1 for e in errors if e['severity'] == 'error')}）")
    for e in errors:
        if e["severity"] == "error":
            print(f"  [error] {e['code']}: {e['message']}")
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
