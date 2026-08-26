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
from scripts.hierarchy import draft_errors
from scripts.validate_logical import _split_join_key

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
    """说明书字段必须存在于确认逻辑模型（层级表字段用草案中文列名校验）。"""
    _, model_names = _model_fields(analysis1)
    draft_names = set()
    for sheet in structure.get("sheets", []):
        h = sheet.get("hierarchy")
        if not h:
            continue
        d = h["draft"]
        draft_names.update(c["字段名"] for c in d["groups_columns"] + d["detail_columns"])
    for f in analysis2["数据库说明书"]["字段说明与用户说法映射"]:
        fname = f.get("字段名")
        # 层级表：说明书字段名 = 草案中文列名（analysis1 英文名不可用，
        # 二者不同源会导致问答 SQL 引用不存在的列）
        if fname and draft_names and fname in draft_names:
            continue
        if fname and fname not in model_names:
            errors.append(_error(
                "SPEC_FIELD_UNKNOWN",
                f"字段不存在: 说明书字段「{fname}」不在确认逻辑模型中",
                f"说明书.字段[{fname}]",
            ))


def _validate_metrics(analysis2, analysis1, errors, structure=None):
    _, model_names = _model_fields(analysis1)
    draft_names = set()
    if structure:
        for sheet in structure.get("sheets", []):
            h = sheet.get("hierarchy")
            if not h:
                continue
            d = h["draft"]
            draft_names.update(c["字段名"] for c in d["groups_columns"] + d["detail_columns"])
    for m in analysis2["数据库说明书"].get("指标计算规则", []):
        for f in m.get("涉及字段", []):
            # 层级表：指标涉及字段用草案中文列名（analysis1 英文名不可用）
            if draft_names and f in draft_names:
                continue
            if f not in model_names:
                errors.append(_error(
                    "METRIC_UNKNOWN_FIELD",
                    f"指标引用未知字段: 指标「{m.get('指标名')}」涉及字段「{f}」不存在",
                    f"说明书.指标[{m.get('指标名')}]",
                ))


def _validate_relations(structure, analysis1, analysis2, errors):
    """说明书表关系与 schema 表关系一致（含关联键），且关联表存在于表清单。"""
    schema_tables = _table_names(analysis2)
    schema_rels = set()
    schema_keys: dict = {}
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        for r in t.get("表关系", []):
            schema_rels.add((t["表名"], r.get("关联表")))
            schema_keys[(t["表名"], r.get("关联表"))] = r.get("关联字段")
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
            continue
        # P0-1：说明书与 schema 两处都填写了关联键时必须一致
        spec_key = r.get("关联字段")
        schema_key = schema_keys.get((tname, rel_table))
        if spec_key and schema_key and spec_key != schema_key:
            errors.append(_error(
                "RELATION_JOIN_KEY_INCONSISTENT",
                f"表关系关联键不一致: 说明书「{tname}→{rel_table}」为「{spec_key}」，schema 为「{schema_key}」",
                f"说明书.表关系[{tname}]",
            ))

    # P1-7：schema 表关系关联键两侧字段必须真实存在于最终 schema 列
    # （analysis1 的 REL_FIELD_UNKNOWN 只覆盖逻辑模型；此处是物理列的最后一道闸门，
    #  防止编造/带前缀的关联键流入说明书误导 SQL JOIN 生成）
    schema_cols: dict = {}
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        schema_cols[t["表名"]] = {c.get("字段名") for c in t.get("columns", [])}
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        for r in t.get("表关系", []):
            key = r.get("关联字段")
            if not key:
                continue
            lhs, rhs = _split_join_key(key)
            local_cols = schema_cols.get(t["表名"], set())
            rel_cols = schema_cols.get(r.get("关联表"), set())
            for f in lhs:
                if f and f not in local_cols:
                    errors.append(_error(
                        "REL_KEY_COLUMN_UNKNOWN",
                        f"表关系关联键「{key}」本表侧字段在 schema 中不存在: {f}",
                        f"schema.tables[{t['表名']}].表关系",
                    ))
            for f in rhs:
                if f and f not in rel_cols:
                    errors.append(_error(
                        "REL_KEY_COLUMN_UNKNOWN",
                        f"表关系关联键「{key}」关联表「{r.get('关联表')}」侧字段在 schema 中不存在: {f}",
                        f"schema.tables[{t['表名']}].表关系",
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


def _validate_enum_consistency(structure, analysis2, errors):
    """说明书列的枚举值文档化：若结构描述中有枚举值（parse 截断到 MAX_PARSE_ENUM_VALUES）但说明中未提及，warning。"""
    # 构建 (Sheet名, 列名) → 枚举值 的快速查找表
    struct_fields: dict[str, list] = {}  # key: "Sheet.列名"
    for sheet in structure.get("sheets", []):
        sname = sheet.get("name", "")
        fields = sheet.get("fields", {})
        for col in sheet.get("columns", []):
            cname = col.get("name", "")
            enum_vals = fields.get(cname, {}).get("枚举值", [])
            if enum_vals and len(enum_vals) <= 50:
                struct_fields[f"{sname}.{cname}"] = [str(v) for v in enum_vals]

    for t in analysis2.get("数据库schema与入库材料", {}).get("tables", []):
        for c in t.get("columns", []):
            src_sheet = c.get("来源Sheet", "")
            src_col = c.get("源列", "")
            if not src_col:
                continue
            # 先按 "Sheet.列名" 精确匹配，再按纯列名匹配
            key = f"{src_sheet}.{src_col}"
            actual_enums = struct_fields.get(key)
            if actual_enums is None:
                # 尝试纯列名匹配（兼容部分列名写法不一致）
                for k, v in struct_fields.items():
                    if k.endswith(f".{src_col}"):
                        actual_enums = v
                        break
            if not actual_enums:
                continue

            col_desc = c.get("说明", "")
            # 检查至少一半枚举值是否出现在说明中（容忍列名隐含语义）
            mentioned = sum(1 for v in actual_enums if v in col_desc)
            threshold = max(1, len(actual_enums) // 2)
            if mentioned < threshold:
                sample = "、".join(actual_enums[:6])
                errors.append(_warning(
                    "ENUM_NOT_DOCUMENTED",
                    f"列「{src_col}」有 {len(actual_enums)} 个枚举值未在说明中充分体现"
                    f"（提及 {mentioned}/{len(actual_enums)}），示例: {sample}",
                    f"schema.columns[{c.get('字段名')}]",
                ))


def _extract_domain_hints(structure):
    """从结构描述的列名中提取该数据集的领域线索（单位/时间/范围维度）。

    不硬编码具体领域词 —— 每个 Excel 的列名括号后缀（如 "金额(万元)"、"输气量(万方)"）
    就是该数据集自己的"词典"。校验时用这些线索判断指标的统计口径是否说清楚了。
    通用模式（数字+年月日、同比/环比 等）作为补充，不依赖领域假设。
    """
    import re

    unit_hints: set[str] = set()   # 从列名括号提取的单位候选
    time_hints: set[str] = set()   # 从列名提取的时间粒度候选
    scope_cols: list[str] = []     # 看起来像维度/范围的列名

    for sheet in structure.get("sheets", []):
        for col in sheet.get("columns", []):
            name = col.get("name", "").strip()
            if not name:
                continue

            # ① 括号内内容 → 单位 / 时间粒度
            for m in re.finditer(r'[（(]([^)）]+)[)）]', name):
                hint = m.group(1)
                if re.search(r'[年月日季期]', hint):
                    time_hints.add(hint)
                else:
                    unit_hints.add(hint)

            # ② 列名本身的模式
            # 金额/费用/收入类列 → 单位通常是"元"系
            if re.search(r'(金额|费用|收入|成本|支出|价格|售价|单价|总价|利润|亏损|预算|目标|额度|授信)', name):
                unit_hints.add("元")  # 通用计量基准

            # 日期/时间类列名 → 时间粒度线索
            if re.search(r'(日期|时间|年月|年份|月份|季度|年度|上报|统计)', name):
                time_hints.add(name)

            # 维度列 → 统计范围线索
            if re.search(r'(省份|城市|区域|地区|行业|部门|渠道|类型|品类|状态|等级|类别)', name):
                scope_cols.append(name)

    return unit_hints, time_hints, scope_cols


def _validate_statistical_clarity(structure, analysis2, errors):
    """指标统计口径应有时间/范围/单位说明（warning 级启发式检查）。

    从 Excel 列名自适应提取领域关键词（括号后缀如 "金额(万元)"），
    不依赖硬编码的领域词表，适配任意业务数据集。
    """
    import re

    unit_hints, time_hints, scope_cols = _extract_domain_hints(structure)

    # ── 通用模式（不依赖领域假设） ──
    # 时间：数字+年月日（如 2023年/12月）、同比/环比/截止/统计周期
    _TIME_GENERIC_RX = re.compile(r'\d{2,4}[年月日]')
    _TIME_GENERIC_KW = ("同比", "环比", "截止", "统计周期", "时间段", "起止", "YTD", "本期", "同期")
    # 范围：统计口径/覆盖/汇总/所有/全部/不含/合计
    _SCOPE_GENERIC_KW = ("统计口径", "统计范围", "覆盖", "不含", "合计", "汇总", "所有", "全部")

    metrics = analysis2.get("数据库说明书", {}).get("指标计算规则", [])
    for m in metrics:
        name = m.get("指标名", "")
        formula = m.get("计算规则", "") or ""
        desc = m.get("说明", "") or ""
        combined = f"{name} {formula} {desc}"

        # ── 时间 ──
        # 数据集提取的时间词 + 通用时间词 + 数字年月日模式
        time_kw_match = any(kw in combined for kw in time_hints | set(_TIME_GENERIC_KW))
        has_time = time_kw_match or bool(_TIME_GENERIC_RX.search(combined))

        # ── 范围 ──
        # 数据集提取的维度列名 + 通用范围词
        scope_kw = set(_SCOPE_GENERIC_KW) | set(scope_cols)
        # 指标名含"按"+"维度"（如 "按区域统计"）也认为有范围，但单字"按"不单独算
        has_scope = any(kw in combined for kw in scope_kw) or bool(re.search(r'按[^\s，,。.]{2,}', combined))

        # ── 单位 ──
        # 数据集提取的单位词（列名括号内）+ "元"作为货币基准
        # 指标名本身含 率/比/度/数/量/额/值 则默认有隐含单位语义，放宽要求
        unit_kw = unit_hints | {"元", "%", "个", "条", "笔", "次", "家", "户", "件",
                  "吨", "万吨", "公斤", "克", "千克", "公里", "千米", "米", "厘米",
                  "升", "毫升", "立方米", "平方米", "亩", "公顷",
                  "小时", "分钟", "秒", "天", "周", "月", "年",
                  "人", "人次", "万元", "亿元", "计量单位", "单位"}
        has_unit = any(kw in combined for kw in unit_kw)
        # 率/比/指数类指标天然不需要显式单位（增长率=%、比率=无量纲）
        unit_needed = not re.search(r'(率|比|指数|系数|倍数|占比|百分比)', name)
        # 额/值/量/收入/成本/利润 类指标应有单位
        unit_important = bool(re.search(r'(额|收入|成本|利润|费用|值|量|金额)', name))

        checks = [
            ("STAT_TIME_MISSING", has_time,
             f"缺乏统计时间范围（如 {'/'.join(sorted(time_hints)[:3]) if time_hints else '2023年/月度/同期'} 等）"),
            ("STAT_SCOPE_MISSING", has_scope,
             f"缺乏统计口径范围（如 全国/分区域/按{'/'.join(sorted(scope_cols)[:2]) if scope_cols else '行业'} 等）"),
        ]
        for code, ok, msg in checks:
            if not ok:
                errors.append(_warning(code, f"指标「{name}」{msg}", f"说明书.指标[{name}]"))

        # 单位检查单独处理：率/比/指数类不要求单位，额/值/量类必须有
        if not has_unit and unit_needed:
            level = "error" if unit_important else "warning"
            hint = "、".join(sorted(unit_hints)[:3]) if unit_hints else "万元/吨/公里"
            errors.append({
                "severity": level, "code": "STAT_UNIT_MISSING",
                "message": f"指标「{name}」缺乏计量单位（如 {hint} 等）",
                "path": f"说明书.指标[{name}]",
            })


def validate(structure, analysis1, analysis2, chunks=None):
    errors = []
    degraded = common.is_analysis2_degraded(analysis2)
    _validate_spec_fields(structure, analysis1, analysis2, errors)
    _validate_metrics(analysis2, analysis1, errors, structure=structure)
    if not degraded:
        # 降级模式（步骤C失败跳过，无 schema 键）：表关系与层级表结构一致性
        # 校验无可校验对象，跳过（draft_errors 对空 tables 会误报 HIER_* 错误）
        _validate_relations(structure, analysis1, analysis2, errors)
    _validate_chunks(analysis2, chunks, errors)
    _validate_chunk_purity(analysis2, errors)
    _validate_column_constraints(analysis2, errors)
    _validate_enum_consistency(structure, analysis2, errors)
    _validate_statistical_clarity(structure, analysis2, errors)
    # 层级表结构一致性（spec §5.2 强制校验：表集合必须与程序草案一致）
    # M7：draft_errors 内部已遍历全部 sheet——单次调用，多层级 sheet 不重复报错
    if not degraded:
        hier_errors = draft_errors(structure, analysis2["数据库schema与入库材料"].get("tables", []))
        errors.extend(hier_errors)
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
    if common.is_analysis2_degraded(analysis2):
        # 降级说明作 header 行（不混入 error/warning 清单，避免被修正循环误消费）
        lines.append("- 降级模式：数据库schema与入库材料缺失（步骤C未通过），"
                     "表关系/schema 相关校验已跳过；缺 database_schema.json，"
                     "入库/落地/向量化不可用。")
        lines.append("")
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
    ap.add_argument("--round", type=int, default=1, help="修正轮次（用于报告标题）")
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
    report = render_final_report(structure, analysis2, errors, args.round)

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
