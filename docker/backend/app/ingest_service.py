# docker/backend/app/ingest_service.py
import copy
import json
import os
import re
import subprocess

from jsonschema import Draft202012Validator

from app.config import settings
from app.llm_client import chat
from app.logging_config import get_logger
from app.task_store import TaskStore

logger = get_logger(__name__)

STAGES = ["parsing", "analyzing1", "validating1", "analyzing2",
          "validating2", "materializing", "vectorizing"]
_MAX_FIX_ROUNDS = 4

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
1. 表名必须与 analysis1 候选逻辑模型的表名**完全一致**（英文小写下划线，如 dim_hotel/fact_reservation），禁止翻译成中文或自造表名
2. 字段名必须与 analysis1 候选逻辑模型的字段名**完全一致**（英文小写下划线，如 hotel_id/confirm_revenue），禁止中文或自造字段名
3. 「主键」只能有 0 或 1 个列为 true（所有 part 均适用）；联合主键场景（如 month+region）两列都标 false，并在表说明中注明「联合主键，物理层实现」
4. 表关系（如 structure part 的表关系定义或 schema part 的关联表引用）中引用的表名也必须与 analysis1 表名完全一致（英文）
5. schema part 的 columns[].「源列」必须是**纯 Excel 列名**（中文，如「酒店ID」「确认收入」），禁止带 Sheet 前缀（如「酒店主数据.酒店ID」）——「来源Sheet」与「源列」是独立字段，来源 Sheet 名填在 columns[].来源Sheet 字段
6. 所有**字段引用**（fields part 指标计算规则的「涉及字段」、业务词映射等）必须是**纯字段名**（如 confirmed_revenue），禁止带表名前缀（如 fact_reservation.confirmed_revenue）
"""

_ANALYSIS1_EXTRA_RULES = """
## 输出格式硬性要求（jsonschema 校验会拒绝以下写法）
1. 「表头确认」的「表头行号」必须是单个整数或 null——即使多个 Sheet 表头行号不同，也输出 null，并在「无依据推断说明」中记录各 Sheet 表头行号
2. 「字段语义」每个元素的「枚举取值」必须是字符串数组：数字枚举也要写成字符串（如 20260801 写成 "20260801"，24 写成 "24"）
3. 「候选逻辑模型」的表名必须用英文小写下划线（如 dim_hotel/fact_reservation/monthly_target），维度表 dim_ 前缀、事实表 fact_ 前缀；**禁止中文表名**
4. 「候选逻辑模型」每个表的「字段」字段名必须用英文小写下划线（如 hotel_id/confirm_revenue），**禁止中文字段名**；「来源列」保持 Excel 中文列名（如「酒店ID」）
5. 每个业务 Sheet 都应建模：所有含数据的 Sheet 都要有对应的候选逻辑表（不要遗漏月度目标/支付流水等）
6. 「字段语义」只包含有真实业务含义的列；列名为「未命名列N」的（解析器对无表头列的占位命名）**不要写入字段语义**——它们是辅助说明区，无业务语义
"""

_PRESERVE_INSTRUCTION = """
## 修正策略（重要）
1. 逐条对照错误清单修正：**只修改错误指出的位置**，其余内容必须原样保留（不要重写整个文件）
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


def _repair_analysis1(a1_path: str) -> None:
    """程序化补全 analysis1 中 LLM 可修复的缺漏，减少修正循环轮次。

    补全项：
    - 业务理解：若 dict → 拼接其所有值为字符串
    - 数据处理方案[].参数.字段：逗号/顿号分隔字符串 → 拆多条规则；list → 展开多条规则
    - 数据处理方案[].参数：缺「字段」时用目标字段名补、缺「说明」时用规则名补
    """
    with open(a1_path, encoding="utf-8") as f:
        data = json.load(f)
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


def _repair_chunks_purity(chunks_path: str) -> bool:
    """程序化清除 chunk 内容中的「字段」字样（CHUNK_SCHEMA_DETAIL 纯净性）。

    用于修正循环兜底：LLM 反复重写仍含「字段」时，机械替换最可靠。
    返回是否发生修改。
    """
    with open(chunks_path, encoding="utf-8") as f:
        data = json.load(f)
    changed = False
    for c in data.get("检索Chunk", []):
        content = c.get("内容", "")
        if not content or "字段" not in content:
            continue
        # 删除「字段」字样：xx字段 → xx；字段关联 → 关联
        new_content = content.replace("字段", "")
        c["内容"] = new_content
        changed = True
    if changed:
        with open(chunks_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("chunks 纯净性容错：已程序化移除 %s 处「字段」字样", len([1 for c in data.get("检索Chunk", []) if "字段" not in (c.get("内容") or "")]))
    return changed


def _error_count(out: str) -> int:
    """从校验脚本 stdout 解析 error=N 的错误数。"""
    m = re.search(r"error=(\d+)", out)
    return int(m.group(1)) if m else 0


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


# 实体词表提取：跳过无业务语义的列（ID/编号/日期/纯数字/未命名列/备注）
_NOISE_COLUMN_PATTERNS = ("ID", "编号", "日期", "未命名列", "备注", "时间", "数量", "价格", "金额", "成本", "额度", "目标")
# 辅助 Sheet：不注入实体
_NOISE_SHEETS = ("数据说明", "汇总看板", "校验看板", "测试问题", "字段说明")


def build_entity_vocab(structure: dict) -> dict[str, list]:
    """从结构描述提取真实实体词表（通用，不针对任何表）。

    返回 { "Sheet.列名": [枚举值...] }，供 chunk 生成 prompt 注入，
    让 LLM 写示例时使用真实业务实体（产品名/客户名/区域/渠道等），
    避免编造不存在的示例（如把 工业智能网关 写成 笔记本电脑）。

    过滤规则（通用）：
    - 跳过辅助 Sheet（数据说明/汇总看板/测试问题/字段说明）
    - 跳过噪音列（ID/编号/日期/未命名列/备注/纯数字度量列）
    - 枚举值需为业务语义字符串（非纯数字/日期）
    """
    vocab: dict[str, list] = {}
    for sheet in structure.get("sheets", []):
        sname = sheet.get("name", "")
        if sname in _NOISE_SHEETS:
            continue
        fields = sheet.get("fields", {})
        for col in sheet.get("columns", []):
            cname = col.get("name", "")
            if any(p in cname for p in _NOISE_COLUMN_PATTERNS):
                continue
            enum = fields.get(cname, {}).get("枚举值")
            if not enum:
                continue
            # 只保留业务语义字符串（过滤纯数字/日期）
            business_vals = []
            for v in enum:
                if not isinstance(v, str):
                    continue
                s = v.strip()
                if not s:
                    continue
                if s.isdigit():
                    continue
                if len(s) >= 4 and s[0:4].isdigit():  # 日期/年份开头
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


async def run_ingest(task_id: str, dataset: str, excel_path: str, upload_name: str, store: TaskStore):
    import time as _time
    t_start = _time.time()
    logger.info("入库开始 task=%s dataset=%s file=%s", task_id, dataset, upload_name)
    skill = settings.skill_old
    work = os.path.join(settings.work_dir, dataset)
    assets = os.path.join(settings.assets_dir, dataset)
    os.makedirs(work, exist_ok=True)
    structure = os.path.join(work, "结构描述.json")
    a1 = os.path.join(work, "analysis1.json")

    try:
        # ① 解析
        store.update(task_id, stage="parsing")
        logger.info("阶段 parsing: 解析 Excel 结构")
        run_script(["scripts.parse_excel", "--input", excel_path,
                    "--outdir", settings.work_dir, "--name", dataset], cwd=skill)

        # ② 分析1（LLM）
        store.update(task_id, stage="analyzing1")
        logger.info("阶段 analyzing1: LLM 生成业务分析")
        template = open(os.path.join(skill, "prompts", "分析1.prompt.md"), encoding="utf-8").read()
        struct = json.load(open(structure, encoding="utf-8"))
        a1_schema = os.path.join(skill, "templates", "schema_analysis1.json")
        a1_prompt = build_analysis_prompt(template, struct) + _build_schema_structure_hint(a1_schema) + _ANALYSIS1_EXTRA_RULES + _JSON_INSTRUCTION
        a1_text = chat("你是企业级数据分析专家", a1_prompt, json_mode=True)
        open(a1, "w", encoding="utf-8").write(_strip_markdown_fences(a1_text))
        # 容错：补全 LLM 输出中可程序化修复的缺漏（如 数据处理方案[].参数 缺 字段/说明）
        _repair_analysis1(a1)

        # ③ 校验 + 修正循环（含 jsonschema 格式校验，防 LLM 英文键假通过）
        store.update(task_id, stage="validating1", meta={"fix_rounds": 0})
        logger.info("阶段 validating1: 逻辑校验与修正")
        a1_schema = os.path.join(skill, "templates", "schema_analysis1.json")
        await _fix_loop(skill, work, structure, a1, "分析1", store, task_id, schema_path=a1_schema)

        # ④ 分析2 四步 + merge + render
        store.update(task_id, stage="analyzing2")
        logger.info("阶段 analyzing2: 说明书/schema/Chunk 生成")
        a2_path = await _run_analysis2(skill, work, structure, a1, store, task_id)

        # ⑤ 一致性校验 + 修正循环（≤N 轮）
        store.update(task_id, stage="validating2")
        logger.info("阶段 validating2: 知识资产一致性校验")
        v_passed = False
        for v_round in range(1, _MAX_FIX_ROUNDS + 1):
            out = run_script(["scripts.validate_assets", "--structure", structure,
                              "--analysis1", a1, "--analysis2", a2_path,
                              "--chunks-dir", os.path.join(assets, "chunks"),
                              "--out", os.path.join(assets, "校验报告.md")],
                             cwd=skill, check=False)
            if "error=0" in out or "错误数: 0" in out:
                logger.info("validating2 通过（第 %s 轮）", v_round)
                v_passed = True
                break
            logger.warning("validating2 第 %s 轮发现错误，LLM 修正 analysis2 并重渲染", v_round)
            # 有 error：读校验报告错误清单，让 LLM 修正 analysis2 对应部分
            report = open(os.path.join(assets, "校验报告.md"), encoding="utf-8").read()
            fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
            current = open(a2_path, encoding="utf-8").read()
            fix_prompt = fix.replace("{错误清单 JSON}", report)
            fix_prompt += f"\n\n# 当前 analysis2（需修正）\n\n```json\n{current}\n```"
            fix_prompt += _build_schema_structure_hint(os.path.join(skill, "templates", "schema_analysis2.json"))
            fix_prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
            fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True)
            open(a2_path, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
            store.update(task_id, meta={"fix_rounds": v_round})
            # 重渲染（render_assets --output assets_dir）
            run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                        "--analysis2", a2_path, "--output", settings.assets_dir,
                        "--name", os.path.basename(work)], cwd=skill)
            # 最后一轮仍失败：程序化兜底（剥离 fields 指标涉及字段的表名前缀）
            if v_round == _MAX_FIX_ROUNDS:
                fields_part = os.path.join(work, "analysis2-fields-part.json")
                if _strip_table_prefixes(fields_part):
                    run_script(["scripts.merge_analysis2", "--structure",
                                os.path.join(work, "analysis2-structure-part.json"),
                                "--fields", fields_part,
                                "--schema", os.path.join(work, "analysis2-schema-part.json"),
                                "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                                "--name", os.path.basename(work), "--out", a2_path],
                               cwd=skill, check=False)
                    run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                                "--analysis2", a2_path, "--output", settings.assets_dir,
                                "--name", os.path.basename(work)], cwd=skill)
                    out2 = run_script(["scripts.validate_assets", "--structure", structure,
                                       "--analysis1", a1, "--analysis2", a2_path,
                                       "--chunks-dir", os.path.join(assets, "chunks"),
                                       "--out", os.path.join(assets, "校验报告.md")],
                                      cwd=skill, check=False)
                    if "error=0" in out2 or "错误数: 0" in out2:
                        logger.info("validating2 程序化前缀剥离后通过")
                        v_passed = True
                        break
        if not v_passed:
            raise RuntimeError(f"一致性校验修正超限（{_MAX_FIX_ROUNDS} 轮）")

        # ⑥ 落地
        store.update(task_id, stage="materializing")
        logger.info("阶段 materializing: PG 入库 + MinIO 上传 + 关联关系")
        run_script(["scripts.materialize", "--dataset", dataset, "--excel", excel_path,
                    "--assets-dir", os.path.join(settings.assets_dir, dataset)], cwd=skill)

        # ⑦ 向量化
        store.update(task_id, stage="vectorizing")
        logger.info("阶段 vectorizing: Chunk 向量化入 pgvector")
        run_script(["scripts.vectorize_chunks", "--dataset", dataset,
                    "--assets-dir", os.path.join(settings.assets_dir, dataset),
                    "--embed-url", settings.embed_url,
                    "--model", settings.embed_model,
                    "--dim", str(settings.embed_dim)], cwd=skill)

        # ⑧ 触发 opencode 审核（异步，失败不阻断）
        await _trigger_audit(dataset)

        elapsed = _time.time() - t_start
        store.update(task_id, stage="done", status="success")
        logger.info("入库成功 task=%s dataset=%s 总耗时%.1fs", task_id, dataset, elapsed)
    except Exception as exc:
        elapsed = _time.time() - t_start
        logger.error("入库失败 task=%s dataset=%s 耗时%.1fs: %s\n%s",
                     task_id, dataset, elapsed, exc,
                     __import__("traceback").format_exc())
        store.update(task_id, stage="failed", status="error", error=str(exc))


async def _fix_loop(skill, work, structure, target, label, store, task_id, schema_path=None):
    """对 target json 运行校验（schema + 逻辑）；有 error 则注入修正 prompt 重写，≤3 轮。

    schema_path: 若提供，先用 jsonschema 校验格式；schema 错误与逻辑校验错误合并注入修正 prompt。
    """
    for round_no in range(1, _MAX_FIX_ROUNDS + 1):
        error_lines: list[str] = []

        # ① Schema 格式校验（jsonschema）
        if schema_path:
            schema_errors = _validate_json_schema(target, schema_path)
            error_lines.extend(schema_errors)

        # ② 逻辑校验脚本（--out 写完整报告：stdout 只有汇总行，明细必须读报告文件）
        report_path = os.path.join(work, f"校验报告-{round_no}.log")
        if label == "分析1":
            out = run_script(["scripts.validate_logical", "--structure", structure,
                              "--analysis", target, "--round", str(round_no),
                              "--out", report_path], cwd=skill, check=False)
        else:
            raise ValueError(f"unknown fix label {label}")

        if _error_count(out) > 0:
            # 优先从报告文件读错误明细（含 [ERROR] 行）；文件缺失时回退 stdout
            if os.path.exists(report_path):
                with open(report_path, encoding="utf-8") as f:
                    report_text = f.read()
                detail_lines = [ln for ln in report_text.splitlines() if "[ERROR]" in ln]
                if detail_lines:
                    error_lines.extend(detail_lines)
                elif _error_count(out) > 0:
                    # Rare: errors exist but no [ERROR]-prefixed lines; fall back to first 50 lines
                    error_lines.append("\n".join(report_text.splitlines()[:50]))
            else:
                error_lines.append(_extract_error_lines(out))

        if not error_lines:  # 无任何错误
            logger.info("%s 校验通过（第 %s 轮，无错误）", label, round_no)
            return

        logger.warning("%s 第 %s/%s 轮校验失败：%s",
                       label, round_no, _MAX_FIX_ROUNDS,
                       " | ".join(error_lines)[:500])
        template = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
        current = open(target, encoding="utf-8").read()
        # 实际模板占位符为 {错误清单 JSON}，无 {分析结果}，故追加分析结果到 prompt 末尾
        prompt = template.replace("{错误清单 JSON}", "\n".join(error_lines))
        prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
        if schema_path:
            prompt += _build_schema_structure_hint(schema_path)
        if label == "分析1":
            prompt += _ANALYSIS1_EXTRA_RULES
        prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
        fixed = chat("你是数据建模专家", prompt, json_mode=True)
        open(target, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
        store.update(task_id, meta={"fix_rounds": round_no})
    raise RuntimeError(f"{label} 修正超限（{_MAX_FIX_ROUNDS} 轮）")


async def _trigger_audit(dataset: str):
    """入库 done 前异步触发 opencode 审核容器，失败不阻断入库流程。"""
    try:
        import subprocess
        subprocess.Popen(
            ["docker", "exec", "qa-opencode", "/app/audit.sh",
             dataset, settings.work_dir, settings.assets_dir],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass  # 审核失败不阻断入库


async def _run_analysis2(skill, work, structure, a1, store, task_id):
    parts = ["structure", "fields", "schema", "chunks"]
    prompts = {
        "structure": "分析2.结构骨架.prompt.md",
        "fields": "分析2.字段细节.prompt.md",
        "schema": "分析2.schema.prompt.md",
        "chunks": "分析2.chunk.prompt.md",
    }
    # 注入 analysis1 候选逻辑模型的字段清单，确保 LLM 使用真实中文字段名
    field_context = build_analysis1_field_context(a1)
    for p in parts:
        part_file = os.path.join(work, f"analysis2-{p}-part.json")
        logger.info("analysis2 part %s: LLM 生成", p)
        template = open(os.path.join(skill, "prompts", prompts[p]), encoding="utf-8").read()
        user_prompt = template + field_context + _ANALYSIS2_TABLE_RULES + _JSON_INSTRUCTION
        # chunks part：注入真实实体词表（防 LLM 编造示例，通用机制）
        if p == "chunks":
            with open(structure, encoding="utf-8") as _f:
                _struct_data = json.load(_f)
            entity_vocab = build_entity_vocab(_struct_data)
            if entity_vocab:
                user_prompt += _format_entity_vocab(entity_vocab)
        text = chat("你是数据知识资产生成专家", user_prompt, json_mode=True)
        open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(text))
        # 校验 + 修正（复用 _fix_loop 的循环模式，label 按 part 区分）
        for round_no in range(1, _MAX_FIX_ROUNDS + 1):
            out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                              "--data", part_file, "--structure", structure,
                              "--analysis1", a1], cwd=skill, check=False)
            if _error_count(out) == 0:
                logger.info("analysis2 part %s 校验通过（第 %s 轮）", p, round_no)
                break
            logger.warning("analysis2 part %s 第 %s/%s 轮校验失败：%s",
                           p, round_no, _MAX_FIX_ROUNDS, _extract_error_lines(out)[:500])
            fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
            current = open(part_file, encoding="utf-8").read()
            # 实际模板占位符为 {错误清单 JSON}，无 {分析结果}，故追加分析结果到 prompt 末尾
            fix_prompt = fix.replace("{错误清单 JSON}", _extract_error_lines(out))
            fix_prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
            fix_prompt += field_context  # 修正时也注入字段清单防止再次编造
            # 注意：不能用 schema_analysis2.json（那是 merge 后完整结构），
            # 会误导 LLM 输出合并结构而非 part 结构。改用对应 part 的
            # 输出要求（prompt 模板中的 JSON 结构定义）作为结构指引。
            fix_prompt += f"\n\n# 本 part 的输出结构要求（必须严格遵循）\n{template}\n"
            if p == "chunks":
                fix_prompt += _CHUNKS_PURITY_INSTRUCTION
            fix_prompt += _ANALYSIS2_TABLE_RULES
            fix_prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
            fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True)
            open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
        else:
            # 修正超限兜底：chunks 若仅剩「字段」字样类纯净性错误，程序化清除
            if p == "chunks" and _repair_chunks_purity(part_file):
                out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                                  "--data", part_file, "--structure", structure,
                                  "--analysis1", a1], cwd=skill, check=False)
                if _error_count(out) == 0:
                    logger.info("analysis2 part chunks 程序化纯净性修复后通过")
                    break
            # fields 超限兜底：LLM 简化/改写的字段名映射回 analysis1 真实字段名
            if p == "fields" and _repair_fields_unknown(part_file, a1):
                out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                                  "--data", part_file, "--structure", structure,
                                  "--analysis1", a1], cwd=skill, check=False)
                if _error_count(out) == 0:
                    logger.info("analysis2 part fields 程序化字段名映射后通过")
                    break
            raise RuntimeError(f"analysis2 part {p} 修正超限")
    # merge（带 jsonschema 校验）；失败时带错误重写 fields part，≤3 轮
    a2_path = os.path.join(work, "analysis2.json")
    a2_schema_path = os.path.join(skill, "templates", "schema_analysis2.json")
    merge_ok = False
    for m_round in range(1, _MAX_FIX_ROUNDS + 1):
        out = run_script(["scripts.merge_analysis2", "--structure",
                          os.path.join(work, "analysis2-structure-part.json"),
                          "--fields", os.path.join(work, "analysis2-fields-part.json"),
                          "--schema", os.path.join(work, "analysis2-schema-part.json"),
                          "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                          "--name", os.path.basename(work), "--out", a2_path],
                         cwd=skill, check=False)
        if "analysis2 已合并" in out:
            merge_ok = True
            logger.info("analysis2 merge 成功（第 %s 轮）", m_round)
            break
        # merge 失败（stderr 含 jsonschema 错误）→ 重写 fields part
        logger.warning("analysis2 merge 第 %s/%s 轮失败：%s",
                       m_round, _MAX_FIX_ROUNDS, out[:500])
        fields_part_file = os.path.join(work, "analysis2-fields-part.json")
        fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
        current = open(fields_part_file, encoding="utf-8").read()
        fix_prompt = fix.replace("{错误清单 JSON}", out)
        fix_prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
        fix_prompt += field_context
        fix_prompt += _build_schema_structure_hint(a2_schema_path)
        fix_prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
        fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True)
        open(fields_part_file, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
    else:
        raise RuntimeError(f"analysis2 merge 修正超限（{_MAX_FIX_ROUNDS} 轮）")

    # ⑦ merge 后 jsonschema 格式校验 + 修正循环（防英文键/缺字段假通过）
    a2_schema = os.path.join(skill, "templates", "schema_analysis2.json")
    for round_no in range(1, _MAX_FIX_ROUNDS + 1):
        schema_errors = _validate_json_schema(a2_path, a2_schema)
        if not schema_errors:
            break
        fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
        current = open(a2_path, encoding="utf-8").read()
        fix_prompt = fix.replace("{错误清单 JSON}", "\n".join(schema_errors))
        fix_prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
        fix_prompt += _build_schema_structure_hint(a2_schema)
        fix_prompt += _PRESERVE_INSTRUCTION + _JSON_INSTRUCTION
        fixed = chat("你是数据知识资产生成专家", fix_prompt, json_mode=True)
        open(a2_path, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
    else:
        raise RuntimeError(f"analysis2 schema 修正超限（{_MAX_FIX_ROUNDS} 轮）")

    run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                "--analysis2", a2_path,
                "--output", settings.assets_dir,
                "--name", os.path.basename(work)], cwd=skill)
    return a2_path
