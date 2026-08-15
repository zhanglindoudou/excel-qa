# -*- coding: utf-8 -*-
"""分析2 子步骤校验（各 part 门禁，analysis2-workflow Task 2）。

复用 validate_assets 的约束/纯净性校验，外加章节完整性、字段存在性、
用户说法数量、源列存在性检查。供 SKILL 在每步子步骤后调用。
"""

import argparse
import os
import sys

from scripts import common
from scripts.hierarchy import draft_errors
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
        # 层级表：表名/字段名必须与草案一致（中文列名）——说明书与 schema 列名
        # 同源，问答 SQL 生成才引用得到（曾用 analysis1 英文名导致列不存在）
        draft_tables, draft_names = set(), set()
        for s in structure.get("sheets", []):
            h = s.get("hierarchy")
            if not h:
                continue
            d = h["draft"]
            draft_tables.update((d["groups_table"], d["detail_table"]))
            draft_names.update(c["字段名"] for c in d["groups_columns"] + d["detail_columns"])
        for f in data.get("字段说明与用户说法映射", []):
            if draft_tables:
                # 层级表：表名/字段名必须与草案一致（中文列名）——绝不能放行
                # analysis1 英文名（refinery_name/y2026 是分析1 内部标识，
                # 说明书引用它们会导致问答 SQL 引用不存在的列）
                if f.get("表名") not in draft_tables:
                    errors.append(_error("HIER_TABLE_NAME",
                                         f"层级表表名必须与草案一致: {f.get('表名')}"))
                elif f.get("字段名") and f["字段名"] not in draft_names:
                    errors.append(_error("HIER_COL_NAME",
                                         f"层级表字段名必须与草案一致: {f.get('字段名')}"))
            else:
                if f.get("字段名") and f["字段名"] not in model_fields:
                    errors.append(_error("UNKNOWN_FIELD", f"字段不存在: {f['字段名']}"))
            if len(f.get("用户说法", [])) < 3:
                errors.append(_error("FEW_ALIASES", f"用户说法不足 3 个: {f.get('字段名')}"))
    elif part_name == "schema":
        _validate_column_constraints({"数据库schema与入库材料": data}, errors)
        for t in data.get("tables", []):
            for c in t.get("columns", []):
                for field in ("长度", "精度", "标度"):
                    if field in c and c[field] is None:
                        errors.append(_error(
                            "CONSTRAINT_NULL",
                            f"约束键不能为 null: {c.get('字段名')}.{field}（不适用时省略该键）",
                        ))
        cols = {c["name"] for s in structure["sheets"] for c in s["columns"]}
        for t in data.get("tables", []):
            for c in t.get("columns", []):
                if c.get("源列") and c["源列"] not in cols:
                    errors.append(_error("UNKNOWN_SOURCE", f"源列不存在: {c['源列']}"))
        # 层级表结构一致性（spec §5.2 强制校验：表集合必须与程序草案一致）
        errs = draft_errors(structure, data.get("tables", []))
        errors.extend(errs)
    elif part_name == "chunks":
        _validate_chunk_purity({"检索Chunk": data.get("检索Chunk", [])}, errors)
        for c in data.get("检索Chunk", []):
            if not c.get("topic"):
                errors.append(_error("EMPTY_TOPIC", "Chunk topic 为空"))
            # 可回答问题必填（向量化拼接进 embedding 文本提升检索命中）
            qa = c.get("可回答问题")
            if not isinstance(qa, list) or not [q for q in qa if str(q).strip()]:
                errors.append(_error(
                    "EMPTY_ANSWERABLE",
                    f"Chunk「{c.get('topic', '?')}」缺少可回答问题：必须给 2-3 条"
                    "用户原话形态的问题（如「2026年哪个地区收入最高？」），"
                    "该字段会拼接进向量化文本用于检索匹配。"))
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description="分析2 子步骤校验")
    ap.add_argument("--part", choices=["structure", "fields", "schema", "chunks"],
                    help="子步骤 part 名（与 --all 互斥）")
    ap.add_argument("--all", action="store_true",
                    help="一次校验全部 4 个子步骤 part（按约定文件名从数据集目录自动加载）")
    ap.add_argument("--data", help="子步骤 part JSON 路径（--part 模式必填）")
    ap.add_argument("--structure", required=True, help="结构描述.json 路径")
    ap.add_argument("--analysis1", required=True, help="analysis1.json 路径")
    args = ap.parse_args(argv)

    if args.all == bool(args.part):
        ap.error("--part 与 --all 必须且只能提供一个")

    structure = common.load_json(args.structure)
    analysis1 = common.load_json(args.analysis1)

    parts = ["structure", "fields", "schema", "chunks"] if args.all else [args.part]
    has_error = False
    for name in parts:
        data_path = args.data
        if args.all:
            # 约定：part 文件与 结构描述.json 同目录，统一命名 analysis2-<part>-part.json
            dataset_dir = os.path.dirname(os.path.abspath(args.structure))
            data_path = os.path.join(dataset_dir, f"analysis2-{name}-part.json")
            if not os.path.exists(data_path):
                print(f"子步骤 [{name}] 校验: 文件不存在: {data_path}")
                has_error = True
                continue
        data = common.load_json(data_path)
        errors = validate_part(name, data, structure, analysis1)
        n_error = sum(1 for e in errors if e["severity"] == "error")
        print(f"子步骤 [{name}] 校验: {len(errors)} 条（error={n_error}）")
        for e in errors:
            if e["severity"] == "error":
                print(f"  [error] {e['code']}: {e['message']}")
        has_error = has_error or n_error > 0
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
