# docker/backend/app/ingest_service.py
import copy
import json
import os
import re
import shutil
import subprocess

from jsonschema import Draft202012Validator

from app.config import settings
from app.llm_client import chat
from app.logging_config import get_logger
from app.task_store import TaskStore

logger = get_logger(__name__)

STAGES = ["parsing", "analyzing1", "validating1", "analyzing2",
          "validating2", "materializing", "vectorizing"]

_JSON_INSTRUCTION = "\n\n请直接输出 JSON 对象（不要 markdown 代码块），键名严格使用模板 schema 的中文键。"

_CHUNKS_PURITY_INSTRUCTION = """
## Chunk 纯净性硬性要求（本次修正必须满足）
1. chunk 内容只描述业务用途，**禁止出现**任何表名、任何字段名/列名、"字段"字样、数据库名、SQL 或 schema 细节
2. 用业务语言描述（如「记录各省各类管道的里程规模」「可用于区域对比」），不要提及数据字典/字段说明
3. 检查每个 chunk 的「内容」字段，把所有违规表述改为纯业务描述
4. 若某个 chunk 的主题本身就是「字段说明/数据字典/字段释义」类（其内容必然含"字段"字样），请直接**删除该 chunk**（从「检索Chunk」数组中移除），不要试图改写
5. 检查是否存在主题为「字段说明/数据字典」类的 chunk，存在则删除

## 改写示例（违规 → 合规）
违规: 「本数据集包含客户维度表的客户ID、客户名称、地区、行业、客户等级、授信额度、是否有效等字段，可用于客户分群分析」
合规: 「本数据集记录客户的基本档案与经营特征，可支持按区域、行业、客户规模等维度进行客户分群与价值分析」
违规: 「包含订单明细中的折扣率、销售额、毛利等字段，可分析折扣影响」
合规: 「可分析促销折扣对销售收入与利润的影响，识别高毛利商品与折扣敏感品类」
改写要点：删除所有字段名与表名，改用业务概念（客户档案/经营特征/客户分群/销售收入/利润/商品品类）描述用途
"""

_ANALYSIS2_TABLE_RULES = """
## 分析2 全 part 表名/字段名硬性要求
1. 表名必须与 analysis1 候选逻辑模型的表名**完全一致**（英文小写下划线，如 hotel_daily_ops），禁止翻译成中文或自造表名。**不要用 dim_/fact_ 前缀，单 Sheet 数据集只建一张表。**
2. 字段名必须与 analysis1 候选逻辑模型的字段名**完全一致**（英文小写下划线，如 hotel_id/confirm_revenue），禁止中文或自造字段名
3. 「主键」只能有 0 或 1 个列为 true（所有 part 均适用）；联合主键场景（如 month+region）两列都标 false，并在表说明中注明「联合主键，物理层实现」
4. 表关系（如 structure part 的表关系定义或 schema part 的关联表引用）中引用的表名也必须与 analysis1 表名完全一致（英文）
5. schema part 的 columns[].「源列」必须是**纯 Excel 列名**（中文，如「酒店ID」「确认收入」），禁止带 Sheet 前缀（如「酒店主数据.酒店ID」）——「来源Sheet」与「源列」是独立字段，来源 Sheet 名填在 columns[].来源Sheet 字段
6. 所有**字段引用**（fields part 指标计算规则的「涉及字段」、业务词映射等）必须是**纯字段名**（如 confirmed_revenue），禁止带表名前缀
"""

_ANALYSIS1_EXTRA_RULES = """
## 输出格式硬性要求（jsonschema 校验会拒绝以下写法）
1. 「表头确认」的「表头行号」必须是单个整数或 null——即使多个 Sheet 表头行号不同，也输出 null，并在「无依据推断说明」中记录各 Sheet 表头行号
2. 「字段语义」每个元素的「枚举取值」必须是字符串数组：数字枚举也要写成字符串（如 20260801 写成 "20260801"，24 写成 "24"）
3. 「候选逻辑模型」的表名必须用英文小写下划线（如 hotel_daily_ops），**单 Sheet 只建一张表**；禁止中文表名
4. 「候选逻辑模型」每个表的「字段」字段名必须用英文小写下划线（如 hotel_id/confirm_revenue），**禁止中文字段名**；「来源列」保持 Excel 中文列名（如「酒店ID」）
5. 每个业务 Sheet 都应建模：所有含数据的 Sheet 都要有对应的候选逻辑表（不要遗漏月度目标/支付流水等）
6. 「字段语义」只包含有真实业务含义的列；列名为「未命名列N」的（解析器对无表头列的占位命名）**不要写入字段语义**——它们是辅助说明区，无业务语义
"""

_PRESERVE_INSTRUCTION = """
## 修正策略（重要）
1. 逐条对照错误清单修正：**只修改错误指出的位置**，其余内容必须原样保留
2. 缺必填字段（如 参数.字段/参数.说明）→ 只在对应对象中补充缺失键，其他对象不动
3. 修正后再次校验时，不应出现"上一轮没有的错误"
"""


def _strip_markdown_fences(text: str) -> str:
    """移除 LLM 输出中可能包裹 JSON 的 markdown 代码围栏。"""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            return "\n".join(lines[1:-1]).strip()
    return text


_FIELD_SEP_RX = re.compile(r'[,，、]+')


def _repair_truncated_json(text: str) -> str | None:
    """修复被 max_tokens 截断的 JSON 文本（字符串未闭合 / 括号未闭合）。

    正向扫描维护字符串状态与括号栈（跳过字符串内内容）：
    1. 扫描结束仍处于字符串内 → 末尾补闭引号
    2. 括号栈未清空 → 按栈补全缺失的闭合括号
    修复结果由调用方再次 json.load 验证，仍失败抛原始异常。
    """
    text = text.rstrip()
    if not text:
        return None

    pairs = {')': '(', ']': '[', '}': '{'}
    closing = {'(': ')', '[': ']', '{': '}'}
    stack = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == '\\':
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in '([{':
            stack.append(ch)
        elif ch in ')]}':
            if stack and stack[-1] == pairs[ch]:
                stack.pop()

    if in_str:
        text += '"'  # 末尾补未闭合字符串的闭引号
    for ch in reversed(stack):
        text += closing[ch]
    return text


def _repair_analysis1(a1_path: str) -> None:
    """程序化补全 analysis1 中 LLM 可修复的缺漏，减少修正循环轮次。

    补全项：
    - 业务理解：若 dict → 拼接其所有值为字符串
    - 数据处理方案[].参数.字段：逗号/顿号分隔字符串 → 拆多条规则；list → 展开多条规则
    - 数据处理方案[].参数：缺「字段」时用目标字段名补、缺「说明」时用规则名补
    """
    with open(a1_path, encoding="utf-8") as f:
        raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # 截断兜底：LLM 输出被 max_tokens 截断时补全引号/括号后重试
        repaired = _repair_truncated_json(raw)
        if repaired is None:
            raise
        data = json.loads(repaired)
        open(a1_path, "w", encoding="utf-8").write(repaired)
        logger.warning("分析1 截断 JSON 已修复（%d 字符）", len(repaired))
    changed = False

    # 1. 业务理解 dict → 字符串
    biz = data.get("业务理解")
    if isinstance(biz, dict):
        data["业务理解"] = "；".join(str(v) for v in biz.values())
        changed = True
        logger.info("分析1 容错补全：业务理解 dict → 字符串")

    # 2. 数据处理方案修复（参数补全 + 字段逗号/列表拆分）
    new_rules: list[dict] = []
    for rule in data.get("数据处理方案", []):
        if not isinstance(rule, dict):
            new_rules.append(rule)
            continue
        params = rule.get("参数")
        if not isinstance(params, dict):
            new_rules.append(rule)
            continue

        # 2a. 补全缺字段/说明
        if "字段" not in params or params["字段"] is None:
            params["字段"] = rule.get("目标字段") or ""
            changed = True
        if "说明" not in params or params["说明"] is None:
            params["说明"] = f"清洗规则：{rule.get('规则名称', '')}"
            changed = True

        # 2b. 字段为逗号分隔字符串或列表 → 拆成多条规则
        field_val = params.get("字段")
        if isinstance(field_val, list):
            for f in field_val:
                nr = copy.deepcopy(rule)
                nr["参数"]["字段"] = str(f)
                new_rules.append(nr)
            changed = True
        elif isinstance(field_val, str) and _FIELD_SEP_RX.search(field_val):
            for f in _FIELD_SEP_RX.split(field_val):
                f = f.strip()
                if f:
                    nr = copy.deepcopy(rule)
                    nr["参数"]["字段"] = f
                    new_rules.append(nr)
            changed = True
        else:
            new_rules.append(rule)

    if new_rules != data.get("数据处理方案", []):
        data["数据处理方案"] = new_rules

    if changed:
        with open(a1_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("分析1 容错补全：已完成")


# schema 术语模式（精确匹配完整词组，避免误删正常文本中的「字段」）
_SCHEMA_TERM_RE = re.compile(
    r'(?:数据)?字典字段|字段(?:名|说明|类型|映射|分类|关联|列表|清单|定义|描述|详情|细节|约束|索引|值|级)'
    r'|表名|建表|主键|外键|schema|VARCHAR|DECIMAL|INTEGER|DATETIME|BOOLEAN|TEXT|CREATE\s+TABLE',
    re.IGNORECASE,
)
# 英文标识符模式（下划线命名：table_name / field_name 等 schema 泄漏）
_EN_IDENTIFIER_RE = re.compile(r'\b[a-z]+_[a-z_]{2,}\b')


def _repair_chunks_purity(chunks_path: str) -> bool:
    """程序化清除 chunk 内容中的 schema 术语（CHUNK_SCHEMA_DETAIL 纯净性）。

    用于修正循环兜底：LLM 反复重写仍含 schema 术语时，机械清理最可靠。
    与旧版不同：使用精确正则匹配完整词组（如「字段说明」「字段名」），而非
    全局删除「字段」二字——避免破坏正常中文文本（如「市场字段预期」）。
    同时检测英文下划线标识符泄漏（dim_hotel / fact_reservation 等）。
    返回是否发生修改。
    """
    with open(chunks_path, encoding="utf-8") as f:
        data = json.load(f)
    changed = False
    for c in data.get("检索Chunk", []):
        content = c.get("内容", "")
        if not content:
            continue
        new_content = content
        # 1. 精确匹配 schema 术语词组（「字段说明」→ 删除；不误删「市场字段预期」）
        if _SCHEMA_TERM_RE.search(new_content):
            new_content = _SCHEMA_TERM_RE.sub("", new_content)
            # 清理残留的连续空格和多余标点
            new_content = re.sub(r'\s{2,}', ' ', new_content)
            new_content = re.sub(r'，\s*，', '，', new_content)
            new_content = re.sub(r'。\s*。', '。', new_content)
        # 2. 移除英文标识符泄漏（表名/字段名如 dim_hotel）
        if _EN_IDENTIFIER_RE.search(new_content):
            new_content = _EN_IDENTIFIER_RE.sub("", new_content)
            new_content = re.sub(r'\s{2,}', ' ', new_content)
        if new_content != content:
            c["内容"] = new_content.strip()
            changed = True
    if changed:
        with open(chunks_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("chunks 纯净性容错：已程序化清理 schema 术语")
    return changed


def _error_count(out: str) -> int:
    """从校验脚本 stdout 解析 error=N 的错误数。"""
    m = re.search(r"error=(\d+)", out)
    return int(m.group(1)) if m else 0


def _repair_merge_fields(part_file: str) -> bool:
    """merge 失败的确定性程序化修复：时间字段「类型」枚举修正。

    背景：LLM 常把年份/月份等整数形式时间列的「类型」写成 int/number，
    merge 的 jsonschema 校验（enum: date/datetime/text）失败，且 LLM 修正轮
    可能反复重犯（模板虽注明「文本型时间列如年份」，LLM 仍按存储类型直觉）。
    年份/月份/季度等时间列在说明书中语义即 text，直接程序化修正。

    Args:
        part_file: analysis2-fields-part.json 路径

    Returns:
        bool: 是否发生修改
    """
    try:
        with open(part_file, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    fields = data.get("时间字段")
    if not isinstance(fields, list):
        return False
    changed = False
    for item in fields:
        if isinstance(item, dict) and item.get("类型") not in ("date", "datetime", "text"):
            item["类型"] = "text"
            changed = True
    if changed:
        with open(part_file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    return changed


def _repair_fields_unknown(fields_part: str, a1_path: str) -> bool:
    """修复 fields part 中 LLM 简化/改写的字段名（UNKNOWN_FIELD 兜底）。

    把「用户说法映射/指标规则」中不在 analysis1 模型里的字段名，按子串包含
    关系映射回 analysis1 的真实字段名（如 category → product_category、
    subcategory → sub_category）。返回是否发生修改。
    """
    with open(fields_part, encoding="utf-8") as f:
        data = json.load(f)
    with open(a1_path, encoding="utf-8") as f:
        a1 = json.load(f)
    model_fields = {f.get("字段名") for t in a1.get("候选逻辑模型", []) for f in t.get("字段", [])}
    table_fields = {}
    for t in a1.get("候选逻辑模型", []):
        table_fields[t.get("表名")] = {f.get("字段名") for f in t.get("字段", [])}
    changed = False

    def _fix(name, table_name=None):
        nonlocal changed
        if not isinstance(name, str) or name in model_fields:
            return name
        pools = []
        if table_name and table_name in table_fields:
            pools.append(table_fields[table_name])  # 表内字段优先
        pools.append(model_fields)
        for pool in pools:
            candidates = [mf for mf in pool if name in mf or mf in name]
            if len(candidates) == 1:
                changed = True
                return candidates[0]
            norm = name.replace("_", "")
            candidates2 = [mf for mf in pool if mf.replace("_", "") == norm]
            if len(candidates2) == 1:
                changed = True
                return candidates2[0]
        return name

    # 字段说明与用户说法映射：字段名（带表名上下文）
    for item in data.get("字段说明与用户说法映射", []):
        item["字段名"] = _fix(item.get("字段名"), item.get("表名"))
    # 指标计算规则：涉及字段
    for rule in data.get("指标计算规则", []):
        refs = rule.get("涉及字段", [])
        if isinstance(refs, list):
            rule["涉及字段"] = [_fix(r) for r in refs]
    if changed:
        with open(fields_part, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("fields part 容错：已映射 %s 处简化字段名", "若干")
    return changed


def _strip_table_prefixes(fields_part: str) -> bool:
    """剥离 fields part 中「涉及字段/字段引用」的表名前缀（fact_x.xxx → xxx）。

    用于一致性校验超限兜底：LLM 偶发把字段引用写成 表名.字段名，
    校验器 METRIC_UNKNOWN_FIELD 只认纯字段名。返回是否发生修改。
    """
    with open(fields_part, encoding="utf-8") as f:
        data = json.load(f)
    changed = False
    field_refs = []
    for m in data.get("指标计算规则", []):
        field_refs.append(m.get("涉及字段", []))
    for refs in field_refs:
        if isinstance(refs, list):
            for i, r in enumerate(refs):
                if isinstance(r, str) and "." in r:
                    refs[i] = r.split(".", 1)[1]  # 去掉 表名. 前缀
                    changed = True
    if changed:
        with open(fields_part, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("fields part 容错：已剥离指标涉及字段的表名前缀")
    return changed


def _repair_stat_units(a2_path: str, a1_path: str, structure_path: str) -> bool:
    """对 STAT_UNIT_MISSING 错误的指标，从 analysis1 和列名后缀自动注入单位。

    遍历 analysis2 中所有指标计算规则，若指标名含「额/值/量/收入/成本」
    等需要单位的词且说明/计算规则中尚无单位关键词，则尝试：
    1. 从 analysis1 字段语义中查找对应列的单位
    2. 从结构描述列名括号后缀中提取单位（如「金额(万元)」→ 万元）
    3. 前两步都找不到时，使用通用兜底「（单位待确认）」

    返回是否发生修改。
    """
    try:
        with open(a2_path, encoding="utf-8") as f:
            a2 = json.load(f)
    except (OSError, json.JSONDecodeError):
        return False

    # 提取单位线索：analysis1 字段语义
    col_units: dict[str, str] = {}
    try:
        with open(a1_path, encoding="utf-8") as f:
            a1 = json.load(f)
        for fs in a1.get("字段语义", []):
            col = fs.get("列", "") or fs.get("字段名", "")
            unit = fs.get("单位", "")
            if col and unit:
                col_units[col] = unit
    except (OSError, json.JSONDecodeError):
        pass

    # 补充：结构描述列名括号后缀
    try:
        with open(structure_path, encoding="utf-8") as f:
            struct = json.load(f)
        for s in struct.get("sheets", []):
            for c in s.get("columns", []):
                cname = c.get("name", "")
                if cname in col_units:
                    continue
                m = re.search(r'[（(]([^)）]+)[)）]', cname)
                if m:
                    hint = m.group(1)
                    if not re.search(r'[年月日季期]', hint):
                        col_units[cname] = hint
    except (OSError, json.JSONDecodeError):
        pass

    # 指标名含这些词时需要单位（与 validate_assets 中 unit_important 一致）
    UNIT_IMPORTANT_RE = re.compile(r'(额|收入|成本|利润|费用|值|量|金额)')
    # 已有单位的关键词（与 validate_assets 中 unit_kw 一致）
    UNIT_KW = {"元", "%", "个", "条", "笔", "次", "家", "户", "件", "万", "吨", "公里", "米", "小时", "天", "人"}

    changed = False
    # 指标在 analysis2["数据库说明书"]["指标计算规则"] 中
    spec = a2.get("数据库说明书", {})
    metrics = spec.get("指标计算规则", []) if isinstance(spec, dict) else []
    if isinstance(metrics, list):
        for m in metrics:
            name = m.get("指标名", "")
            if not UNIT_IMPORTANT_RE.search(name):
                continue
            # 检查是否已有单位
            description = m.get("说明", "") or ""
            formula = m.get("计算规则", "") or ""
            combined = name + formula + description
            if any(kw in combined for kw in UNIT_KW):
                continue

            # 尝试从涉及字段找单位
            fields = m.get("涉及字段", [])
            unit_found = None
            if isinstance(fields, list):
                for fname in fields:
                    if isinstance(fname, str) and fname in col_units:
                        unit_found = col_units[fname]
                        break

            # P1-6：写入结构化「单位」字段（schema_analysis2 已支持），并保留说明文案
            # 兜底产物必须对下游可见——render_assets 渲染指标规则时输出 m["单位"]，
            # 若只写「说明」会被渲染丢弃（单位信息对 SQL 生成零收益）
            unit_val = unit_found or "待确认"
            m["单位"] = unit_val
            m["说明"] = (description + f"（计量单位：{unit_val}）").strip()
            changed = True

    if changed:
        with open(a2_path, "w", encoding="utf-8") as f:
            json.dump(a2, f, ensure_ascii=False, indent=2)
        logger.info("STAT_UNIT_MISSING 兜底：已为 %d 个指标注入单位",
                    sum(1 for m in (a2.get("指标计算规则", []) or [])
                        if UNIT_IMPORTANT_RE.search(m.get("指标名", ""))))

    return changed


def _extract_error_lines(out: str) -> str:
    """从校验 stdout 中只提取 error 相关的行，减少注入 prompt 的噪音。"""
    lines = out.splitlines()
    error_lines = [line for line in lines if re.search(r"error", line, re.IGNORECASE)]
    return "\n".join(error_lines) if error_lines else out


# 英文键 → 中文键映射（用于检测 LLM 误用英文键的情况）
_EN_CN_KEY_MAP: dict[str, str] = {
    # analysis1 keys
    "business_understanding": "业务理解",
    "field_semantics": "字段语义",
    "candidate_logical_model": "候选逻辑模型",
    "data_processing_plan": "数据处理方案",
    "header_confirmation": "表头确认",
    "field_name": "字段名",
    "source_sheet": "来源Sheet",
    "source_column": "来源列",
    "field_type": "字段类型",
    "field_description": "字段说明",
    "primary_key": "主键",
    "table_name": "表名",
    "table_description": "表说明",
    "granularity": "粒度",
    "fields": "字段",
    # analysis2 keys
    "database_manual": "数据库说明书",
    "search_chunks": "检索Chunk",
    "database_schema_and_ingestion": "数据库schema与入库材料",
    "processing_notes": "处理说明",
}


def _build_schema_structure_hint(schema_path: str) -> str:
    """从 jsonschema 模板提取结构要求文本，注入修正/生成 prompt。

    提取内容：顶层所有键及其类型、每个数组属性的 items 结构（所有键 + 类型）。
    输出为可读文本，帮助 LLM 了解期望的 JSON 结构，防止数组元素结构错误
    （如将对象数组输出为纯字符串数组）。

    若 schema_path 不存在，返回空字符串（不影响现有流程）。
    """
    if not schema_path or not os.path.exists(schema_path):
        return ""
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)

    lines = ["\n\n# 模板 schema 结构要求（必须严格遵循）", ""]

    props = schema.get("properties", {})

    # 顶层键及其类型
    top_parts: list[str] = []
    for key, prop in props.items():
        ptype = prop.get("type", "unknown")
        if isinstance(ptype, list):
            ptype = "|".join(str(t) for t in ptype)
        top_parts.append(f"{key}({ptype})")
    lines.append(f"顶层必须包含键: {', '.join(top_parts)}")

    # 递归描述数组属性
    for key, prop in props.items():
        desc = _describe_array_items(key, prop)
        if desc:
            lines.append(desc)

    return "\n".join(lines)


def _describe_array_items(key: str, prop: dict, prefix: str = "") -> str:
    """递归描述数组属性的 items 结构。返回 '' 如果不是数组类型。"""
    ptype = prop.get("type")
    if ptype != "array":
        return ""

    items = prop.get("items", {})
    if not isinstance(items, dict) or items.get("type") != "object":
        return ""

    item_props = items.get("properties", {})

    path = f"{prefix}[].{key}" if prefix else key

    # 描述所有属性（含可选键），让 LLM 知道完整结构
    parts: list[str] = []
    nested_descs: list[str] = []

    for pk, pp in item_props.items():
        rtype = pp.get("type", "unknown")
        if isinstance(rtype, list):
            rtype = "|".join(str(t) for t in rtype)

        if rtype == "array":
            parts.append(f"{pk}(array)")
            ndesc = _describe_array_items(pk, pp, prefix=path)
            if ndesc:
                nested_descs.append(ndesc)
        elif rtype == "object":
            parts.append(f"{pk}(object)")
        else:
            enum_vals = pp.get("enum")
            if enum_vals:
                type_str = f"enum: {'/'.join(str(e) for e in enum_vals)}"
            else:
                type_str = str(rtype)
            parts.append(f"{pk}({type_str})")

    result = f"{path}: 每个元素必须是对象，必含键: {', '.join(parts)}"

    if nested_descs:
        result += "\n" + "\n".join(f"  {d}" for d in nested_descs)

    return result


def _build_fix_context(structure_path: str, a1_path: str | None = None) -> str:
    """从结构描述和可选 analysis1 提取「可用资源清单」，注入修正 prompt。

    LLM 在修正引用错误时需要知道真实存在的名称。此函数提取并格式化：
    - Sheet 名列表
    - 列名列表（按 Sheet 分组）
    - 候选逻辑模型表名与字段名（若提供 a1_path）

    返回格式化的文本块，供修正 prompt 的 {上下文信息} 占位符替换。
    """
    lines: list[str] = []
    try:
        with open(structure_path, encoding="utf-8") as f:
            struct = json.load(f)
    except (OSError, json.JSONDecodeError):
        return "（结构描述不可用）"

    sheets = struct.get("sheets", [])

    # Sheet 清单
    sheet_names = [s.get("name", "") for s in sheets if s.get("name")]
    lines.append(f"## 可用 Sheet（{len(sheet_names)} 个）")
    lines.append("、".join(sheet_names))
    lines.append("")

    # 列名清单（按 Sheet）
    lines.append(f"## 可用列名（按 Sheet 分组）")
    for s in sheets:
        sname = s.get("name", "")
        cols = [c.get("name", "") for c in s.get("columns", []) if c.get("name")]
        if cols:
            lines.append(f"- **{sname}**: {'、'.join(cols)}")
    lines.append("")

    # 候选逻辑模型（表名 + 字段名）
    if a1_path:
        try:
            with open(a1_path, encoding="utf-8") as f:
                a1 = json.load(f)
        except (OSError, json.JSONDecodeError):
            a1 = {}
        models = a1.get("候选逻辑模型", [])
        if models:
            lines.append(f"## 候选逻辑模型表名与字段名（{len(models)} 个表）")
            for t in models:
                tname = t.get("表名", "未命名表")
                fnames = [f.get("字段名", "") for f in t.get("字段", []) if f.get("字段名")]
                lines.append(f"- **{tname}**: {'、'.join(fnames)}")
            lines.append("")

    # ── 单位线索（从列名括号后缀 + analysis1 字段语义提取）──
    unit_hints: dict[str, str] = {}  # 列名 → 单位
    for s in sheets:
        for c in s.get("columns", []):
            cname = c.get("name", "")
            # 列名括号后缀 → 单位（如「金额(万元)」→ 万元）
            m = re.search(r'[（(]([^)）]+)[)）]', cname)
            if m:
                hint = m.group(1)
                # 排除时间粒度词（已在 extract_domain_hints 中分类）
                if not re.search(r'[年月日季期]', hint):
                    unit_hints[cname] = hint

    if a1_path:
        try:
            with open(a1_path, encoding="utf-8") as f:
                a1 = json.load(f)
        except (OSError, json.JSONDecodeError):
            a1 = {}
        # analysis1 字段语义中的单位
        field_semantics = a1.get("字段语义", [])
        for fs in field_semantics:
            col = fs.get("列", "") or fs.get("字段名", "")
            unit = fs.get("单位", "")
            if col and unit and col not in unit_hints:
                unit_hints[col] = unit

    if unit_hints:
        lines.append("## 可用单位线索（列名 → 推测单位）")
        for col, unit in sorted(unit_hints.items()):
            lines.append(f"- {col} → **{unit}**")
        lines.append("")

    return "\n".join(lines)


def _validate_json_schema(data_path: str, schema_path: str) -> list[str]:
    """用 jsonschema 校验 JSON 文件，返回人类可读的错误列表。

    将 jsonschema 的英文错误路径转为中文可读提示。
    若数据中存在英文键但缺少对应的中文必填键，额外标注"疑似英文键"。
    返回空列表表示通过。
    """
    with open(data_path, encoding="utf-8") as f:
        data = json.load(f)
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)

    validator = Draft202012Validator(schema)
    errors: list[str] = []

    for err in validator.iter_errors(data):
        path = " -> ".join(str(p) for p in err.path) if err.path else "(根)"

        if err.validator == "required":
            # 提取缺失的必填字段名
            missing_fields = []
            # jsonschema required 消息格式: 'xxx' is a required property
            for part in err.message.split("'"):
                stripped = part.strip()
                if stripped and not stripped.startswith("is a required"):
                    missing_fields.append(stripped)
            if not missing_fields:
                missing_fields = [str(err.message)]

            errors.append(f"缺少必填字段: {', '.join(missing_fields)} (路径: {path})")

            # 检查是否有对应的英文键
            en_keys_found = []
            for en_key, cn_key in _EN_CN_KEY_MAP.items():
                if cn_key in missing_fields and en_key in data:
                    en_keys_found.append(f"{en_key}（应为 {cn_key}）")
            if en_keys_found:
                errors.append(f"⚠ 发现英文键（疑似 LLM 误用）: {', '.join(en_keys_found)}")

        elif err.validator == "type":
            errors.append(f"{path}: 类型错误 — 期望 {err.validator_value} (当前值: {err.instance!r})")

        elif err.validator == "enum":
            errors.append(f"{path}: 取值非法 — 期望 {err.validator_value} (当前值: {err.instance!r})")

        else:
            # 通用的错误描述
            errors.append(f"{path}: {err.message} (当前值: {err.instance!r})")

    # 额外检测：顶层存在英文键但无对应中文键（additionalProperties=true 时不触发 required 错误）
    if isinstance(data, dict) and isinstance(schema.get("properties"), dict):
        schema_required = schema.get("required", [])
        for en_key, cn_key in _EN_CN_KEY_MAP.items():
            if en_key in data and cn_key in schema_required and cn_key not in data:
                msg = f"⚠ 发现英文键 '{en_key}'，但缺少对应中文必填键 '{cn_key}'"
                if msg not in errors:
                    errors.append(msg)

    return errors


def run_script(args: list[str], cwd: str, timeout: int = 600, check: bool = True) -> str:
    """在 skill 根目录运行 python -m scripts.<module>，返回 stdout。
    若 check=True（默认）且 returncode≠0，则抛出 RuntimeError；
    若 check=False，即使失败也返回 stdout+stderr（合并且去空白首尾），
    使调用方能同时拿到脚本的正常输出和错误信息（用于校验/merge 容错循环）。
    """
    import time as _time
    cmd = "python3 -m " + " ".join(args)
    t0 = _time.time()
    logger.debug("run_script 开始: %s (cwd=%s)", cmd, cwd)
    try:
        proc = subprocess.run(
            ["python3", "-m", *args],
            cwd=cwd, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        logger.error("run_script 超时(%ss): %s", timeout, cmd)
        raise
    elapsed = _time.time() - t0
    if proc.returncode != 0:
        logger.error("run_script 失败 rc=%s 耗时%.1fs: %s\n--- stderr ---\n%s",
                     proc.returncode, elapsed, cmd, proc.stderr[-2000:])
    else:
        logger.debug("run_script 成功 rc=0 耗时%.1fs: %s", elapsed, cmd)
    if check and proc.returncode != 0:
        raise RuntimeError(f"脚本失败 {args}: {proc.stderr[-800:]}")
    if not check:
        merged = (proc.stdout + "\n" + proc.stderr).strip()
        return merged
    return proc.stdout


def build_analysis_prompt(template: str, structure: dict) -> str:
    """把 {结构描述 JSON} 占位替换为真实结构描述。"""
    return template.replace("{结构描述 JSON}", json.dumps(structure, ensure_ascii=False))


def build_dataset_identity_context(dataset_id: str, dataset_name: str) -> str:
    """构建数据集双字段标识上下文，注入所有生成/修正 prompt。

    双字段模型（uuid 化改造，用户明确要求）：
    - uuid（程序标识）：查数据库/SQL/schema 名/目录等程序相关内容一律用它
    - 数据集名称（中文名）：展示名，「数据集」类名称字段/文案一律用它
    - uuid ↔ 数据集名称 一一对应由系统维护，LLM 禁止自行推断（尤其禁止从 work 路径猜）
    """
    return (
        "\n\n# 数据集双字段标识（由 SKILL 注入，一一对应）\n"
        f"- uuid 标识（程序标识）：`{dataset_id}`\n"
        f"- 数据集名称（中文展示名）：`{dataset_name}`\n"
        "- 规则：查数据库/SQL/schema/目录等程序相关内容一律用 uuid；"
        "「数据集名称」等展示类名称字段一律用中文名；"
        "两者映射由系统维护，禁止从文件路径推断。"
    )


def build_chunk_business_context(structure_path: str, a1_path: str) -> str:
    """从结构描述和分析1提取纯业务上下文，供 chunks 生成 prompt 注入。

    chunks 只做语义匹配，不能含表名/字段名（纯净性约束）。但 LLM 必须知道
    数据域才能生成正确的业务描述——否则会凭实体词表瞎猜（如把用气需求数据
    当成酒店经营数据）。

    注入内容：分析1的"业务理解" + 结构描述的 Sheet 名和中文列名。
    不注入：英文表名、英文字段名、字段类型、主键——保持 chunk 纯净性。
    """
    with open(a1_path, encoding="utf-8") as f:
        a1 = json.load(f)
    biz = a1.get("业务理解", "")
    if isinstance(biz, dict):
        biz = "；".join(str(v) for v in biz.values())

    with open(structure_path, encoding="utf-8") as f:
        structure = json.load(f)

    lines = [
        "\n\n# 数据业务上下文（以下是该数据集的真实业务信息，Chunk 必须基于这些事实来写，禁止编造不存在的业务）",
        "",
        f"**业务理解**：{biz}",
        "",
        "**Excel 结构**（写 Chunk 时围绕以下列的业务含义展开，但 Chunk 内容中禁止出现列名本身）：",
    ]
    for sheet in structure.get("sheets", []):
        sname = sheet.get("name", "")
        cols = [c.get("name", "") for c in sheet.get("columns", []) if c.get("name")]
        if sname and cols:
            lines.append(f"- Sheet「{sname}」的列：{'、'.join(cols[:30])}")
            if len(cols) > 30:
                lines.append(f"  （共 {len(cols)} 列，仅展示前 30 列）")
    return "\n".join(lines)


def _hierarchy_draft_context(struct_data: dict) -> str:
    """层级表草案名清单：fields part 生成/修正时注入（替代 field_context）。

    field_context 强调「必须用 analysis1 英文标识符」，与层级表草案中文列名
    冲突，诱导 LLM 用英文名 → HIER_TABLE_NAME 死循环（生产实测 fields 3 轮全败
    且 opencode 兜底不稳定）。草案清单给出唯一合法表名/字段名。
    """
    lines = ["# 层级表草案（表名/字段名必须严格使用以下中文标识符，"
             "禁止用 analysis1 的英文名或自造）"]
    for sheet in struct_data.get("sheets", []):
        h = sheet.get("hierarchy")
        if not h:
            continue
        d = h["draft"]
        lines.append(f"- {d['groups_table']}：{'、'.join(c['字段名'] for c in d['groups_columns'])}")
        lines.append(f"- {d['detail_table']}：{'、'.join(c['字段名'] for c in d['detail_columns'])}")
    return "\n".join(lines)


def _hierarchy_model_context(struct_data: dict) -> str:
    """层级表完整模型上下文：structure/fields part 生成时注入。

    分析2 各 part 默认按 analysis1 候选逻辑模型（英文名单表）撰写，层级表的
    两表模型（组/明细语义、路径、合计口径）LLM 拿不到 → 说明书主体章节
    （表清单/字段分类/统计口径/指标规则）与数据库实际两表脱节，问答 SQL
    生成全靠猜（生产实测：表清单只有 refinery_processing_forecast、
    字段分类写 seq_no/refinery_name，而数据库列是中文名）。
    本上下文给出完整两表模型，要求各章节按它撰写。
    """
    lines = []
    for sheet in struct_data.get("sheets", []):
        h = sheet.get("hierarchy")
        if not h:
            continue
        d = h["draft"]
        sc = h.get("sum_check") or {}
        lines.append(f"# 层级 Sheet「{sheet['name']}」的数据库模型（本 part 所有章节必须严格按此两表模型撰写）")
        lines.append(f"- **层级表** `{d['groups_table']}`：每个上级行（组：省份/分类/库等）一行，"
                     f"列 = {'、'.join(c['字段名'] for c in d['groups_columns'])}。"
                     f"**组名（如「广东」）只存在此表，不在明细表名称列**；"
                     f"组行数值为合计值或独立属性（合计校验：{sc}），汇总统计不得 SUM 层级表数值列。")
        lines.append(f"- **明细表** `{d['detail_table']}`：每个叶子行（具体记录：炼厂/项目等）一行，"
                     f"列 = {'、'.join(c['字段名'] for c in d['detail_columns'])}。"
                     f"明细行名称不含组名（如「茂名石化*」）。")
        lines.append("- 路径列：`路径 LIKE '组名/%'` 取某组下全部明细；组名取值直接查层级表。")
        lines.append("- 表清单与粒度/表关系/字段分类/统计口径/特殊数据处理/指标计算规则 等章节"
                     "**必须覆盖两张表**，字段名一律用上述中文列名，禁止 analysis1 英文名。")
    return "\n".join(lines)


def build_analysis1_field_context(a1_path: str) -> str:
    """从 analysis1.json 提取候选逻辑模型的字段清单，构造注入 prompt 的文本。

    返回格式化的字段清单文本，包含表名（英文标识符）、字段名（英文标识符）、
    来源Sheet、来源列（中文 Excel 列名）、字段类型、字段说明（中文）。
    供 _run_analysis2 注入各 part 生成 prompt 时使用，确保 LLM 使用与
    analysis1 完全一致的英文表名/字段名。

    若 analysis1 无候选逻辑模型，则返回空字符串（不注入）。
    """
    with open(a1_path, encoding="utf-8") as f:
        a1 = json.load(f)
    models = a1.get("候选逻辑模型", [])
    if not models:
        return ""

    lines = [
        "\n\n# 分析1 候选逻辑模型（表名/字段名必须严格使用以下英文标识符，禁止翻译成中文或自造）",
        "",
        "**硬性约束：所有表名与字段名必须与以下清单完全一致，不得编造、翻译或自造。**",
    ]
    for table in models:
        tname = table.get("表名", "未命名表")
        lines.append("")
        lines.append(f"## 表: {tname}")
        for f in table.get("字段", []):
            fname = f.get("字段名", "")
            src_sheet = f.get("来源Sheet", "")
            src_col = f.get("来源列", "")
            ftype = f.get("字段类型", "")
            fdesc = f.get("字段说明", "")
            pk = "🔑 主键" if f.get("主键") else ""

            meta_parts = []
            if src_sheet or src_col:
                meta_parts.append(f"来源: {src_sheet}.{src_col}")
            if ftype:
                meta_parts.append(f"类型: {ftype}")
            if fdesc:
                meta_parts.append(f"说明: {fdesc}")
            if pk:
                meta_parts.append(pk)

            meta = "、".join(meta_parts)
            line = f"- **{fname}** ({meta})" if meta else f"- **{fname}**"
            lines.append(line)

    return "\n".join(lines)


# 实体词表提取：类型驱动 + 统计驱动过滤（通用，不依赖列名关键词）
# 只保留「业务实体枚举列」（产品名/客户名/区域/渠道/状态等），供 chunk 生成 prompt 注入。

# 辅助 Sheet（全局适用，按名称匹配——Sheet 名通常没有类型/统计信号）
_NOISE_SHEETS = ("数据说明", "汇总看板", "校验看板", "测试问题", "字段说明")

# 名称模式作为兜底补充（罕见的非标准列名，类型/统计无法区分时用）
_SUPPRESS_COLUMN_PATTERNS = ("未命名列",)


def _is_business_entity_column(col_name: str, field_profile: dict,
                               total_rows: int) -> bool:
    """类型驱动 + 统计驱动：判断一列是否为「业务实体枚举列」。

    返回 True 表示该列是业务实体（如产品名/区域/渠道），应提取枚举值。
    返回 False 表示应跳过（ID/日期/数字度量/流水号/纯文本描述等）。

    信号优先级（高→低）：
    1. 类型信号：number/date → False（度量/时间，不是实体）
    2. 统计信号：枚举值为空 / 唯一值太多 → False
    3. 值信号：枚举值全是数字/日期 → False
    4. 名称信号：「未命名列N」→ False（兜底）
    """
    # ── 1. 类型信号 ──
    ftype = field_profile.get("type", "")
    if ftype in ("number", "date", "empty"):
        return False  # 度量列/日期列/空列 → 不是实体

    # ── 2. 统计信号 ──
    unique_count = field_profile.get("unique_count", 0)
    if unique_count == 0:
        return False  # 全空列
    # 每行都不同的列 → 流水号/主键/序列号（不是业务实体枚举）
    if total_rows > 0 and unique_count >= total_rows:
        return False
    # unique_count 太大（>200）→ 不是枚举类实体，是自由文本/描述
    if unique_count > 200:
        return False

    # ── 3. 值信号 ──
    enum = field_profile.get("枚举值")
    if not enum:
        return False  # 唯一值 0(全空,已被上面拦截)或 parse 未产出枚举值;parse 已截断到 200,此处为防御性检查

    business_vals = 0
    for v in enum:
        if not isinstance(v, str):
            continue
        s = v.strip()
        if not s:
            continue
        if s.isdigit():
            continue
        # 日期/年份/时间戳模式：纯数字开头且≥4位
        if len(s) >= 4 and s[0:4].isdigit():
            continue
        # 看起来像编码/ID模式（如 "P001", "SKU-12345", "C0001"）
        # 前缀1-3个字母 + 连字符/下划线 + 多位数字 → 编码，不是业务实体
        if re.match(r'^[A-Za-z]{1,3}[-_]\d{2,}$', s):
            continue
        # 带单位数值串（'30天'/'18.21%'/'500米'）→ 数值列，不是业务实体（P0-3）
        if re.match(r"^-?\d+(?:\.\d+)?\s*[^\d.\s]+$", s):
            continue
        business_vals += 1

    # 超过一半的枚举值是数字/日期/编码 → 整列视为非实体
    if business_vals == 0:
        return False
    if business_vals < len(enum) * 0.3:
        return False  # 不到 30% 是业务值 → 太脏

    # ── 4. 名称信号（兜底，仅排除明确的解析占位符）──
    if any(p in col_name for p in _SUPPRESS_COLUMN_PATTERNS):
        return False

    return True


def build_entity_vocab(structure: dict) -> dict[str, list]:
    """从结构描述提取真实实体词表（类型驱动+统计驱动，领域无关）。

    返回 { "Sheet.列名": [枚举值...] }，供 chunk 生成 prompt 注入，
    让 LLM 写示例时使用真实业务实体（产品名/客户名/区域/渠道等），
    避免编造不存在的示例（如把 工业智能网关 写成 笔记本电脑）。
    """
    vocab: dict[str, list] = {}
    for sheet in structure.get("sheets", []):
        sname = sheet.get("name", "")
        if sname in _NOISE_SHEETS:
            continue
        fields = sheet.get("fields", {})
        # 计算该 Sheet 的数据行数
        dr = sheet.get("data_range", {})
        total_rows = max(0, dr.get("end_row", 0) - dr.get("start_row", 0) + 1)
        for col in sheet.get("columns", []):
            cname = col.get("name", "")
            profile = fields.get(cname, {})
            if not _is_business_entity_column(cname, profile, total_rows):
                continue
            enum = profile.get("枚举值")
            if not enum:
                continue
            # 提取业务语义值（复用 _is_business_entity_column 的过滤逻辑，
            # 此处再做一次清晰的字符串值提取）
            business_vals = []
            for v in enum:
                if not isinstance(v, str):
                    continue
                s = v.strip()
                if not s or s.isdigit():
                    continue
                if len(s) >= 4 and s[0:4].isdigit():
                    continue
                if re.match(r'^[A-Za-z]{1,3}[-_]\d{2,}$', s):
                    continue
                business_vals.append(s)
            if business_vals:
                vocab[f"{sname}.{cname}"] = business_vals
    return vocab


def _format_entity_vocab(vocab: dict[str, list]) -> str:
    """把实体词表格式化为 chunk 生成 prompt 的注入文本。

    强调：写示例时**必须使用以下真实业务实体值**，禁止编造不存在的示例
    （如把工业智能网关写成笔记本电脑）。按列组织、截断超长列表。
    """
    lines = [
        "\n\n## 真实业务实体词表（Chunk 示例必须使用以下真实值，禁止编造）",
        "",
        "写每个 Chunk 的「内容」时，涉及具体业务对象（产品/客户/区域/渠道/状态等）",
        "必须从下面词表中选用真实值；不要在示例中编造词表中不存在的名称。",
        "",
    ]
    for key, vals in vocab.items():
        shown = vals[:40]
        tail = "…" if len(vals) > 40 else ""
        lines.append(f"- **{key}**: {'、'.join(shown)}{tail}")
    return "\n".join(lines)


def _cleanup_ingest_temp(work: str, assets: str, excel_path: str, success: bool) -> None:
    """入库临时数据清理。

    成功：删除 /work 中间产物与上传的原始 excel（数据已在 PG/MinIO）。
    失败：删除 /work 中间产物与 /assets 不完整资产，保留原始 excel（供重试）。
    """
    shutil.rmtree(work, ignore_errors=True)
    if success:
        try:
            os.remove(excel_path)
        except FileNotFoundError:
            pass  # excel 已不存在（被移走/删除）：静默即可
    else:
        shutil.rmtree(assets, ignore_errors=True)


async def run_ingest(task_id: str, dataset_id: str, dataset_name: str,
                     excel_path: str, upload_name: str, store: TaskStore):
    """入库流水线。dataset_id 为程序标识（uuid，目录/schema/MinIO 全用它），
    dataset_name 为中文展示名（仅日志/展示，任务记录中另有 dataset 字段）。
    """
    import time as _time
    dataset_name = dataset_name or dataset_id  # 防御：旧记录缺 dataset 时回退 uuid
    # 双字段标识上下文：uuid（程序标识）+ 中文名（展示名），注入所有 LLM prompt
    dataset_ctx = build_dataset_identity_context(dataset_id, dataset_name)
    t_start = _time.time()
    logger.info("入库开始 task=%s dataset_id=%s dataset=%s file=%s",
                task_id, dataset_id, dataset_name, upload_name)
    skill = settings.skill_old
    work = os.path.join(settings.work_dir, dataset_id)
    assets = os.path.join(settings.assets_dir, dataset_id)
    os.makedirs(work, exist_ok=True)
    structure = os.path.join(work, "结构描述.json")
    a1 = os.path.join(work, "analysis1.json")
    success = False

    try:
        # ① 解析
        store.update(task_id, stage="parsing", status="running")
        logger.info("阶段 parsing: 解析 Excel 结构")
        run_script(["scripts.parse_excel", "--input", excel_path,
                    "--outdir", settings.work_dir, "--name", dataset_id,
                    "--original-name", upload_name], cwd=skill)

        # ② 分析1（LLM）
        store.update(task_id, stage="analyzing1")
        logger.info("阶段 analyzing1: LLM 生成业务分析")
        template = open(os.path.join(skill, "prompts", "分析1.prompt.md"), encoding="utf-8").read()
        struct = json.load(open(structure, encoding="utf-8"))
        a1_schema = os.path.join(skill, "templates", "schema_analysis1.json")
        a1_prompt = build_analysis_prompt(template, struct) + dataset_ctx + _build_schema_structure_hint(a1_schema) + _ANALYSIS1_EXTRA_RULES + _JSON_INSTRUCTION
        a1_text = chat("你是企业级数据分析专家", a1_prompt, json_mode=True, max_tokens=32000, temperature=0.1)
        open(a1, "w", encoding="utf-8").write(_strip_markdown_fences(a1_text))
        # 容错：补全 LLM 输出中可程序化修复的缺漏（如 数据处理方案[].参数 缺 字段/说明）
        _repair_analysis1(a1)

        # ③ 校验 + 修正循环（含 jsonschema 格式校验，防 LLM 英文键假通过）
        store.update(task_id, stage="validating1", meta={"fix_rounds": 0})
        logger.info("阶段 validating1: 逻辑校验与修正")
        a1_schema = os.path.join(skill, "templates", "schema_analysis1.json")
        await _fix_loop(skill, structure, a1, "分析1", store, task_id,
                        validate_cmd=["scripts.validate_logical", "--structure", structure,
                                      "--analysis", a1],
                        report_dir=work, schema_path=a1_schema,
                        extra_prompt_rules=_ANALYSIS1_EXTRA_RULES + dataset_ctx,
                        a1_path=a1)

        # ④ 分析2 四步 + merge + render
        store.update(task_id, stage="analyzing2")
        logger.info("阶段 analyzing2: 说明书/schema/Chunk 生成")
        a2_path = await _run_analysis2(skill, work, structure, a1, store, task_id,
                                       dataset_id=dataset_id, dataset_name=dataset_name)

        # ⑤ 一致性校验 + 修正循环（≤N 轮，复用 _fix_loop）
        store.update(task_id, stage="validating2")
        logger.info("阶段 validating2: 知识资产一致性校验")
        chunks_dir = os.path.join(assets, "chunks")

        def _post_fix(_round_no):
            """每轮修正后重渲染 chunks"""
            run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                        "--analysis2", a2_path, "--output", settings.assets_dir,
                        "--name", os.path.basename(work),
                        "--dataset-name", dataset_name], cwd=skill)

        def _programmatic_fallback():
            """最后一轮兜底：剥离表名前缀 → 重合并 → STAT_UNIT 注入 → 重渲染 → 重校验"""
            any_change = False

            # ① 剥离指标字段的表名前缀（fields part）
            fields_part = os.path.join(work, "analysis2-fields-part.json")
            if _strip_table_prefixes(fields_part):
                any_change = True
                run_script(["scripts.merge_analysis2", "--structure",
                            os.path.join(work, "analysis2-structure-part.json"),
                            "--fields", fields_part,
                            "--schema", os.path.join(work, "analysis2-schema-part.json"),
                            "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                            "--name", os.path.basename(work),
                            "--dataset-name", dataset_name, "--out", a2_path],
                           cwd=skill, check=False)

            # ② STAT_UNIT_MISSING 程序化修复（必须在 merge 之后，否则被覆盖）
            if _repair_stat_units(a2_path, a1, structure):
                any_change = True

            if not any_change:
                return False

            _post_fix(0)
            out2 = run_script(["scripts.validate_assets", "--structure", structure,
                               "--analysis1", a1, "--analysis2", a2_path,
                               "--chunks-dir", chunks_dir,
                               "--out", os.path.join(assets, "校验报告.md")],
                              cwd=skill, check=False)
            return _error_count(out2) == 0

        await _fix_loop(skill, structure, a2_path, "一致性校验", store, task_id,
                        validate_cmd=["scripts.validate_assets", "--structure", structure,
                                      "--analysis1", a1, "--analysis2", a2_path,
                                      "--chunks-dir", chunks_dir],
                        report_dir=assets,
                        extra_prompt_rules=_build_schema_structure_hint(
                            os.path.join(skill, "templates", "schema_analysis2.json")) + dataset_ctx,
                        a1_path=a1,
                        post_fix_hook=_post_fix,
                        programmatic_fallback=_programmatic_fallback)

        # ⑥ 落地
        store.update(task_id, stage="materializing")
        logger.info("阶段 materializing: PG 入库 + MinIO 上传 + 关联关系")
        run_script(["scripts.materialize", "--dataset", dataset_id, "--excel", excel_path,
                    "--assets-dir", os.path.join(settings.assets_dir, dataset_id),
                    "--dataset-name", dataset_name], cwd=skill)

        # ⑦ 向量化
        store.update(task_id, stage="vectorizing")
        logger.info("阶段 vectorizing: Chunk 向量化入 pgvector")
        run_script(["scripts.vectorize_chunks", "--dataset", dataset_id,
                    "--assets-dir", os.path.join(settings.assets_dir, dataset_id),
                    "--embed-url", settings.embed_url,
                    "--model", settings.embed_model,
                    "--dim", str(settings.embed_dim)], cwd=skill)

        elapsed = _time.time() - t_start
        store.update(task_id, stage="done", status="success")
        success = True
        logger.info("入库成功 task=%s dataset_id=%s dataset=%s 总耗时%.1fs",
                    task_id, dataset_id, dataset_name, elapsed)
    except Exception as exc:
        elapsed = _time.time() - t_start
        logger.error("入库失败 task=%s dataset_id=%s 耗时%.1fs: %s\n%s",
                     task_id, dataset_id, elapsed, exc,
                     __import__("traceback").format_exc())
        store.update(task_id, stage="failed", status="error", error=str(exc))
    finally:
        # 临时数据清理（不影响任务状态，失败只记日志）
        try:
            _cleanup_ingest_temp(work, assets, excel_path, success=success)
        except Exception:
            logger.exception("临时数据清理失败 task=%s", task_id)


# ── opencode 兜底诊断 ──────────────────────────────────────────────
_OPENCODE_DIAGNOSE_PROMPT = """## 任务：修正 {label} 的校验错误

你是一个数据建模专家。以下 JSON 文件在入库流程中未通过校验，所有自动修正轮次均已耗尽。
请你深度分析问题根因，逐条修正错误，输出完整修正后的 JSON。

### 当前需修正的文件
{target_path}

### 上下文文件（供参考，只读）
- 结构描述: {structure_path}
{a1_line}

### 校验报错
```
{error_text}
```

### 修正要求
1. 先读取需修正的文件和结构描述，理解数据结构
2. 逐条分析每个错误的根因
3. 如果某些错误无法修正（例如数据确实缺失），在输出的 JSON 中用合理的默认值或 null 填充，并在无依据推断说明中注明
4. 最后输出**完整修正后的 JSON**，纯 JSON 格式，不要 markdown 代码块包裹，不要输出解释文字

注意：后端会在你输出修正 JSON 后自动重新运行校验脚本，你不需要自己执行校验。

### 输出
输出修正后的完整 JSON（纯 JSON，不要 markdown 代码块包裹，不要输出解释文字）。
"""


def _build_diagnose_prompt(label, target_path, structure_path, error_text, a1_path=None):
    a1_line = f"- 分析1: {a1_path}" if a1_path else ""
    return _OPENCODE_DIAGNOSE_PROMPT.format(
        label=label,
        target_path=target_path,
        structure_path=structure_path,
        a1_line=a1_line,
        error_text=error_text[:8000],  # 截断防止 prompt 过长
    )


async def _trigger_diagnose(label, target_path, structure_path, error_text,
                            validate_cmd=None, validate_func=None, a1_path=None, skill=None):
    """当所有修正轮次和程序化兜底均失败后，请求 opencode 深度诊断修复。

    validate_cmd: list[str] | None  校验脚本命令（script 级校验）
    validate_func: callable | None  校验函数（直接调用，如 jsonschema 检查），
                                    优先于 validate_cmd；返回 True 表示通过
    返回 True 表示修复后校验通过，False 表示仍然失败。
    """
    import httpx

    opencode_url = settings.opencode_url
    if not opencode_url:
        logger.warning("OPENCODE_URL 未配置，跳过 opencode 兜底")
        return False

    prompt = _build_diagnose_prompt(label, target_path, structure_path,
                                     error_text, a1_path)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
            # ① 创建 opencode session
            logger.info("opencode 诊断: 创建 session %s", opencode_url)
            r = await client.post(f"{opencode_url}/session")
            r.raise_for_status()
            session = r.json()
            session_id = session.get("id")
            if not session_id:
                logger.error("opencode 诊断: 创建 session 失败，响应 %s", r.text[:500])
                return False
            logger.info("opencode 诊断: session=%s，发送诊断 prompt（%d 字符）",
                        session_id, len(prompt))

            # ② 发送诊断消息（同步等待 opencode 完成多步推理）
            r = await client.post(
                f"{opencode_url}/session/{session_id}/message",
                json={
                    "parts": [{"type": "text", "text": prompt}],
                    "model": {"providerID": "openai", "modelID": settings.llm_model},
                },
            )
            r.raise_for_status()
            result = r.json()
            logger.info("opencode 诊断: session=%s 完成，响应 %d 字符",
                        session_id, len(r.text))

            # ③ 从 opencode 响应中提取修正后的 JSON
            fixed_text = _extract_opencode_result(result)
            if not fixed_text:
                logger.error("opencode 诊断: 无法从响应中提取 JSON")
                return False

            # ④ 写回文件
            open(target_path, "w", encoding="utf-8").write(fixed_text)

            # ⑤ 程序化补全（与正常流程一致）
            if "analysis1" in os.path.basename(target_path):
                _repair_analysis1(target_path)

            # ⑥ 重新校验
            ok = False
            if validate_func is not None:
                # 函数式校验（如 jsonschema 检查，不需要子进程）
                ok = validate_func()
            elif validate_cmd is not None:
                cmd = list(validate_cmd)
                report_path = os.path.join(os.path.dirname(target_path),
                                            "诊断修复报告.log")
                out = run_script(cmd + ["--out", report_path],
                                 cwd=skill or settings.skill_old, check=False)
                ok = _error_count(out) == 0
            else:
                logger.warning("opencode 诊断: 未提供校验方法，跳过校验")
                return True  # 无法校验时信任 opencode

            if ok:
                logger.info("opencode 诊断: 修复后校验通过（session=%s）", session_id)
                return True
            logger.warning("opencode 诊断: 修复后校验未通过（session=%s）", session_id)
            return False

    except Exception as exc:
        logger.error("opencode 诊断异常: %s", exc)
        return False


def _extract_opencode_result(response) -> str:
    """从 opencode serve 的 /session/:id/message 响应中提取文本输出。

    opencode v1.18+ 响应格式为 {info, parts: [{type, text}]}，
    旧版格式为 {id, role, content: [...]}。尝试多种路径提取。
    """
    # 路径 0: 纯字符串
    if isinstance(response, str):
        return _strip_markdown_fences(response)

    if not isinstance(response, dict):
        return ""

    # 路径 1: opencode v1.18+ parts 数组
    parts = response.get("parts")
    if isinstance(parts, list):
        texts = []
        for block in parts:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text") or ""
                if isinstance(t, str) and t.strip():
                    texts.append(t)
        if texts:
            last = _strip_markdown_fences(texts[-1])
            if last and ("{" in last or "[" in last):
                return last
            return _strip_markdown_fences("\n".join(texts))

    # 路径 2: content 数组中的文本（旧版 opencode）
    # 优先用最后一个 text block（openode 多步推理的最后一步输出通常是 JSON）
    content = response.get("content")
    if isinstance(content, list):
        texts = []
        for block in content:
            if isinstance(block, dict):
                t = block.get("text") or block.get("content") or ""
                if isinstance(t, str):
                    texts.append(t)
            elif isinstance(block, str):
                texts.append(block)
        if texts:
            # 先试最后一个 block（通常是最终输出），失败则拼接全部
            last = _strip_markdown_fences(texts[-1])
            if last and ("{" in last or "[" in last):
                return last
            return _strip_markdown_fences("\n".join(texts))
        return ""

    # 路径 3: 直接的 text/message 字段
    for key in ("text", "message", "output", "response"):
        val = response.get(key)
        if isinstance(val, str) and val.strip():
            return _strip_markdown_fences(val)

    return ""


def _build_fix_prompt(skill, structure, target, error_lines, a1_path=None,
                      extra_rules="", schema_path=None):
    """构建修正 prompt（_fix_loop 与 _run_analysis2 共用）。

    将修正模板、上下文信息、错误清单、当前 JSON、结构化提示合并为完整 prompt。
    返回可用于直接调用 LLM 的 prompt 文本。
    """
    template = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
    current = open(target, encoding="utf-8").read()
    fix_ctx = _build_fix_context(structure, a1_path=a1_path)
    prompt = template.replace("{上下文信息}", fix_ctx)
    prompt = prompt.replace("{错误清单}", "\n".join(error_lines))
    prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
    if schema_path:
        prompt += _build_schema_structure_hint(schema_path)
    if extra_rules:
        prompt += extra_rules
    prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
    return prompt


async def _fix_loop(skill, structure, target, label, store, task_id,
                    validate_cmd, report_dir=None, schema_path=None,
                    extra_prompt_rules="", a1_path=None,
                    post_fix_hook=None, programmatic_fallback=None):
    """对 target json 运行校验 + 修正循环（≤settings.fix_max_rounds 轮）。

    validate_cmd: list[str] 校验命令（不含 --round 和 --out，由本函数自动追加）
    report_dir: str 报告输出目录（默认 os.path.dirname(target)）
    schema_path: str | None 可选 jsonschema 路径
    extra_prompt_rules: str 追加到修正 prompt 的额外规则（如 _ANALYSIS1_EXTRA_RULES）
    a1_path: str | None analysis1.json 路径（用于构建修正上下文）
    post_fix_hook: callable | None 每轮修正后执行的回调（如重渲染 chunks）
    programmatic_fallback: callable | None 最后一轮失败后的兜底函数，返回 True 表示通过
    """
    if report_dir is None:
        report_dir = os.path.dirname(target)
    for round_no in range(1, settings.fix_max_rounds + 1):
        error_lines: list[str] = []

        # ① Schema 格式校验（jsonschema）
        if schema_path:
            schema_errors = _validate_json_schema(target, schema_path)
            error_lines.extend(schema_errors)

        # ② 逻辑校验脚本（--out 写完整报告：stdout 只有汇总行，明细必须读报告文件）
        report_path = os.path.join(report_dir, f"校验报告-{round_no}.log")
        cmd = list(validate_cmd) + ["--round", str(round_no), "--out", report_path]
        out = run_script(cmd, cwd=skill, check=False)

        if _error_count(out) > 0:
            # 优先从报告文件读错误明细（含 [ERROR] 行）；文件缺失时回退 stdout
            if os.path.exists(report_path):
                with open(report_path, encoding="utf-8") as f:
                    report_text = f.read()
                detail_lines = [ln for ln in report_text.splitlines() if "[ERROR]" in ln]
                if detail_lines:
                    error_lines.extend(detail_lines)
                else:
                    # 无 [ERROR] 前缀行时回退前 50 行（validate_assets 输出 Markdown 格式）
                    error_lines.append("\n".join(report_text.splitlines()[:50]))
            else:
                error_lines.append(_extract_error_lines(out))

        if not error_lines:  # 无任何错误
            logger.info("%s 校验通过（第 %s 轮，无错误）", label, round_no)
            return

        logger.warning("%s 第 %s/%s 轮校验失败：%s",
                       label, round_no, settings.fix_max_rounds,
                       " | ".join(error_lines)[:500])
        prompt = _build_fix_prompt(skill, structure, target, error_lines,
                                   a1_path=a1_path, extra_rules=extra_prompt_rules,
                                   schema_path=schema_path)
        # 大文件（如完整的 analysis2.json 可超 60KB）需要足够 max_tokens
        fixed = chat("你是数据建模专家", prompt, json_mode=True, max_tokens=32000, temperature=0.1)
        open(target, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
        store.update(task_id, meta={"fix_rounds": round_no})

        # 每轮修正后回调（如重渲染 chunks）
        if post_fix_hook:
            post_fix_hook(round_no)

        # 最后一轮失败：程序化兜底
        if round_no == settings.fix_max_rounds and programmatic_fallback:
            if programmatic_fallback():
                logger.info("%s 程序化兜底通过", label)
                return

    # 所有轮次 + 程序化兜底均失败：opencode 深度诊断兜底
    last_errors = "\n".join(error_lines) if error_lines else "（校验未返回结构化错误）"
    ok = await _trigger_diagnose(
        label, target, structure, last_errors,
        validate_cmd=validate_cmd, a1_path=a1_path, skill=skill)
    if ok:
        logger.info("%s opencode 兜底通过", label)
        # 兜底通过后执行回调（如重渲染 chunks）
        if post_fix_hook:
            post_fix_hook(0)
        return

    raise RuntimeError(f"{label} 修正超限（{settings.fix_max_rounds} 轮 + opencode 兜底均失败）")



async def _run_analysis2(skill, work, structure, a1, store, task_id,
                         dataset_id=None, dataset_name=None):
    """分析2 四步流水线（严格串行，每步生成+校验+修正通过后才进入下一步）。

    数据依赖：fields 依赖 structure、schema 依赖 fields、chunks 不依赖前序产出
    （chunk 只参考原始结构描述和分析1，保证纯净性）。
    每步通过后将其产出注入下一步的生成 prompt，确保 LLM 有真实上下文。
    dataset_id: uuid 程序标识，注入双字段上下文（查数据库/SQL 相关内容用它）。
    dataset_name: 中文展示名，注入双字段上下文（「数据集」类名称字段用它），
                  并透传给 merge（处理说明）与 render_assets（--dataset-name）。
    """
    dataset_name = dataset_name or dataset_id or os.path.basename(work)
    dataset_ctx = build_dataset_identity_context(dataset_id or os.path.basename(work),
                                                 dataset_name)
    parts = ["structure", "fields", "schema", "chunks"]
    prompts = {
        "structure": "分析2.结构骨架.prompt.md",
        "fields": "分析2.字段细节.prompt.md",
        "schema": "分析2.schema.prompt.md",
        "chunks": "分析2.chunk.prompt.md",
    }
    # 前序步骤依赖：哪个 part 的输出应注入到哪个后续 part 的 prompt
    _DEPENDS_ON = {
        "fields": "structure",   # 字段细节需要结构骨架中的表清单/粒度/关系
        "schema": "fields",      # schema 需要字段细节中的字段说明/指标规则
        # chunks 不依赖前序产出——chunk 从原始结构和分析1 直接生成，保持纯净性
    }
    # 注入 analysis1 候选逻辑模型的字段清单，确保 LLM 使用真实中文字段名
    field_context = build_analysis1_field_context(a1)
    # 前序 part 的产出（校验通过后填充，供后续步骤注入 prompt）
    prev_outputs: dict[str, str] = {}

    # chunks part：预构建实体词表 + 业务上下文（生成 + 修正循环均需注入）
    with open(structure, encoding="utf-8") as _f:
        _struct_data = json.load(_f)
    _entity_vocab = build_entity_vocab(_struct_data)
    _entity_vocab_text = _format_entity_vocab(_entity_vocab) if _entity_vocab else ""
    _chunk_biz_ctx = build_chunk_business_context(structure, a1)
    # 层级表程序草案：含 hierarchy 段的 Sheet 在 schema part 生成与修正时
    # 注入程序草案与层级行路径（表结构固定，LLM 必须逐字段一致，spec §5.2）
    _hier_blocks: list[str] = []
    for sheet in _struct_data.get("sheets", []):
        h = sheet.get("hierarchy")
        if h:
            _hier_blocks.append(
                f"## 程序生成的表结构草案（{sheet['name']}，必须逐字段一致）\n"
                f"```json\n{json.dumps(h['draft'], ensure_ascii=False, indent=2)}\n```\n"
                f"## 层级行路径（{sheet['name']}，供理解层级语义）\n"
                f"```json\n{json.dumps({'rows': h['rows'], 'sum_check': h['sum_check']}, ensure_ascii=False, indent=2)[:4000]}\n```\n"
            )

    for p in parts:
        part_file = os.path.join(work, f"analysis2-{p}-part.json")
        logger.info("analysis2 part %s: LLM 生成", p)
        template = open(os.path.join(skill, "prompts", prompts[p]), encoding="utf-8").read()
        # 双字段上下文：uuid（程序标识）+ 中文名（展示名），所有 part 生成均注入
        # chunks part：注入业务上下文 + 实体词表（不含表名/字段名，保持纯净性）
        # fields part 层级表：不注入 field_context（「必须用 analysis1 英文标识符」
        # 的强指令会诱导 LLM 用英文名 → HIER_TABLE_NAME 死循环），改注入草案名清单
        has_hierarchy = any(sh.get("hierarchy") for sh in _struct_data.get("sheets", []))
        if p == "chunks":
            user_prompt = template + dataset_ctx + _ANALYSIS2_TABLE_RULES + _chunk_biz_ctx + _JSON_INSTRUCTION
        elif has_hierarchy and p in ("structure", "fields"):
            # 层级表：structure（表清单/字段分类/统计口径等章节）与 fields
            # 都必须按两表模型撰写——注入完整模型上下文（字段名中文列名）
            if p == "structure":
                user_prompt = template + dataset_ctx + _hierarchy_model_context(_struct_data) + _ANALYSIS2_TABLE_RULES + _JSON_INSTRUCTION
            else:
                user_prompt = template + dataset_ctx + _hierarchy_model_context(_struct_data) + _hierarchy_draft_context(_struct_data) + _ANALYSIS2_TABLE_RULES + _JSON_INSTRUCTION
        else:
            user_prompt = template + dataset_ctx + field_context + _ANALYSIS2_TABLE_RULES + _JSON_INSTRUCTION

        # 注入前序步骤的实际产出（确保后续步骤看到的不是幻觉，而是真实数据）
        dep = _DEPENDS_ON.get(p)
        if dep and dep in prev_outputs:
            dep_label = {"structure": "结构骨架", "fields": "字段细节"}.get(dep, dep)
            user_prompt += (
                f"\n\n# 上一步「{dep_label}」的已确认产出（必须与此保持完全一致）\n\n"
                f"```json\n{prev_outputs[dep]}\n```\n"
            )

        # chunks part：注入真实实体词表（防 LLM 编造示例，通用机制）
        if p == "chunks" and _entity_vocab_text:
            user_prompt += _entity_vocab_text
        # 层级表：注入程序草案（schema part 表结构固定，必须逐字段一致）
        if p == "schema" and _hier_blocks:
            user_prompt += "\n\n" + "\n".join(_hier_blocks)

        text = chat("你是数据知识资产生成专家", user_prompt, json_mode=True, temperature=0.1)
        open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(text))

        # 校验 + 修正循环（本 part 通过后才进入下一个 part）
        for round_no in range(1, settings.fix_max_rounds + 1):
            out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                              "--data", part_file, "--structure", structure,
                              "--analysis1", a1], cwd=skill, check=False)
            if _error_count(out) == 0:
                logger.info("analysis2 part %s 校验通过（第 %s 轮）", p, round_no)
                # 通过后：读取并缓存本次产出，供后续 part 使用
                with open(part_file, encoding="utf-8") as _f:
                    prev_outputs[p] = _f.read()
                break
            logger.warning("analysis2 part %s 第 %s/%s 轮校验失败：%s",
                           p, round_no, settings.fix_max_rounds, _extract_error_lines(out)[:500])
            err_lines = [_extract_error_lines(out)]
            fix_prompt = _build_fix_prompt(skill, structure, part_file, err_lines, a1_path=a1)
            fix_prompt += dataset_ctx  # 双字段上下文：uuid（程序标识）+ 中文名（展示名）
            # chunks part：注入业务上下文（不含表名/字段名，保持纯净性）
            # structure/fields part 层级表：注入模型上下文 + 草案名清单（防英文名死循环）
            if p != "chunks":
                if has_hierarchy and p in ("structure", "fields"):
                    fix_prompt += _hierarchy_model_context(_struct_data)
                    if p == "fields":
                        fix_prompt += _hierarchy_draft_context(_struct_data)
                else:
                    fix_prompt += field_context  # 其他 part 注入字段清单防止再次编造
            # 注入前序产出（修正时也需要保持与前序步骤一致）
            if dep and dep in prev_outputs:
                dep_label = {"structure": "结构骨架", "fields": "字段细节"}.get(dep, dep)
                fix_prompt += (
                    f"\n\n# 上一步「{dep_label}」的已确认产出（本 step 必须与此一致）\n\n"
                    f"```json\n{prev_outputs[dep]}\n```\n"
                )
            # 注意：不能用 schema_analysis2.json（那是 merge 后完整结构），
            # 会误导 LLM 输出合并结构而非 part 结构。改用对应 part 的
            # 输出要求（prompt 模板中的 JSON 结构定义）作为结构指引。
            fix_prompt += f"\n\n# 本 part 的输出结构要求（必须严格遵循）\n{template}\n"
            if p == "chunks":
                fix_prompt += _CHUNKS_PURITY_INSTRUCTION
                fix_prompt += _chunk_biz_ctx
                if _entity_vocab_text:
                    fix_prompt += _entity_vocab_text
            # 层级表：修正时同样注入程序草案（保持与草案一致）
            if p == "schema" and _hier_blocks:
                fix_prompt += "\n\n" + "\n".join(_hier_blocks)
            fix_prompt += _ANALYSIS2_TABLE_RULES
            fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True, temperature=0.1)
            open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
            # 心跳：part 级修正轮次也刷新 updated_at，避免长任务被僵尸清扫误判
            store.update(task_id, meta={"fix_rounds": round_no, "part": p})
        else:
            # 修正超限兜底：chunks 若仅剩「字段」字样类纯净性错误，程序化清除
            if p == "chunks" and _repair_chunks_purity(part_file):
                out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                                  "--data", part_file, "--structure", structure,
                                  "--analysis1", a1], cwd=skill, check=False)
                if _error_count(out) == 0:
                    logger.info("analysis2 part chunks 程序化纯净性修复后通过")
                    with open(part_file, encoding="utf-8") as _f:
                        prev_outputs[p] = _f.read()
                    break
            # fields 超限兜底：LLM 简化/改写的字段名映射回 analysis1 真实字段名
            if p == "fields" and _repair_fields_unknown(part_file, a1):
                out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                                  "--data", part_file, "--structure", structure,
                                  "--analysis1", a1], cwd=skill, check=False)
                if _error_count(out) == 0:
                    logger.info("analysis2 part fields 程序化字段名映射后通过")
                    with open(part_file, encoding="utf-8") as _f:
                        prev_outputs[p] = _f.read()
                    break

            # opencode 兜底
            last_out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                                   "--data", part_file, "--structure", structure,
                                   "--analysis1", a1], cwd=skill, check=False)
            part_ok = await _trigger_diagnose(
                f"分析2.{p} part", part_file, structure,
                _extract_error_lines(last_out),
                validate_cmd=["scripts.validate_analysis2_parts", "--part", p,
                              "--data", part_file, "--structure", structure,
                              "--analysis1", a1],
                a1_path=a1, skill=skill)
            if part_ok:
                with open(part_file, encoding="utf-8") as _f:
                    prev_outputs[p] = _f.read()
                continue  # 继续下一个 part——不能 break（会跳出 parts 循环，
                # 跳过未生成的后续 part 直接 merge，导致 merge 报文件缺失死循环）
            raise RuntimeError(f"analysis2 part {p} 修正超限（含 opencode 兜底均失败）")
    # merge（带 jsonschema 校验）；失败时带错误重写 fields part，≤3 轮
    a2_path = os.path.join(work, "analysis2.json")
    a2_schema_path = os.path.join(skill, "templates", "schema_analysis2.json")
    merge_ok = False
    for m_round in range(1, settings.fix_max_rounds + 1):
        out = run_script(["scripts.merge_analysis2", "--structure",
                          os.path.join(work, "analysis2-structure-part.json"),
                          "--fields", os.path.join(work, "analysis2-fields-part.json"),
                          "--schema", os.path.join(work, "analysis2-schema-part.json"),
                          "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                          "--name", os.path.basename(work),
                          "--dataset-name", dataset_name, "--out", a2_path],
                         cwd=skill, check=False)
        if "analysis2 已合并" in out:
            merge_ok = True
            logger.info("analysis2 merge 成功（第 %s 轮）", m_round)
            break
        # merge 失败（stderr 含 jsonschema 错误）→ 先尝试程序化修复确定性错误
        # （如「时间字段.类型」非枚举：int/number → text），修好则免 LLM 重写
        logger.warning("analysis2 merge 第 %s/%s 轮失败：%s",
                       m_round, settings.fix_max_rounds, out[:500])
        fields_part_file = os.path.join(work, "analysis2-fields-part.json")
        if _repair_merge_fields(fields_part_file):
            out2 = run_script(["scripts.merge_analysis2", "--structure",
                               os.path.join(work, "analysis2-structure-part.json"),
                               "--fields", fields_part_file,
                               "--schema", os.path.join(work, "analysis2-schema-part.json"),
                               "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                               "--name", os.path.basename(work),
                               "--dataset-name", dataset_name, "--out", a2_path],
                              cwd=skill, check=False)
            if "analysis2 已合并" in out2:
                merge_ok = True
                logger.info("analysis2 merge 程序化修复后通过（第 %s 轮）", m_round)
                break
            out = out2  # 程序化修复未根治，继续 LLM 修正轮（用最新输出）
        fix_prompt = _build_fix_prompt(skill, structure, fields_part_file,
                                       [out], a1_path=a1,
                                       extra_rules=(dataset_ctx + field_context +
                                                    _build_schema_structure_hint(a2_schema_path)))
        fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True, temperature=0.1)
        open(fields_part_file, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
    else:
        # opencode 兜底：诊断 merge 失败根因，修正 fields part 后重试 merge
        # 注意: target 必须是 part 文件而非 a2_path，否则 validate_cmd 的
        # merge_analysis2 会读取 4 个 part 覆盖 opencode 对 a2_path 的修复。
        fields_part_file = os.path.join(work, "analysis2-fields-part.json")
        merge_ok2 = await _trigger_diagnose(
            "分析2 merge", fields_part_file, structure, out,
            validate_cmd=["scripts.merge_analysis2", "--structure",
                          os.path.join(work, "analysis2-structure-part.json"),
                          "--fields", fields_part_file,
                          "--schema", os.path.join(work, "analysis2-schema-part.json"),
                          "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                          "--name", os.path.basename(work),
                          "--dataset-name", dataset_name, "--out", a2_path],
            a1_path=a1, skill=skill)
        if not merge_ok2:
            raise RuntimeError(f"analysis2 merge 修正超限（{settings.fix_max_rounds} 轮 + opencode 兜底均失败）")
        logger.info("analysis2 merge opencode 兜底通过")

    # ⑦ merge 后 jsonschema 格式校验 + 修正循环（防英文键/缺字段假通过）
    a2_schema = os.path.join(skill, "templates", "schema_analysis2.json")
    for round_no in range(1, settings.fix_max_rounds + 1):
        schema_errors = _validate_json_schema(a2_path, a2_schema)
        if not schema_errors:
            break
        fix_prompt = _build_fix_prompt(skill, structure, a2_path, schema_errors,
                                       a1_path=a1, schema_path=a2_schema)
        fix_prompt += dataset_ctx  # 双字段上下文：uuid（程序标识）+ 中文名（展示名）
        fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True, temperature=0.1)
        open(a2_path, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
    else:
        # opencode 兜底：深度诊断 jsonschema 结构问题
        # 用 jsonschema 函数直接校验 a2_path，不重跑 merge（避免覆盖 opencode 修复）
        schema_errors_str = "\n".join(schema_errors) if schema_errors else "（jsonschema 校验失败）"
        schema_ok = await _trigger_diagnose(
            "分析2 jsonschema", a2_path, structure, schema_errors_str,
            validate_func=lambda: len(_validate_json_schema(a2_path, a2_schema)) == 0,
            a1_path=a1, skill=skill)
        if not schema_ok:
            raise RuntimeError(f"analysis2 schema 修正超限（{settings.fix_max_rounds} 轮 + opencode 兜底均失败）")
        logger.info("analysis2 schema opencode 兜底通过")

    run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                "--analysis2", a2_path,
                "--output", settings.assets_dir,
                "--name", os.path.basename(work),
                "--dataset-name", dataset_name], cwd=skill)
    return a2_path
