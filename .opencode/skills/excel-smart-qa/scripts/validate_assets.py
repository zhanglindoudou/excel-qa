# -*- coding: utf-8 -*-
"""阶段五：知识资产一致性校验（Task 6）。

输入：确认的结构描述 + analysis1 + analysis2 + 渲染产物（chunks）
校验：字段真实存在、指标/维度来源、表关系一致、Chunk 与说明书一致、Chunk 纯净性。
输出：错误/警告清单；修正循环由 SKILL 编排（上限 3 轮）。
"""

import argparse
import os
import sys

from scripts import common

MAX_ASSET_CORRECTION_ROUNDS = 3

# Chunk 中禁止出现的 schema 细节关键词
SCHEMA_DETAIL_KEYWORDS = ["CREATE TABLE", "字段", "表名", "SQL", "建表", "主键", "schema", "VARCHAR", "DECIMAL"]


def _error(code, message, path=None):
    return {"severity": "error", "code": code, "message": message, "path": path}


def _warning(code, message, path=None):
    return {"severity": "warning", "code": code, "message": message, "path": path}


def _model_fields(analysis1):
    """确认逻辑模型中的字段集合：{(表名, 字段名)} 与全字段名集合。"""
    pairs = set()
    names = set()
    for t in analysis1.get("候选逻辑模型", []):
        for f in t.get("字段", []):
            pairs.add((t.get("表名"), f.get("字段名")))
            names.add(f.get("字段名"))
    return pairs, names


def _table_names(analysis2):
    """说明书/schema 中的表名集合。"""
    names = set()
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        names.add(t["表名"])
    return names


def _validate_spec_fields(structure, analysis1, analysis2, errors):
    """说明书字段必须存在于确认逻辑模型。"""
    _, model_names = _model_fields(analysis1)
    for f in analysis2["数据库说明书"]["字段说明与用户说法映射"]:
        fname = f.get("字段名")
        if fname and fname not in model_names:
            errors.append(_error(
                "SPEC_FIELD_UNKNOWN",
                f"字段不存在: 说明书字段「{fname}」不在确认逻辑模型中",
                f"说明书.字段[{fname}]",
            ))


def _validate_metrics(analysis2, analysis1, errors):
    _, model_names = _model_fields(analysis1)
    for m in analysis2["数据库说明书"].get("指标计算规则", []):
        for f in m.get("涉及字段", []):
            if f not in model_names:
                errors.append(_error(
                    "METRIC_UNKNOWN_FIELD",
                    f"指标引用未知字段: 指标「{m.get('指标名')}」涉及字段「{f}」不存在",
                    f"说明书.指标[{m.get('指标名')}]",
                ))


def _validate_relations(structure, analysis1, analysis2, errors):
    """说明书表关系与 schema 表关系一致，且关联表存在于表清单。"""
    schema_tables = _table_names(analysis2)
    schema_rels = set()
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        for r in t.get("表关系", []):
            schema_rels.add((t["表名"], r.get("关联表")))
    for r in analysis2["数据库说明书"].get("表关系", []):
        tname = r.get("表名")
        rel_table = r.get("关联表")
        if rel_table and rel_table not in schema_tables:
            errors.append(_error(
                "RELATION_TABLE_UNKNOWN",
                f"表关系引用了不存在的表: {rel_table}",
                f"说明书.表关系[{tname}]",
            ))
            continue
        if (tname, rel_table) not in schema_rels:
            errors.append(_error(
                "RELATION_INCONSISTENT",
                f"表关系不一致: 说明书「{tname}→{rel_table}」未在 schema 表关系中出现",
                f"说明书.表关系[{tname}]",
            ))


def _validate_chunks(analysis2, chunks, errors):
    """Chunk 与说明书一致性：topic 必须存在于 analysis2 检索Chunk；元数据指向的说明书存在。"""
    analysis2_topics = {c["topic"] for c in analysis2.get("检索Chunk", [])}
    for chunk in chunks or []:
        topic = chunk.get("topic")
        if topic and topic not in analysis2_topics:
            errors.append(_error(
                "CHUNK_TOPIC_MISMATCH",
                f"Chunk 与说明书不一致: topic「{topic}」不在分析2 检索Chunk 中",
                f"chunks[{topic}]",
            ))
        rel = chunk.get("关联说明书")
        if rel and rel != "database-spec.md":
            errors.append(_error(
                "CHUNK_SPEC_LINK",
                f"Chunk 关联说明书异常: {rel}",
                f"chunks[{topic}]",
            ))


def _validate_chunk_purity(analysis2, errors):
    """Chunk 纯净性：内容不得出现 schema 细节关键词。"""
    for c in analysis2.get("检索Chunk", []):
        content = c.get("内容") or ""
        for kw in SCHEMA_DETAIL_KEYWORDS:
            if kw.lower() in content.lower():
                errors.append(_error(
                    "CHUNK_SCHEMA_DETAIL",
                    f"Chunk 含 schema 细节: topic「{c.get('topic')}」内容出现「{kw}」",
                    f"检索Chunk[{c.get('topic')}]",
                ))
                break


def _validate_column_constraints(analysis2, errors):
    """schema 列约束合法性：长度/精度/标度正整数、索引枚举合法（warning 不阻塞）。"""
    valid_index = {"none", "index", "unique"}
    for t in analysis2.get("数据库schema与入库材料", {}).get("tables", []):
        for c in t.get("columns", []):
            fname = c.get("字段名")
            for field in ("长度", "精度", "标度"):
                if field not in c:
                    continue
                v = c[field]
                if v is None or (not isinstance(v, int) or isinstance(v, bool) or v <= 0):
                    errors.append(_warning(
                        "CONSTRAINT_INVALID",
                        f"字段约束非法: {fname}.{field}={v!r}（应为正整数，不适用时省略该键）",
                        f"schema.columns[{fname}]",
                    ))
            idx = c.get("索引")
            if idx is not None and idx not in valid_index:
                errors.append(_warning(
                    "CONSTRAINT_INVALID",
                    f"索引标记非法: {fname}.索引={idx!r}（应为 none/index/unique）",
                    f"schema.columns[{fname}]",
                ))


def validate(structure, analysis1, analysis2, chunks=None):
    errors = []
    _validate_spec_fields(structure, analysis1, analysis2, errors)
    _validate_metrics(analysis2, analysis1, errors)
    _validate_relations(structure, analysis1, analysis2, errors)
    _validate_chunks(analysis2, chunks, errors)
    _validate_chunk_purity(analysis2, errors)
    _validate_column_constraints(analysis2, errors)
    return errors


def render_final_report(structure, analysis2, errors, rounds=0):
    """最终校验报告.md 内容。"""
    lines = [
        "# 校验报告",
        "",
        f"- 数据集文件: {structure['file']['name']}",
        f"- 一致性修正轮次: {rounds} / {MAX_ASSET_CORRECTION_ROUNDS}",
        f"- 错误数: {sum(1 for e in errors if e['severity'] == 'error')}",
        f"- 警告数: {sum(1 for e in errors if e['severity'] == 'warning')}",
        "",
    ]
    if not errors:
        lines.append("知识资产一致性校验通过，全部内容与确认逻辑模型一致。")
    else:
        lines.append("知识资产一致性校验失败，错误清单：")
        for e in errors:
            lines.append(f"- [{e['severity'].upper()}] {e['code']}: {e['message']}（位置: {e['path'] or '—'}）")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="阶段五：知识资产一致性校验")
    ap.add_argument("--structure", required=True)
    ap.add_argument("--analysis1", required=True)
    ap.add_argument("--analysis2", required=True)
    ap.add_argument("--chunks-dir", help="chunks 根目录（可选，读取 chunk.json 集合）")
    ap.add_argument("--out", help="最终校验报告输出路径（可选）")
    args = ap.parse_args(argv)

    structure = common.load_json(args.structure)
    analysis1 = common.load_json(args.analysis1)
    analysis2 = common.load_json(args.analysis2)

    chunks = None
    if args.chunks_dir and os.path.isdir(args.chunks_dir):
        chunks = []
        for root, _dirs, files in os.walk(args.chunks_dir):
            for fn in files:
                if fn == "chunk.json":
                    chunks.append(common.load_json(os.path.join(root, fn)))

    errors = validate(structure, analysis1, analysis2, chunks)
    report = render_final_report(structure, analysis2, errors)

    if args.out:
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"最终校验报告已写入: {args.out}")

    has_error = any(e["severity"] == "error" for e in errors)
    print(f"一致性校验: {sum(1 for e in errors)} 条（error={sum(1 for e in errors if e['severity'] == 'error')}）")
    return 1 if has_error else 0


if __name__ == "__main__":
    sys.exit(main())
