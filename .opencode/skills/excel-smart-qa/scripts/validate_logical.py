# -*- coding: utf-8 -*-
"""阶段三：程序校验（Task 4）。

输入：结构描述.json + analysis1.json
输出：错误/警告清单 [{severity, code, message, path}]；severity ∈ error|warning
纯函数设计，便于单测；修正循环由 SKILL 编排。
"""

import argparse
import json
import os
import sys

from scripts import common
from scripts.parse_excel import ALLOWED_CLEANING_RULES

MAX_CORRECTION_ROUNDS = 3


def _error(code, message, path=None):
    return {"severity": "error", "code": code, "message": message, "path": path}


def _warning(code, message, path=None):
    return {"severity": "warning", "code": code, "message": message, "path": path}


def _all_column_names(structure):
    """结构描述中全部 Sheet 的列名集合（引用闭合的基准）。"""
    cols = set()
    for sheet in structure["sheets"]:
        for col in sheet["columns"]:
            cols.add(col["name"])
    return cols


def _all_sheet_names(structure):
    return {s["name"] for s in structure["sheets"]}


def _field_stats(structure, col_name):
    for sheet in structure["sheets"]:
        if col_name in sheet["fields"]:
            return sheet["fields"][col_name]
    return None


def _validate_semantics(structure, analysis, errors):
    """字段语义：列名存在性、类型一致性、枚举取值在数据中。"""
    cols = _all_column_names(structure)
    for item in analysis.get("字段语义", []):
        col = item.get("列名")
        path = f"字段语义[{col}]"
        if col not in cols:
            errors.append(_error("UNKNOWN_COLUMN", f"引用不存在的源列: {col}", path))
            continue
        stats = _field_stats(structure, col)
        if stats and stats["type"] not in ("empty", "mixed"):
            suggested = item.get("字段类型建议")
            if suggested and suggested != stats["type"]:
                errors.append(_error(
                    "TYPE_MISMATCH",
                    f"类型不一致: 列「{col}」结构推断为 {stats['type']}，建议为 {suggested}",
                    path,
                ))
        enum = item.get("枚举取值") or []
        if enum and stats:
            uniques = {s for s in stats.get("samples", [])}
            for v in enum:
                if uniques and v not in uniques:
                    errors.append(_warning(
                        "ENUM_NOT_IN_DATA",
                        f"枚举取值「{v}」不在列「{col}」的实际数据中",
                        path,
                    ))


def _validate_model(structure, analysis, errors):
    """候选逻辑模型：字段来源列存在、主键唯一、表关系闭合。"""
    cols = _all_column_names(structure)
    table_names = {t.get("表名") for t in analysis.get("候选逻辑模型", [])}
    for t in analysis.get("候选逻辑模型", []):
        tname = t.get("表名")
        for f in t.get("字段", []):
            src = f.get("来源列")
            if src and src not in cols:
                errors.append(_error(
                    "UNKNOWN_SOURCE",
                    f"候选表「{tname}」字段「{f.get('字段名')}」引用不存在的源列: {src}",
                    f"候选逻辑模型[{tname}].字段[{f.get('字段名')}]",
                ))
            if f.get("主键"):
                stats = _field_stats(structure, src) if src else None
                total = structure.get("total_rows", 0)
                if stats and total > 0 and stats["unique_count"] < total:
                    errors.append(_error(
                        "PK_NOT_UNIQUE",
                        f"主键不唯一: 「{src}」唯一值 {stats['unique_count']} < 总行数 {total}",
                        f"候选逻辑模型[{tname}].字段[{f.get('字段名')}]",
                    ))
        for rel in t.get("表关系", []):
            if rel.get("关联表") and rel["关联表"] not in table_names:
                errors.append(_error(
                    "UNKNOWN_TABLE",
                    f"表关系引用了不存在的表: {rel['关联表']}",
                    f"候选逻辑模型[{tname}].表关系",
                ))


def _validate_cleaning(structure, analysis, errors):
    """数据处理方案：白名单、作用列存在。"""
    cols = _all_column_names(structure)
    for rule in analysis.get("数据处理方案", []):
        rname = rule.get("规则名称")
        if rname and rname not in ALLOWED_CLEANING_RULES:
            errors.append(_error(
                "RULE_NOT_WHITELIST",
                f"清洗规则不在白名单: {rname}",
                f"数据处理方案[{rname}]",
            ))
        param_field = (rule.get("参数") or {}).get("字段")
        if param_field and param_field not in cols:
            errors.append(_error(
                "UNKNOWN_CLEAN_FIELD",
                f"清洗规则「{rname}」作用列不存在: {param_field}",
                f"数据处理方案[{rname}].参数.字段",
            ))


def _validate_inference(analysis, errors):
    """无依据推断：业务含义声称推断但未在「无依据推断说明」标注。"""
    documented = (analysis.get("无依据推断说明") or "").strip()
    infer_keywords = ["预测", "推断", "推算", "估计", "假设", "趋势外推", "预估"]
    for item in analysis.get("字段语义", []):
        meaning = item.get("业务含义") or ""
        col = item.get("列名")
        if any(k in meaning for k in infer_keywords) and not documented:
            errors.append(_error(
                "NO_BASIS_INFERENCE",
                f"无依据推断: 列「{col}」业务含义声称「{meaning}」，但未在无依据推断说明中标注",
                f"字段语义[{col}]",
            ))


def validate(structure, analysis):
    """执行全部校验，返回错误/警告清单。"""
    errors = []
    _validate_semantics(structure, analysis, errors)
    _validate_model(structure, analysis, errors)
    _validate_cleaning(structure, analysis, errors)
    _validate_inference(analysis, errors)
    return errors


def render_report(structure, analysis, errors, round_no=1):
    """渲染校验报告文本（校验报告.md 内容）。"""
    lines = [
        f"# 校验报告（第 {round_no} 轮）",
        "",
        f"- 文件: {structure['file']['name']}",
        f"- 错误数: {sum(1 for e in errors if e['severity'] == 'error')}",
        f"- 警告数: {sum(1 for e in errors if e['severity'] == 'warning')}",
        "",
    ]
    if not errors:
        lines.append("校验通过，无错误。")
    for e in errors:
        lines.append(f"- [{e['severity'].upper()}] {e['code']}: {e['message']}（位置: {e['path'] or '—'}）")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="阶段三：逻辑校验")
    ap.add_argument("--structure", required=True, help="结构描述.json 路径")
    ap.add_argument("--analysis", required=True, help="analysis1.json 路径")
    ap.add_argument("--round", type=int, default=1, help="修正轮次")
    ap.add_argument("--out", help="校验报告输出路径（可选）")
    args = ap.parse_args(argv)

    structure = common.load_json(args.structure)
    analysis = common.load_json(args.analysis)
    errors = validate(structure, analysis)
    report = render_report(structure, analysis, errors, args.round)

    if args.out:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"校验报告已写入: {args.out}")

    has_error = any(e["severity"] == "error" for e in errors)
    print(f"校验完成: {sum(1 for e in errors)} 条（error={sum(1 for e in errors if e['severity'] == 'error')}）")
    if has_error:
        print("存在 error 级问题，需要修正。")
        return 1
    print("校验通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
