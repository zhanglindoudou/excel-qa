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

# 输出资产清单（断点续跑判定锚点；降级模式缺 database_schema.json）
def asset_files(degraded=False):
    files = [
        "database-spec.md",
        "database_metadata.json",
        "database_schema.json",
        "assets-index.json",
        "校验报告.md",
        "处理报告.md",
    ]
    if degraded:
        files.remove("database_schema.json")
    return files


#: 处理报告降级标记（写入与 marker 对比共用，防文案漂移——恢复补全后报告
#: 靠「标记与当前降级状态不符」判断刷新，否则「文件存在即跳过」会留下旧报告）
DEGRADED_REPORT_MARKER = "降级模式"

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

# 资产输出根：仓库根下的 data/knowledge-assets
# 目录链：scripts/ -> skill根(excel-smart-qa) -> skills/ -> .opencode/ -> 仓库根
_SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_SKILL_ROOT)))
DEFAULT_ASSET_OUTPUT = os.path.join(REPO_ROOT, "data", "knowledge-assets")

MAX_ENUM_VALUES = 200  # 说明书注入枚举值上限；超过截断并标注

# 哨兵：structure 该字段无「枚举判定」（旧结构）——渲染回退旧枚举映射注入
_NO_FIELD = object()

# 日期格式推断形态表（顺序即优先级；samples 各形态计数后取最多者）
_DATE_FORMAT_PATTERNS = [
    (re.compile(r"^\d{4}$"), "YYYY"),
    (re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$"), "YYYY-MM-DD"),
    (re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$"), "YYYY/MM/DD"),
    (re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日$"), "YYYY年MM月DD日"),
    (re.compile(r"^\d{4}年\d{1,2}月$"), "YYYY年MM月"),
]


def _load_template(name):
    with open(os.path.join(TEMPLATE_DIR, name), "r", encoding="utf-8") as f:
        return f.read()


# ---- 渲染逻辑（纯函数，便于单测）----

def _build_enum_map(structure, analysis2):
    """构建 字段名 → 枚举值列表 映射（旧结构兼容路径，2026-08-14 起降级）。

    返回 (enum_map, totals): enum_map 为 {字段名: [值...]}(截断到 MAX_ENUM_VALUES);
    totals 为 {字段名: 全量去重数}(仅截断字段有)——渲染时标注「共N个,仅展示前200」,
    让 LLM 知道取值可能不全,应走 ILIKE 兜底。
    实体类字段(站名/名称/公司等)纳入;仍跳过纯数字/日期/编号/ID 等噪音列。

    注意: Task 3 后字段标注改由 structure.fields「枚举判定」数据驱动
    (_build_field_annotations/_field_annotation), 本函数仅用于 fields 无
    「枚举判定」的旧结构——noise_cols 列名猜测不再是主判据, 仅作旧数据兜底。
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


def _build_field_annotations(structure, analysis2):
    """构建 字段名 → 结构字段画像 映射（仅含带「枚举判定」的列）。

    Task 3 数据驱动标注: 按 structure.fields「枚举判定」生成匹配方式标注,
    取代旧的列名黑名单(noise_cols)猜测。旧 structure(fields 无「枚举判定」)
    返回空映射 → 渲染走旧逻辑, 行为不变。

    同时把该列实际入库 DDL 类型以 `_入库类型` 键并入画像，供 _field_annotation
    判定：数值型 DDL 列（DECIMAL/NUMERIC/INT/FLOAT/DOUBLE）在库里已是纯数字，
    不得再指导 SQL 生成用 CAST(REGEXP_REPLACE) 剥单位。
    """
    col_fields = {}
    for sheet in structure.get("sheets", []):
        for col in sheet.get("columns", []):
            fd = sheet.get("fields", {}).get(col["name"])
            if isinstance(fd, dict) and fd.get("枚举判定") is not None:
                col_fields[col["name"]] = fd
    if not col_fields:
        return {}
    field_annotations = {}
    for t in analysis2.get("数据库schema与入库材料", {}).get("tables", []):
        for c in t.get("columns", []):
            src = c.get("源列")
            if src in col_fields:
                fd = dict(col_fields[src])
                ftype = c.get("字段类型")
                if isinstance(ftype, str) and ftype:
                    fd.setdefault("_入库类型", ftype)
                field_annotations.setdefault(c.get("字段名"), fd)
    return field_annotations


def _infer_date_format(samples):
    """从字段 samples(非空值)统计日期形态出现次数, 取最多者; 无匹配 → 未识别格式。

    形态表见 _DATE_FORMAT_PATTERNS: 纯年份/短横线/斜杠/中文年月日等; 平局时
    先统计到者优先(形态表顺序稳定)。
    """
    counts = {}
    for s in samples:
        s = str(s).strip()
        if not s:
            continue
        for pat, label in _DATE_FORMAT_PATTERNS:
            if pat.match(s):
                counts[label] = counts.get(label, 0) + 1
                break
    if not counts:
        return "未识别格式"
    return max(counts, key=counts.get)


def _field_annotation(fd):
    """按「枚举判定」生成字段说明标注文本; 无需标注返回 None。

    - enum: （取值：…，共N个[，含空值NULL]，用 = / IN）——N=unique_count
    - free_text: （自由文本：示例…(≤5个)，用 LIKE）
    - skip+date: （日期格式：…）——格式从 samples 推断, 推断不出标「未识别格式」
    - skip+number: （数值范围：min ~ max）——min/max 缺失省略标注
    - 其余(skip 其他类型等): 不标注
    - 带单位数值列（P0-3）：优先于枚举标注——替换「用 = / IN」误导性标注，
      提示 SQL 生成对数值比较/聚合前剥离单位；但若该列实际入库 DDL 为数值型
      （DECIMAL/NUMERIC/INT/FLOAT/DOUBLE），入库时已剥单位存纯数字，说明书不再
      指导 CAST(REGEXP_REPLACE)（对 numeric 列包装会报函数签名错误），仅标注单位。
    """
    unit = fd.get("数值单位")
    if unit:
        from scripts.unit_norm import base_unit_hint, declared_unit_is_uniformly_foldable
        # 折算列判定以「声明单位是否统一可折」为准，不依赖 draft 的 _入库类型
        # （load 阶段会把这类列强制提升为 DECIMAL，render 早于 load，故不能看 draft 类型）。
        hint = base_unit_hint(unit) if declared_unit_is_uniformly_foldable(unit) else None
        ddl = str(fd.get("_入库类型") or "").upper()
        is_numeric_ddl = any(ddl.startswith(p) for p in
                            ("DECIMAL", "NUMERIC", "INT", "FLOAT", "DOUBLE"))
        vals = [str(v) for v in (fd.get("枚举值") or [])][:5]
        val_txt = "、".join(vals) if vals else f"数字+{unit}"
        if hint:
            return (
                f"（带单位数值列：源值形如'{val_txt}'，本列在库中已统一折算为"
                f"**{hint}**基准（数值存储），查询时对裸列直接做数值比较/聚合，禁止 CAST/"
                f"REGEXP_REPLACE 剥皮。若问题用其它单位表述阈值，须先换算到{hint}"
                "再写入 SQL 字面量）"
            )
        if is_numeric_ddl:
            return (
                f"（带单位数值列：源值形如'{val_txt}'，本列在库中已按数值存储"
                f"（{ddl}），单位已在入库时剥离，数值比较/聚合直接使用裸列，"
                "禁止 CAST/REGEXP_REPLACE 包装）"
            )
        return (
            f"（带单位数值列：值形如'{val_txt}'，数值比较/聚合前必须用 "
            "CAST(REGEXP_REPLACE(列名, '[^0-9.\\-]', '', 'g') AS NUMERIC) "
            "剥离单位后再比较/聚合）"
        )


    judgement = fd.get("枚举判定")
    if judgement == "enum":
        values = [str(v) for v in (fd.get("枚举值") or [])]
        if not values:
            return None
        n = fd.get("unique_count") or len(values)
        empty = "，含空值NULL" if fd.get("含空值") else ""
        invalids = [str(v) for v in (fd.get("无效值") or [])]
        invalid_part = "，无效值：{}，统计默认排除".format("、".join(invalids)) if invalids else ""
        return "（取值：{}，共{}个{}{}，用 = / IN）".format(
            "、".join(values), n, empty, invalid_part)
    if judgement == "free_text":
        samples = [str(v) for v in (fd.get("枚举值") or [])][:5]
        if not samples:
            return None
        return "（自由文本：示例{}，用 LIKE）".format("、".join(samples))
    if judgement == "skip" and fd.get("type") == "date":
        # 只标注日期时间格式（数值范围对 SQL 生成无指导价值，用户确认不需要）
        return "（日期格式：{}）".format(_infer_date_format(fd.get("samples") or []))
    return None


def _render_database_spec_md(analysis2, enum_map=None, totals=None, annotations=None,
                             dataset_name=None, dataset_id=None):
    """说明书 Markdown（双语：中文 + English）——LLM 写 SQL 的数据库字典。

    定位：本说明书注入 SQL 生成 prompt，LLM 必须据此写出
    "schema"."表名" 完整限定 SQL——因此数据集部分**必须自述 schema uuid**
    （不能只给中文名，否则字典无法支撑脱离外部注入的 SQL 生成）。

    enum_map: {字段名: [枚举值...]}——附加到字段说明，让 LLM 生成 SQL 时
    能看到真实取值（如产品类别=网络设备/软件产品），避免用错枚举值。
    totals: {字段名: 全量去重数}——仅截断字段有；标注「共N个,仅展示前200,可能不全」。
    annotations: {字段名: 结构字段画像}——按「枚举判定」生成标注（enum 用 = / IN、
    free_text 用 LIKE、日期标格式、数字标范围）；字段在结构中有「枚举判定」即
    以判定为准（None 标注即不追加），无「枚举判定」的旧结构字段回退 enum_map 注入。
    dataset_name: 中文数据集名，用于从 datasets-mapping.json 获取英文映射。
    dataset_id: 数据集内部标识（uuid）——即 PostgreSQL schema 名，写入说明书。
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
    if dataset_id:
        # schema uuid 自述：LLM 生成 SQL 用 "schema"."表名" 限定
        lines.append(f"- 数据集ID（schema）：{dataset_id}")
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
        # unit-normalize：可折算列以「已统一折算为X基准」为准，覆盖 LLM 描述里可能残留的
        # 「需剥离单位/CAST」旧口径（该口径对已折算数值列是错的，会误导 SQL 生成）。
        from scripts.unit_norm import base_unit_hint, declared_unit_is_uniformly_foldable
        _hint = base_unit_hint(f.get("单位")) if declared_unit_is_uniformly_foldable(f.get("单位")) else None
        if _hint:
            # 剔除 LLM 描述里整段「带单位数值列…剥离单位…CAST/REGEXP_REPLACE…」旧口径。
            # 该旧口径对已折算数值列是错的，会误导 SQL 生成；用非贪婪匹配吃掉含剥皮关键字的片段。
            desc = re.sub(r"带单位数值列[：:].*?(?:剥(离|除)[^。]*?|CAST\([^)]*\)[^。]*?)(?:。）|。|$)", "", desc).strip()
            desc = re.sub(r"[，,]\s*$", "", desc).strip()
            desc += (f"（本列在库中已统一折算为{_hint}基准，查询直接对裸列做数值比较/聚合，"
                    f"禁止 CAST/REGEXP_REPLACE 剥皮；若问题用其它单位表述阈值，须先换算到{_hint}再写入 SQL 字面量）")

        fd = (annotations or {}).get(f["字段名"], _NO_FIELD)

        if fd is _NO_FIELD:
            # 旧结构（fields 无「枚举判定」）兼容：沿用枚举映射注入（列名猜测兜底）
            enums = enum_map.get(f["字段名"])
            if enums:
                total = (totals or {}).get(f["字段名"])
                if total:
                    desc += f"（取值：{'、'.join(enums)}，共{total}个，仅展示前{MAX_ENUM_VALUES}个，可能不全）"
                else:
                    desc += f"（取值：{'、'.join(enums)}）"
        else:
            # 「枚举判定」数据驱动标注（None = 判定明确无需标注，不走旧列名猜测）
            anno = _field_annotation(fd)
            if anno:
                desc += anno
        lines.append(
            f"| {f['表名']} | {f['字段名']} | {desc} | {'、'.join(f['用户说法'])} | {unit} |"
        )
    lines.append("")

    lines.append("## 表关系")
    lines.append("")
    if spec["表关系"]:
        for r in spec["表关系"]:
            key = r.get("关联字段")
            if key:
                lines.append(f"- {r['表名']} → {r['关联表']}（{r['关联方式']}，关联键：{key}）：{r['说明']}")
            else:
                lines.append(f"- {r['表名']} → {r['关联表']}（{r['关联方式']}）：{r['说明']}")
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 指标计算规则")
    lines.append("")
    if spec["指标计算规则"]:
        for m in spec["指标计算规则"]:
            # P1-6：指标「单位」字段（结构化）写入说明书，供 SQL 生成与答案格式化消费
            unit = m.get("单位")
            unit_part = f"，单位：{unit}" if unit else ""
            lines.append(f"- {m['指标名']}：{m['计算规则']}（涉及字段：{'、'.join(m['涉及字段'])}）{unit_part}")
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


def _render_hierarchy_section(hierarchies):
    """说明书「层级结构」章节（spec §5.4）：逐 sheet 输出——每个层级 sheet 一节
    （标题带 sheet 名），节内含口径 + 合计校验标注 + 重名提示（I3 多层级 list 化）。"""
    lines = ["## 层级结构", ""]
    for hier in hierarchies:
        lines.append(f"### 层级 Sheet「{hier['sheet']}」")
        lines.append(f"- 序号列：`{hier['seq_col']}`；层级关系由序号格式程序化识别（任意深度）。")
        lines.append(f"- 明细表：`{hier['detail_table']}`（叶子行，含完整路径列「路径」）。")
        lines.append(f"- 层级表：`{hier['groups_table']}`（每个上级行一行，含 `层级级别`/`父级名称`/`路径` 与上级行自身字段）。")
        drs = hier.get("data_start_row")
        if drs:
            lines.append(f"- 数据起始行：第 {drs} 行（其上一行为表头；表头与首条层级行间可能有不入树的空白/合计行）。")
        lines.append("")
        lines.append("#### 口径（强制）")
        lines.append("- **汇总统计用明细表聚合（`SUM`/`GROUP BY 路径`），层级表数值列不参与 SUM。**")
        lines.append("- 路径列用法：`路径 = 'A/B'` 精确匹配该组（不含子级）；`路径 LIKE 'A/%'` 前缀匹配（含全部子级）。")
        lines.append("")
        sc = hier.get("sum_check") or {}
        if sc:
            lines.append("#### 上级行数值口径（程序合计校验）")
            for row_key, cols in sorted(sc.items()):
                line = ", ".join(f"`{col}`={flag}" for col, flag in sorted(cols.items()))
                lines.append(f"- 第 {row_key} 行：{line}（合计值：total=子行之和，attribute=独立属性）")
            lines.append("")
        # 重名分组提示（不同父级下存在同名组）
        names = {}
        for r in hier.get("rows", []):
            if not r["is_detail"]:
                names.setdefault(r["name"], []).append(r["path"])
        dup = {n: ps for n, ps in names.items() if len(ps) > 1}
        if dup:
            lines.append("#### 重名分组（必须带完整路径限定）")
            for n, ps in dup.items():
                lines.append(f"- `{n}` 存在多个：{'、'.join(ps)}——查询该组时须用完整路径区分。")
            lines.append("")
    return "\n".join(lines)


# 合法 SQL 标识符：中文/字母/数字/下划线（不含空白、分号、引号、注释符等注入字符）
_SQL_IDENTIFIER_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9_]+$")

# 危险字符：SQL 注入相关（引号/反引号/分号/反斜杠/注释符/括号外的运算符）。
# 含这些字符的标识符必须拒绝，不得靠清洗「洗白」后放行——安全边界不因便利放松。
_INJECTION_CHARS_RE = re.compile(r"""['"`;\\]|--|/\*|\*/""")

# 可安全清洗为下划线的分隔符：空白、半/全角括号、连字符、点、逗号、冒号、顿号等
# 「列名里常见但非 SQL 合法」的排版字符。它们不是注入向量，转下划线即可。
_CLEANABLE_SEP_RX = re.compile(r"[\s()（）\-.,:：、·+/&%'\"”’‘【】\[\]]+")


def _clean_identifier(name, label="标识符"):
    """确定性清洗标识符：安全分隔符→下划线；含注入字符仍拒绝。

    复现 BIRD california_schools 缺陷⑤：普通表路径（非层级表）下 analysis2
    字段名沿用原始列名 'Academic Year'/'Enrollment (K-12)'，旧 _safe_identifier
    遇空格/括号直接抛错致 render 崩溃。层级表有 _clean_field_name 兜底，普通表缺。

    与 hierarchy._clean_field_name 的区别：这里先做注入检测，含引号/分号/注释符
    等危险字符一律拒绝（安全优先），仅把无危险的排版分隔符清洗为下划线。
    连续下划线折叠、首尾下划线去除；清洗后为空则保留原名交由校验报错。
    """
    if not isinstance(name, str):
        raise ValueError(f"非法 {label}: {name!r}（非字符串）")
    if _INJECTION_CHARS_RE.search(name):
        raise ValueError(f"非法 {label}: {name!r}（含注入字符）")
    cleaned = _CLEANABLE_SEP_RX.sub("_", name)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        raise ValueError(f"非法 {label}: {name!r}（清洗后为空）")
    return cleaned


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
    table_name = _clean_identifier(table["表名"], "表名")
    warnings = []
    col_defs = []
    index_statements = []
    used_names = set()
    for c in table["columns"]:
        # 清洗字段名（空格/括号等安全分隔符→下划线），注入字符仍拒绝。
        # 只改用于建 SQL 的 col_name；c["源列"] 保持原始名供 load 映射单元格。
        col_name = _clean_identifier(c["字段名"], "字段名")
        # 清洗后重名去重：追加 _2/_3…（对齐 hierarchy._clean_field_name）
        if col_name in used_names:
            base, n = col_name, 2
            while col_name in used_names:
                col_name = f"{base}_{n}"
                n += 1
        used_names.add(col_name)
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


def _coerce_unit_numeric(tables, field_annotations):
    """unit-normalize-consistency：把「可折算单位」(%/万/亿) 的列强制建为 DECIMAL。

    不依赖 LLM draft 是否给出数值类型——只要 parse 画像判定该列单位为可折算类
    （恰为 %/万/亿，见 unit_norm.declared_unit_is_foldable），就在建表前把字段类型
    改为 DECIMAL，使库里存标准绝对数值（配合 load_to_db 的入库折算），保证存储/说明书/
    查询三处口径一致、下游裸列数值比较正确。
    复合单位（亿港元/万亩…）与非折算单位（度/天/米…）不动，与值折算规则严格对齐。
    主键/标识列跳过（不当数值）。
    """
    from scripts.unit_norm import declared_unit_is_uniformly_foldable
    for t in tables:
        for c in t.get("columns", []):
            fd = field_annotations.get(c.get("字段名")) or {}
            unit = (fd.get("数值单位") or "").strip()
            if not declared_unit_is_uniformly_foldable(unit):
                continue
            if c.get("主键") or c.get("业务角色") == "identifier":
                continue
            cur = str(c.get("字段类型") or "")
            if not cur.upper().startswith(("DECIMAL", "NUMERIC", "INT", "FLOAT", "DOUBLE")):
                c["字段类型"] = "DECIMAL"
                c.setdefault("精度", 20)
                c.setdefault("标度", 4)


def _render_database_schema(analysis2, dataset_name, cleaning_rules, hierarchy=None,
                           field_annotations=None):
    """database_schema.json：建表定义 + 源列↔库字段↔类型/单位/清洗映射。

    hierarchy: 可选层级段（结构描述 hierarchy 段裁剪：seq_col/sheet/两表名/rows/sum_check），
    非 None 时嵌入输出（入库程序据此两表分流装载）。
    """
    tables = []
    warnings = []
    index_sql = []
    if field_annotations:
        _coerce_unit_numeric(analysis2["数据库schema与入库材料"]["tables"],
                             field_annotations)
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
    result = {
        "database_name": dataset_name,
        "tables": tables,
        "清洗规则": cleaning_rules,
        "导入说明": "入库程序应按「表不存在则创建」逻辑执行建表与入库（create_sql 已含 CREATE TABLE IF NOT EXISTS；索引语句需在建表后执行）。",
        "索引语句": index_sql,
        "schema约束回退警告": warnings,
    }
    if hierarchy is not None:
        result["hierarchy"] = hierarchy
    return result


def _render_index(analysis2, source_excel, name, dataset_name=None):
    """assets-index.json：来源Excel↔Chunk↔说明书↔schema 映射。

    name: 数据集内部标识（uuid）——dataset_id（顶层与每个 chunk）用它；
    dataset_name: 中文展示名——「数据集」字段用它（缺省回退为 name）。
    降级产物（无 schema 键）不输出 schema 条目，并在说明中标注。
    """
    degraded = common.is_analysis2_degraded(analysis2)
    index = {
        "dataset_id": name,
        "数据集": dataset_name or name,
        "来源Excel": source_excel,
        "说明书": "database-spec.md",
        "说明书LLM版": "database_metadata.json",
        "chunks": [
            {"topic": c["topic"], "标题": c["标题"], "文件": f"chunks/{c['topic']}/chunk.json",
             "dataset_id": name}
            for c in analysis2["检索Chunk"]
        ],
        "说明": "将来可基于此索引将各材料入库或写入向量库。",
    }
    if not degraded:
        index["schema"] = "database_schema.json"
    else:
        index["说明"] += "（降级模式：缺 database_schema.json，本数据集不可入库/落地）"
    return index


def _clean_chunk_meta(chunk, source_excel):
    """Chunk 元数据：携带来源 Excel 与关联说明书（内容保持业务描述）。

    透传「可回答问题」（chunk 生成提示词必填，向量化时拼接进 embedding
    文本提升检索命中）；旧 chunk 无该字段时不伪造。
    """
    meta = {
        "topic": chunk["topic"],
        "标题": chunk["标题"],
        "内容": chunk["内容"],
        "用途说明": chunk.get("用途说明", ""),
        "来源Excel": source_excel,
        "关联说明书": "database-spec.md",
    }
    if chunk.get("可回答问题"):
        meta["可回答问题"] = chunk["可回答问题"]
    return meta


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
    # 字段标注映射（「枚举判定」数据驱动）+ 枚举值映射（旧结构兼容路径）
    field_annotations = _build_field_annotations(structure, analysis2)
    enum_map, totals = _build_enum_map(structure, analysis2)
    spec_md = _render_database_spec_md(analysis2, enum_map, totals=totals,
                                       annotations=field_annotations,
                                       dataset_name=display_name, dataset_id=name)
    metadata = analysis2["数据库说明书"]
    # 降级模式（analysis2 无 schema 键，步骤C失败跳过）：不产出 database_schema.json，
    # 说明书/索引/Chunk 照常渲染；入库/落地/向量化因缺文件不可用（SKILL 层面禁止）
    degraded = common.is_analysis2_degraded(analysis2)
    # 层级段（I3 多层级 list 化）：全部含 hierarchy 的 sheet 逐个嵌入为列表元素
    # （seq_col/sheet/两表名/rows/sum_check/data_start_row）；无层级 sheet 输出
    # hierarchy=None → 不输出该键（向后兼容）。
    hierarchy = []
    for sheet in structure.get("sheets", []):
        if sheet.get("hierarchy"):
            h = sheet["hierarchy"]
            el = {"seq_col": h["seq_col"], "sheet": sheet["name"],
                  "groups_table": h["draft"]["groups_table"],
                  "detail_table": h["draft"]["detail_table"],
                  "rows": h["rows"], "sum_check": h["sum_check"]}
            # 数据起始行（1-based，= data_range.start_row）：装载时据此定位表头
            # （表头与首条层级行之间可能有被剔除的空白行/合计行，I2）
            drs = sheet.get("data_range", {}).get("start_row")
            if drs:
                el["data_start_row"] = drs
            hierarchy.append(el)
    hierarchy = hierarchy or None
    # 说明书追加「层级结构」章节（spec §5.4）；非层级表 hierarchy=None 不追加
    if hierarchy is not None:
        spec_md += "\n\n" + _render_hierarchy_section(hierarchy)
    schema = None
    if not degraded:
        # schema 渲染（含清洗规则映射）整体守卫：_render_database_schema 的返回值
        # 被下方派生标记注入与 assets dict 多处消费，单守卫覆盖全部消费点
        cleaning_rules = _cleaning_rules_map(analysis2)
        schema = _render_database_schema(analysis2, display_name, cleaning_rules,
                                         hierarchy=hierarchy,
                                         field_annotations=field_annotations)
        # 派生标记注入：层级表列的「派生」键只存在于结构描述草案（分析2 模板无此键，
        # LLM 输出不带），load_postgres 靠它识别 id/level/parent/path 派生列——
        # 渲染产物必须从草案补齐，否则装载时「层级表未知列」（生产实测）。
        if hierarchy is not None:
            draft_by_table = {}
            for sheet in structure.get("sheets", []):
                h = sheet.get("hierarchy")
                if not h:
                    continue
                d = h["draft"]
                draft_by_table[d["groups_table"]] = {
                    c["字段名"]: c.get("派生") for c in d["groups_columns"]}
                draft_by_table[d["detail_table"]] = {
                    c["字段名"]: c.get("派生") for c in d["detail_columns"]}
            for t in schema["tables"]:
                der_map = draft_by_table.get(t["表名"])
                if not der_map:
                    continue
                for c in t["columns"]:
                    der = der_map.get(c["字段名"])
                    if der:
                        c["派生"] = der
    index = _render_index(analysis2, source_excel, name, display_name)

    # 资产文件总是覆盖写入（确定性渲染，analysis2 修正后必须同步）；
    # 降级模式不产出 database_schema.json（schema=None）
    assets = {
        "database-spec.md": spec_md,
        "database_metadata.json": json.dumps(metadata, ensure_ascii=False, indent=2),
        "assets-index.json": json.dumps(index, ensure_ascii=False, indent=2),
    }
    if not degraded:
        assets["database_schema.json"] = json.dumps(schema, ensure_ascii=False, indent=2)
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

    # 处理报告：文件不存在或「降级标记与当前降级状态不符」时覆盖写——
    # 恢复补全（降级→全量）后旧报告仍声称降级会误导，靠 marker 对比自动刷新
    pr_path = os.path.join(out_root, "处理报告.md")
    report = render_processing_report(structure, analysis1, analysis2, display_name,
                                      degraded=degraded)
    if not os.path.exists(pr_path):
        with open(pr_path, "w", encoding="utf-8") as f:
            f.write(report)
    else:
        with open(pr_path, encoding="utf-8") as f:
            existing = f.read()
        if (DEGRADED_REPORT_MARKER in existing) != degraded:
            with open(pr_path, "w", encoding="utf-8") as f:
                f.write(report)
            print("处理报告.md 降级状态变化，已覆盖刷新")
        else:
            print("已存在，跳过: 处理报告.md")

    return {"数据库说明书": metadata}


def render_processing_report(structure, analysis1, analysis2, dataset_name, validation_ok=True, rounds=0, degraded=False):
    """处理报告.md：输入、阶段、修正轮次、资产清单、断点续跑状态。

    degraded=True（降级模式，analysis2 无 schema 键）时标注缺 database_schema.json
    与修复路径——marker 与 render() 的刷新判定共用。
    """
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
    ]
    if degraded:
        lines.append(f"- database_schema.json（{DEGRADED_REPORT_MARKER}：未生成——步骤C未通过校验；"
                     "缺此文件则入库/落地/向量化不可用）")
    else:
        lines.append("- database_schema.json（建表定义 + 入库材料）")
    lines += [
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
    if degraded:
        lines += [
            f"- {DEGRADED_REPORT_MARKER}：分析2 步骤C（schema/入库材料）修正耗尽被跳过；"
            "修复路径：重跑步骤C → 全量合并 → 重渲染（覆盖写）→ 重校验。",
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
