# -*- coding: utf-8 -*-
"""阶段四：知识资产生成与渲染（Task 5）。

输入：最终确认的结构描述.json + analysis1.json + analysis2.json
输出（output/<uuid>/ 下）：
  database-spec.md         说明书人读版
  database_metadata.json   说明书 LLM 版（与 md 同源）
  database_schema.json     建表定义 + 源列↔库字段↔类型/单位/清洗映射（支持表不存在则创建）
  assets-index.json        材料对应关系索引
  chunks/<topic>/chunk.json 检索 Chunk（仅 JSON）
  校验报告.md / 处理报告.md
渲染是确定性的，重复执行会覆盖（校验报告除外）；chunks 目录会清理 analysis2 中不存在的孤儿 topic。

名称契约：--name 传数据集内部标识（uuid，16 位小写 hex）——输出目录、schema 名、
chunk dataset_id 全部用它（不再 normalize）；--dataset-name 传中文展示名——说明书
「数据集」标题、database_name 字段、索引「数据集」用它（datasets-mapping 查询按中文名）。
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime

from scripts import common, db_utils
from scripts.validate_logical import corrected_total_rows

# 输出资产清单（断点续跑判定）
ASSET_FILES = [
    "database-spec.md",
    "database_metadata.json",
    "database_schema.json",
    "assets-index.json",
    "校验报告.md",
    "处理报告.md",
]

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

# 资产输出根：仓库根下的 data/knowledge-assets
# 目录链：scripts/ -> skill根(excel-smart-qa) -> skills/ -> .opencode/ -> 仓库根
_SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_SKILL_ROOT)))
DEFAULT_ASSET_OUTPUT = os.path.join(REPO_ROOT, "data", "knowledge-assets")

MAX_ENUM_VALUES = 200  # 说明书注入枚举值上限；超过截断并标注


def _load_template(name):
    with open(os.path.join(TEMPLATE_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


# ---- 渲染逻辑（纯函数，便于单测）----

def _build_enum_map(structure, analysis2):
    """构建 字段名 → 枚举值列表 映射。

    返回 (enum_map, totals): enum_map 为 {字段名: [值...]}(截断到 MAX_ENUM_VALUES);
    totals 为 {字段名: 全量去重数}(仅截断字段有)——渲染时标注「共N个,仅展示前200」,
    让 LLM 知道取值可能不全,应走 ILIKE 兜底。
    实体类字段(站名/名称/公司等)纳入;仍跳过纯数字/日期/编号/ID 等噪音列。
    """
    noise_cols = ("ID", "编号", "日期", "备注", "时间", "价格", "金额",
                  "成本", "额度", "数量", "目标", "单位", "未命名列")  # 「名称」已移除
    col_enums = {}
    col_totals = {}
    for sheet in structure.get("sheets", []):
        for col in sheet.get("columns", []):
            cname = col["name"]
            if any(n in cname for n in noise_cols):
                continue
            enum = sheet.get("fields", {}).get(cname, {}).get("枚举值") or []
            biz = []
            for v in enum:
                s = str(v).strip()
                if not s or s.isdigit():
                    continue
                if len(s) >= 4 and s[:4].isdigit():
                    continue  # 日期/年份
                if s not in biz:
                    biz.append(s)
            if len(biz) > 1:
                col_enums[cname] = biz[:MAX_ENUM_VALUES]
                # 达到上限即可能被 parse 截断(parse 上限=200 与 render 相同,
                # 故用「>=」而非「>」): 总数用 fields 的 unique_count(无上限的全量去重数)
                if len(biz) >= MAX_ENUM_VALUES:
                    col_totals[cname] = (sheet.get("fields", {}).get(cname, {})
                                         .get("unique_count")) or len(biz)
    if not col_enums:
        return {}, {}
    field_enums = {}
    field_totals = {}
    for t in analysis2.get("数据库schema与入库材料", {}).get("tables", []):
        for c in t.get("columns", []):
            src = c.get("源列")
            if src in col_enums:
                field_enums.setdefault(c.get("字段名"), [])
                for v in col_enums[src]:
                    if v not in field_enums[c.get("字段名")]:
                        field_enums[c.get("字段名")].append(v)
                if src in col_totals:
                    field_totals[c.get("字段名")] = col_totals[src]
    return field_enums, field_totals


def _render_database_spec_md(analysis2, enum_map=None, totals=None, dataset_name=None):
    """说明书人读版 Markdown（双语：中文 + English）。

    enum_map: {字段名: [枚举值...]}——附加到字段说明，让 LLM 生成 SQL 时
    能看到真实取值（如产品类别=网络设备/软件产品），避免用错枚举值。
    totals: {字段名: 全量去重数}——仅截断字段有；标注「共N个,仅展示前200,可能不全」。
    dataset_name: 中文数据集名，用于从 datasets-mapping.json 获取英文映射。
    """
    enum_map = enum_map or {}
    spec = analysis2["数据库说明书"]

    # 获取双语映射
    en_name = ""
    desc_en = ""
    if dataset_name:
        mapping = db_utils.load_dataset_mapping().get(dataset_name, {})
        en_name = mapping.get("en", db_utils.dataset_name_en(dataset_name) or "")
        desc_en = mapping.get("description_en", "")

    lines = [
        "# 数据库说明书 / Database Specification",
        "",
        "## 数据集 / Dataset",
        "",
        f"- 中文名：{dataset_name or spec.get('数据集', '')}",
    ]
    if en_name:
        lines.append(f"- English: {en_name}")
    if desc_en:
        lines.append(f"- Description: {desc_en}")
    lines += ["", "## 整体说明 / Overview", "", spec["整体说明"], ""]
    if desc_en:
        lines += [desc_en, ""]

    lines += ["## 表清单与粒度 / Table Inventory", ""]
    for t in spec["表清单与粒度"]:
        t_desc_en = t.get("表说明_en", "")
        desc_line = f"- {t['表名']}：{t['表说明']}"
        if t_desc_en:
            desc_line += f" / {t_desc_en}"
        desc_line += f"（粒度：{t['粒度']}）"
        lines.append(desc_line)
    lines.append("")

    lines += [
        "## 字段说明与用户说法映射 / Field Descriptions & User Terminology",
        "",
        "| 表名 Table | 字段名 Field | 字段说明 Description | 用户说法 User Terms | 单位 Unit |",
        "|------------|-------------|----------------------|---------------------|-----------|",
    ]
    for f in spec["字段说明与用户说法映射"]:
        unit = f.get("单位") or "—"
        desc = f["字段说明"]
        desc_en = f.get("字段说明_en", "")
        if desc_en:
            desc += f" / {desc_en}"
        enums = enum_map.get(f["字段名"])
        if enums:
            total = (totals or {}).get(f["字段名"])
            if total:
                desc += f"（取值：{'、'.join(enums)}，共{total}个，仅展示前{MAX_ENUM_VALUES}个，可能不全）"
            else:
                desc += f"（取值：{'、'.join(enums)}）"
        lines.append(
            f"| {f['表名']} | {f['字段名']} | {desc} | {'、'.join(f['用户说法'])} | {unit} |"
        )
    lines.append("")

    lines.append("## 表关系")
    lines.append("")
    if spec["表关系"]:
        for r in spec["表关系"]:
            lines.append(f"- {r['表名']} → {r['关联表']}（{r['关联方式']}）：{r['说明']}")
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 指标计算规则")
    lines.append("")
    if spec["指标计算规则"]:
        for m in spec["指标计算规则"]:
            lines.append(f"- {m['指标名']}：{m['计算规则']}（涉及字段：{'、'.join(m['涉及字段'])}）")
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 字段分类")
    lines.append("")
    for c in spec["字段分类"]:
        lines.append(f"- {c['字段名']}：{c['分类']}")
    lines.append("")

    lines.append("## 统计口径")
    lines.append("")
    if spec["统计口径"]:
        for s in spec["统计口径"]:
            lines.append(f"- {s['口径名']}：{s['说明']}")
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 特殊数据处理")
    lines.append("")
    for d in spec["特殊数据处理"]:
        lines.append(f"- {d['说明']}")
    lines.append("")

    lines.append("## 时间字段")
    lines.append("")
    for t in spec["时间字段"]:
        lines.append(f"- {t['字段名']}（{t['类型']}，格式 {t['格式']}）")
    lines.append("")

    lines.append("## 业务词映射")
    lines.append("")
    for b in spec["业务词映射"]:
        lines.append(f"- {b['业务词']} → {b['标准说法']}")
    lines.append("")

    lines.append("## SQL生成规则")
    lines.append("")
    for s in spec["SQL生成规则"]:
        lines.append(f"- {s['场景']}：{s['规则']}")
    lines.append("")
    return "\n".join(lines)


# 合法 SQL 标识符：中文/字母/数字/下划线（不含空白、分号、引号、注释符等注入字符）
_SQL_IDENTIFIER_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9_]+$")


def _safe_identifier(name, label="标识符"):
    """校验 SQL 标识符合法性；非法则抛 ValueError（防止注入进入建表 SQL）。"""
    if not isinstance(name, str) or not _SQL_IDENTIFIER_RE.match(name):
        raise ValueError(f"非法 {label}: {name!r}（仅允许中文/字母/数字/下划线）")
    return name


def _type_with_constraint(col, warnings):
    """字段类型 + 长度/精度约束；缺约束回退默认并记警告。"""
    ftype = col["字段类型"]
    if ftype == "VARCHAR":
        length = col.get("长度")
        if isinstance(length, int) and length > 0:
            return f"VARCHAR({length})"
        warnings.append(f"字段「{col.get('字段名')}」缺 VARCHAR 长度，回退 VARCHAR(255)")
        return "VARCHAR(255)"
    if ftype == "DECIMAL":
        precision = col.get("精度")
        scale = col.get("标度")
        if isinstance(precision, int) and precision > 0 and isinstance(scale, int) and scale >= 0:
            return f"DECIMAL({precision},{scale})"
        warnings.append(f"字段「{col.get('字段名')}」缺 DECIMAL 精度/标度，回退 DECIMAL(18,2)")
        return "DECIMAL(18,2)"
    return ftype


def _render_create_sql_with_warnings(table):
    """生成 CREATE TABLE 语句并收集约束回退警告与附加索引语句。

    返回 (sql, extras)：
    - sql: CREATE TABLE IF NOT EXISTS 语句（主键/UNIQUE 列级，索引=index 不放列级）
    - extras: 附加语句列表（索引=index 生成独立 CREATE INDEX；约束回退警告为 str）
    其中 extras 中 str 为回退警告，dict 为 {type: "index", stmt: "CREATE INDEX ..."}。
    """
    table_name = _safe_identifier(table["表名"], "表名")
    warnings = []
    col_defs = []
    index_statements = []
    for c in table["columns"]:
        col_name = _safe_identifier(c["字段名"], "字段名")
        parts = [col_name, _type_with_constraint(c, warnings)]
        if c.get("是否可空") is False:
            parts.append("NOT NULL")
        if c.get("主键"):
            parts.append("PRIMARY KEY")
        elif c.get("索引") == "unique":
            parts.append("UNIQUE")
        elif c.get("索引") == "index":
            # 独立 CREATE INDEX（列级 INDEX 非标准语法）
            idx_name = f"idx_{table_name}_{col_name}"
            index_statements.append(
                {"type": "index", "stmt": f"CREATE INDEX IF NOT EXISTS {idx_name} ON {table_name} ({col_name});"}
            )
        col_defs.append(" ".join(parts))
    sql = "CREATE TABLE IF NOT EXISTS " + table_name + " (\n  " + ",\n  ".join(col_defs) + "\n);"
    return sql, warnings + index_statements


def _render_create_sql(table):
    """生成 CREATE TABLE IF NOT EXISTS 语句（支持表不存在则创建；标识符经校验）。"""
    sql, _warnings = _render_create_sql_with_warnings(table)
    return sql


def _render_database_schema(analysis2, dataset_name, cleaning_rules):
    """database_schema.json：建表定义 + 源列↔库字段↔类型/单位/清洗映射。"""
    tables = []
    warnings = []
    index_sql = []
    for t in analysis2["数据库schema与入库材料"]["tables"]:
        sql, extras = _render_create_sql_with_warnings(t)
        for e in extras:
            if isinstance(e, dict) and e.get("type") == "index":
                index_sql.append(e["stmt"])
            else:
                warnings.append(e)
        tables.append({
            "表名": t["表名"],
            "表说明": t["表说明"],
            "create_sql": sql,
            "columns": t["columns"],
            "表关系": t["表关系"],
        })
    return {
        "database_name": dataset_name,
        "tables": tables,
        "清洗规则": cleaning_rules,
        "导入说明": "入库程序应按「表不存在则创建」逻辑执行建表与入库（create_sql 已含 CREATE TABLE IF NOT EXISTS；索引语句需在建表后执行）。",
        "索引语句": index_sql,
        "schema约束回退警告": warnings,
    }


def _render_index(analysis2, source_excel, name, dataset_name=None):
    """assets-index.json：来源Excel↔Chunk↔说明书↔schema 映射。

    name: 数据集内部标识（uuid）——dataset_id（顶层与每个 chunk）用它；
    dataset_name: 中文展示名——「数据集」字段用它（缺省回退为 name）。
    """
    return {
        "dataset_id": name,
        "数据集": dataset_name or name,
        "来源Excel": source_excel,
        "说明书": "database-spec.md",
        "说明书LLM版": "database_metadata.json",
        "schema": "database_schema.json",
        "chunks": [
            {"topic": c["topic"], "标题": c["标题"], "文件": f"chunks/{c['topic']}/chunk.json",
             "dataset_id": name}
            for c in analysis2["检索Chunk"]
        ],
        "说明": "将来可基于此索引将各材料入库或写入向量库。",
    }


def _clean_chunk_meta(chunk, source_excel):
    """Chunk 元数据：携带来源 Excel 与关联说明书（内容保持业务描述）。"""
    return {
        "topic": chunk["topic"],
        "标题": chunk["标题"],
        "内容": chunk["内容"],
        "用途说明": chunk.get("用途说明", ""),
        "来源Excel": source_excel,
        "关联说明书": "database-spec.md",
    }


def _cleaning_rules_map(analysis2):
    """清洗规则映射（源列↔库字段↔清洗）。"""
    return [
        {
            "表名": r["表名"],
            "字段名": r["字段名"],
            "规则": r["规则"],
            "说明": r["说明"],
        }
        for r in analysis2["数据库schema与入库材料"].get("清洗规则", [])
    ]


def render(structure, analysis1, analysis2, output_dir, name, dataset_name=None):
    """执行全部渲染，返回 database_metadata.json 对象（便于测试与 SKILL 复用）。

    name: 数据集内部标识（uuid）——输出目录/chunk dataset_id 用它；
    dataset_name: 中文展示名——说明书「数据集」标题/database_name/索引「数据集」
    用它（缺省回退为 name）。
    """
    out_root = os.path.join(output_dir, name)
    os.makedirs(out_root, exist_ok=True)

    display_name = dataset_name or name
    source_excel = structure["file"]["name"]
    # 构建 字段名 → 枚举值 映射（通用：按 Excel 列名匹配字段，供说明书注入）
    enum_map, totals = _build_enum_map(structure, analysis2)
    spec_md = _render_database_spec_md(analysis2, enum_map, totals=totals,
                                       dataset_name=display_name)
    metadata = analysis2["数据库说明书"]
    cleaning_rules = _cleaning_rules_map(analysis2)
    schema = _render_database_schema(analysis2, display_name, cleaning_rules)
    index = _render_index(analysis2, source_excel, name, display_name)

    # 资产文件总是覆盖写入（确定性渲染，analysis2 修正后必须同步）
    assets = {
        "database-spec.md": spec_md,
        "database_metadata.json": json.dumps(metadata, ensure_ascii=False, indent=2),
        "database_schema.json": json.dumps(schema, ensure_ascii=False, indent=2),
        "assets-index.json": json.dumps(index, ensure_ascii=False, indent=2),
    }
    for fname, content in assets.items():
        path = os.path.join(out_root, fname)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    # 清理孤儿 chunk：删除 analysis2["检索Chunk"] 中不存在的 topic 目录
    chunks_dir = os.path.join(out_root, "chunks")
    if os.path.exists(chunks_dir):
        expected_topics = {c["topic"] for c in analysis2["检索Chunk"]}
        for entry in os.listdir(chunks_dir):
            entry_path = os.path.join(chunks_dir, entry)
            if os.path.isdir(entry_path) and entry not in expected_topics:
                shutil.rmtree(entry_path)
                print(f"已清理孤儿 chunk: chunks/{entry}")

    # Chunk（每 topic 独立目录，总是覆盖写入）
    for chunk in analysis2["检索Chunk"]:
        cdir = os.path.join(out_root, "chunks", chunk["topic"])
        os.makedirs(cdir, exist_ok=True)
        cpath = os.path.join(cdir, "chunk.json")
        with open(cpath, "w", encoding="utf-8") as f:
            json.dump(_clean_chunk_meta(chunk, source_excel), f, ensure_ascii=False, indent=2)

    # 校验报告（阶段三/五通过后的最终版；若外部已生成则复用）
    vr_path = os.path.join(out_root, "校验报告.md")
    if not os.path.exists(vr_path):
        with open(vr_path, "w", encoding="utf-8") as f:
            f.write("# 校验报告\n\n阶段三/五校验通过。\n")
    else:
        print("已存在，跳过: 校验报告.md")

    # 处理报告
    pr_path = os.path.join(out_root, "处理报告.md")
    if not os.path.exists(pr_path):
        report = render_processing_report(structure, analysis1, analysis2, display_name)
        with open(pr_path, "w", encoding="utf-8") as f:
            f.write(report)
    else:
        print("已存在，跳过: 处理报告.md")

    return {"数据库说明书": metadata}


def render_processing_report(structure, analysis1, analysis2, dataset_name, validation_ok=True, rounds=0):
    """处理报告.md：输入、阶段、修正轮次、资产清单、断点续跑状态。"""
    chunks = len(analysis2["检索Chunk"])
    lines = [
        "# 处理报告",
        "",
        f"- 数据集: {dataset_name}",
        f"- 输入文件: {structure['file']['name']}",
        f"- Sheet 数: {len(structure['sheets'])}",
        f"- 总行数: {corrected_total_rows(structure, analysis1)}",
        f"- 修正轮次: {rounds}",
        f"- 一致性校验: {'通过' if validation_ok else '失败'}",
        f"- 生成时间: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "## 输出资产",
        "",
        "- database-spec.md（说明书人读版）",
        "- database_metadata.json（说明书 LLM 版）",
        "- database_schema.json（建表定义 + 入库材料）",
        "- assets-index.json（对应关系索引）",
        f"- chunks/（{chunks} 个检索 Chunk）",
        "- 校验报告.md",
        "",
        "## 说明",
        "",
        "- 渲染是确定性的，重复执行会覆盖（校验报告除外）；chunks 目录会清理 analysis2 中不存在的孤儿 topic。",
        "- 全部产物为程序确定性渲染，未引入结构描述与分析结果之外的信息。",
        "",
    ]
    return "\n".join(lines)


def _build_parser():
    ap = argparse.ArgumentParser(description="阶段四：知识资产生成与渲染")
    ap.add_argument("--structure", required=True)
    ap.add_argument("--analysis1", required=True)
    ap.add_argument("--analysis2", required=True)
    ap.add_argument("--output", default=DEFAULT_ASSET_OUTPUT,
                    help=f"资产输出根目录（默认 {DEFAULT_ASSET_OUTPUT}）")
    ap.add_argument("--name", required=True,
                    help="数据集内部标识（uuid，16 位小写 hex）——输出目录/chunk dataset_id 用它")
    ap.add_argument("--dataset-name",
                    help="数据集展示名（中文名）——说明书「数据集」/database_name/索引「数据集」用它；缺省用 --name")
    return ap


def main(argv=None):
    args = _build_parser().parse_args(argv)

    structure = common.load_json(args.structure)
    analysis1 = common.load_json(args.analysis1)
    analysis2 = common.load_json(args.analysis2)

    metadata = render(structure, analysis1, analysis2, args.output, args.name,
                      dataset_name=args.dataset_name)
    out_root = os.path.join(args.output, args.name)

    print(f"知识资产生成完成: {out_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
