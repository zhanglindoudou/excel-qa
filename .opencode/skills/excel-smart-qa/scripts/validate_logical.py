# -*- coding: utf-8 -*-
"""阶段三：程序校验（Task 4）。

输入：结构描述.json + analysis1.json
输出：错误/警告清单 [{severity, code, message, path}]；severity ∈ error|warning
纯函数设计，便于单测；修正循环由 SKILL 编排。
"""

import argparse
import json
import os
import re
import sys

from scripts import common
from scripts.parse_excel import ALLOWED_CLEANING_RULES

MAX_CORRECTION_ROUNDS = 3

# 类型家族映射：结构推断类型 ↔ 允许的建议类型（白名单，仅放宽这两族）
TYPE_FAMILIES = {
    "number": {"number", "integer", "decimal"},
    "date": {"date", "datetime"},
}


def _is_code_column(col_name, stats=None):
    """是否为「编码列」：列名含明确编码语义词，或 parse 阶段标记 code_like。

    编码列以数字存储但语义是标识符而非可运算数值，LLM 判为 text 是正确的。
    复现 BIRD california_schools：CDSCode / County Code / District Code / School Code
    等结构推断 number、LLM 建议 text，旧校验逼其改回 number → 修正死循环
    （3 轮 + opencode 兜底全失败）。中文业务同样高频命中（工号/编号/代码/证件号）。

    判据用列名语义而非值形态：值有前导零虽是强信号但不普适（District Code=10017
    无前导零仍是编码）；列名含 code/id/编号/代码/号码/编码 是稳定且低误伤的标志。
    英文按非字母数字切词整词匹配，避免 "method"/"period" 这类含子串的词误命中。

    词法覆盖不了缩写命名（NCESDist / DOC 不含 code/id 却是真编码列），故追加
    stats["code_like"]（parse 阶段全列扫描的前导零强信号）作为第二判据。
    旧 structure 无该键时 .get() 缺省 falsy，退化为纯词法判定，向后兼容。
    """
    import re
    name = str(col_name).strip().lower()
    tokens = re.split(r"[^a-z0-9]+", name)
    if any(t in ("code", "id", "no", "number") for t in tokens):
        return True
    # 驼峰/缩写粘连兜底：CDSCode → cdscode 以 code 结尾（无分隔符时切词命中不到）。
    if name.endswith("code") or name.endswith("id"):
        return True
    if any(k in col_name for k in ("编号", "代码", "编码", "号码", "学号", "工号", "证号")):
        return True
    # parse 阶段预计算的形态信号：全纯数字且含前导零（见 parse_excel._is_code_like）。
    if stats and stats.get("code_like"):
        return True
    return False


def _type_compatible(inferred, suggested):
    """判断结构推断类型与建议类型是否兼容（同族白名单）。"""
    if inferred == suggested:
        return True
    fam = TYPE_FAMILIES.get(inferred)
    return fam is not None and suggested in fam


def _error(code, message, path=None):
    return {"severity": "error", "code": code, "message": message, "path": path}


def _warning(code, message, path=None):
    return {"severity": "warning", "code": code, "message": message, "path": path}


def _header_fix_map(analysis):
    """表头确认的列名修正映射：{修正列名: 原列名}。"""
    mapping = {}
    for item in (analysis.get("表头确认") or {}).get("列名修正", []):
        if item.get("原列名") and item.get("修正为"):
            mapping[item["修正为"]] = item["原列名"]
    return mapping


def _all_column_names(structure, analysis=None):
    """结构描述列名集合（引用闭合基准）；分析含列名修正时并入修正后列名。"""
    cols = set()
    for sheet in structure["sheets"]:
        for col in sheet["columns"]:
            cols.add(col["name"])
    if analysis:
        cols.update(_header_fix_map(analysis).keys())
    return cols


def _all_sheet_names(structure):
    return {s["name"] for s in structure["sheets"]}


def _is_hierarchy_seq_col(structure, src):
    """来源列是否为某 Sheet 层级表的序号列（层级表序号每级重新计数、
    叶子行可空，天然不唯一，不得作主键——LLM 设为主键时豁免 PK_NOT_UNIQUE）。"""
    return any(
        s.get("hierarchy") and s["hierarchy"].get("seq_col") == src
        for s in structure["sheets"]
    )


def _field_stats(structure, col_name, analysis=None):
    """字段统计；若 col_name 是修正列名，优先映射回原列名取统计（避免修正名与原列名冲突）。"""
    if analysis:
        mapping = _header_fix_map(analysis)
        original = mapping.get(col_name)
        if original:
            for sheet in structure["sheets"]:
                if original in sheet["fields"]:
                    return sheet["fields"][original]
    for sheet in structure["sheets"]:
        if col_name in sheet["fields"]:
            return sheet["fields"][col_name]
    return None


def _validate_semantics(structure, analysis, errors):
    """字段语义：列名存在性、类型一致性、枚举取值、来源Sheet。"""
    cols = _all_column_names(structure, analysis)
    sheet_names = _all_sheet_names(structure)
    for item in analysis.get("字段语义", []):
        col = item.get("列名")
        path = f"字段语义[{col}]"
        if col not in cols:
            errors.append(_error("UNKNOWN_COLUMN", f"引用不存在的源列: {col}", path))
            continue
        stats = _field_stats(structure, col, analysis)
        # 层级表序号列豁免类型检查：序号值含 一/（一）/1/1.1 或空值（叶子），
        # 结构推断（number/text）与 LLM 建议（text）的差异不构成错误
        if (stats and stats["type"] not in ("empty", "mixed")
                and not _is_hierarchy_seq_col(structure, col)):
            suggested = item.get("字段类型建议")
            # 编码列（number→text）豁免：词法命中或 parse 标记 code_like，见 _is_code_column。
            if (suggested and not _type_compatible(stats["type"], suggested)
                    and not (stats["type"] == "number" and suggested == "text"
                           and _is_code_column(col, stats))):
                errors.append(_error(
                    "TYPE_MISMATCH",
                    f"类型不一致: 列「{col}」结构推断为 {stats['type']}，建议为 {suggested}",
                    path,
                ))
        src_sheet = item.get("来源Sheet")
        if src_sheet and src_sheet not in sheet_names:
            errors.append(_warning(
                "UNKNOWN_SHEET",
                f"引用了不存在的 Sheet: {src_sheet}",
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


def _sheet_data_rows(structure, sheet_name):
    """字段所在 Sheet 有效数据行数；找不到返回 0（调用方 fallback 全局行数）。"""
    for sheet in structure["sheets"]:
        if sheet.get("name") == sheet_name:
            header_row = sheet.get("header_row")
            end_row = sheet.get("data_range", {}).get("end_row", 0)
            if header_row and end_row > header_row:
                return end_row - header_row
    return 0


def _split_join_key(join_key):
    """拆分关联键表达式「本表字段 = 关联表字段」为两侧字段列表（P0-1）。

    复合键用逗号/顿号分隔（如「年份, 地区 = 年份, 地区」）；无 '=' 时整段视为
    本表侧字段（容忍 LLM 漏写右侧）。去掉引号/反引号包裹；带「表名.字段名」
    前缀的 token 剥离表名前缀（LLM 常把关联表字段写成 enterprise.enterprise_id，
    与字段名比对时需先剥前缀，否则误报 REL_FIELD_UNKNOWN 假阳性，P1-7）。
    """
    if not isinstance(join_key, str):
        return [], []
    _bq = chr(96)

    def _clean(tok):
        tok = tok.strip().strip('"').strip(_bq)
        # 剥离「表名.字段名」前缀（表名不含点，字段名保留；形如 表.字段 / "表"."字段"）
        m = re.match(r'^[^.\s]+\s*\.\s*(.+)$', tok)
        if m:
            tok = m.group(1).strip().strip('"').strip(_bq)
        return tok

    parts = [_clean(p) for p in join_key.split("=", 1)]
    if len(parts) != 2:
        return ([parts[0]] if parts and parts[0] else []), []
    lhs = [_clean(p) for p in re.split(r"[,，、]", parts[0]) if _clean(p)]
    rhs = [_clean(p) for p in re.split(r"[,，、]", parts[1]) if _clean(p)]
    return lhs, rhs


def _validate_model(structure, analysis, errors):
    """候选逻辑模型：字段来源列存在、主键唯一、表关系闭合。"""
    cols = _all_column_names(structure, analysis)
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
                stats = _field_stats(structure, src, analysis) if src else None
                # 多 Sheet 文件：优先按字段来源 Sheet 的数据行数判定唯一性，
                # 避免全局 total_rows（各 Sheet 行数之和）导致误报。
                total = _sheet_data_rows(structure, f.get("来源Sheet"))
                if not total:
                    total = corrected_total_rows(structure, analysis)
                if (stats and total > 0 and stats["unique_count"] < total
                        and not _is_hierarchy_seq_col(structure, src)):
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
            # P0-1：关联键两侧字段必须真实存在（本表字段 / 关联表字段），
            # 防止说明书写入编造的关联键误导 SQL JOIN 生成
            join_key = rel.get("关联字段")
            if join_key:
                lhs, rhs = _split_join_key(join_key)
                local_fields = {f.get("字段名") for f in t.get("字段", [])}
                rel_fields: set = set()
                if rel.get("关联表"):
                    for rt in analysis.get("候选逻辑模型", []):
                        if rt.get("表名") == rel["关联表"]:
                            rel_fields = {f.get("字段名") for f in rt.get("字段", [])}
                            break
                for f in lhs:
                    if f and f not in local_fields:
                        errors.append(_error(
                            "REL_FIELD_UNKNOWN",
                            f"表关系关联键「{join_key}」本表侧字段不存在: {f}",
                            f"候选逻辑模型[{tname}].表关系",
                        ))
                for f in rhs:
                    if f and f not in rel_fields:
                        errors.append(_error(
                            "REL_FIELD_UNKNOWN",
                            f"表关系关联键「{join_key}」关联表「{rel.get('关联表')}」侧字段不存在: {f}",
                            f"候选逻辑模型[{tname}].表关系",
                        ))


def _validate_cleaning(structure, analysis, errors):
    """数据处理方案：白名单、作用列存在。"""
    cols = _all_column_names(structure, analysis)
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


def corrected_total_rows(structure, analysis):
    """应用表头行号修正后的有效数据行数。

    结构描述基于误判表头统计 total_rows；分析1 确认真实表头行号 N 后，
    有效行数 = data_range.end_row - N（1-based，数据从 N+1 行开始）。
    未修正时返回原 total_rows。
    """
    fixed_header = (analysis.get("表头确认") or {}).get("表头行号")
    if not isinstance(fixed_header, int) or fixed_header <= 0:
        return structure.get("total_rows", 0)
    end_row = 0
    for sheet in structure["sheets"]:
        end_row = max(end_row, sheet.get("data_range", {}).get("end_row", 0))
    if end_row > fixed_header:
        return end_row - fixed_header
    return structure.get("total_rows", 0)


def _validate_inference(analysis, errors):
    """无依据推断：业务含义声称推断但未在「无依据推断说明」标注。

    「预测/预估」描述的是数据本身属性（如预测类数据集、列名为预测值），
    属客观事实而非无依据推断，不误报；真正的推断性表述（推算/估计/假设/
    趋势外推）仍需标注依据。
    """
    documented = (analysis.get("无依据推断说明") or "").strip()
    infer_keywords = ["推算", "估计", "假设", "趋势外推", "推测"]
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
