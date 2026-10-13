"""单位标准化单一事实源（unit-normalize-consistency）。

集中定义「哪些带单位后缀可折算为标准绝对口径、如何折算」，供入库(load_to_db)与
建表(render_assets)共同引用，杜绝两侧规则漂移导致的口径不一致。

折算语义：把带单位的值折算成同一量纲下的**基准单位数值**，使跨行/跨列可直接比较——
  比例   '%'          → ÷100（'10%' → 0.1）
  金额   '万'/'亿'    → ×1e4 / ×1e8（绝对元）
  长度   米/千米/km/公里 → 统一到「米」
  面积   平方米/公顷/平方千米/万平方米/万亩… → 统一到「平方米」

设计约束（防误伤）：
- **整串精确匹配**：值必须是「数字 + 恰好一个已登记单位」，单位后不得再挂其它字符。
  故复合形态如 '230亿港元'/'30亿元'/'万余平方米' 不在映射表内 → 不折算（币种不同无法折绝对元）。
- 计数/时间/等级等无跨单位换算需求的单位（个/家/人/年/天/岁/级/A/分/种…）一律不登记、不折算。
- 亩→平方米按 1 亩 = 666.67 ㎡ 近似（15 亩 = 10000 ㎡ 的常用换算）。
"""
import re

# 唯一权威映射：可折算单位（整串精确匹配）→ 折算到基准单位的乘数。
# 分组仅为可读性；运行时是一张扁平表，键即"合法单位字符串"。
FOLDABLE_UNITS = {
    # 比例 → 0~1
    "%": 0.01,
    # 货币数量级 → 绝对元
    "万": 1e4,
    "亿": 1e8,
    # 长度 → 米
    "米": 1.0,
    "千米": 1000.0,
    "公里": 1000.0,
    "km": 1000.0,
    # 面积 → 平方米
    "平方米": 1.0,
    "公顷": 10000.0,
    "平方千米": 1e6,
    "平方公里": 1e6,
    "万平方米": 1e4,
    "万亩": 6666.666666666667,   # 1 亩 ≈ 666.667 ㎡ × 1万
    "亩": 666.6666666666667,     # 裸亩 → 平方米
}

# 严格整串匹配：数字 + (可选空格) + 恰好一个已登记单位，后缀后不得再有其它字符。
_TRAILING_FOLD_UNIT = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*(" + "|".join(re.escape(u) for u in FOLDABLE_UNITS) + r")\s*$"
)


# 模糊量词（"多"/"余"，如 '1000多亩'/'万余平方米'）：折算前剔除，按整数量级处理。
_FUZZY_QTY = re.compile(r"[多余]")


def fold_value(v):
    """若 v 是 '数字+已登记单位(可含模糊量词 多/余)' 返回折算到基准后的 float，否则 None。"""
    if not isinstance(v, str):
        return None
    s = _FUZZY_QTY.sub("", v.strip())
    m = _TRAILING_FOLD_UNIT.match(s)
    if not m:
        return None
    return float(m.group(1)) * FOLDABLE_UNITS[m.group(2)]



def _normalize_declared_unit(unit):
    """归一化 spec 声明的单位串：去掉尾部括号注释与空白，便于精确匹配。

    LLM 常在单位字段追加编辑性说明，如 '平方米/公顷/亩（含单位文本，需剥离）'。
    折算判定只看核心单位部分，剔除任意尾部全角/半角括号注记后按斜杠切段。
    """
    s = (unit or "").strip()
    # 去掉尾部括号及其中内容（贪婪到最后一个右括号），反复至无尾括号
    s = re.sub(r"（[^（]*）\s*$", "", s).strip()
    s = re.sub(r"\([^()]*\)\s*$", "", s).strip()
    return s


def _fold_parts(unit):
    """把（已归一化的）声明单位串切成各段单位。"""
    s = _normalize_declared_unit(unit)
    if not s:
        return []
    return [p.strip() for p in s.split("/") if p.strip()]


def declared_unit_is_foldable(unit):
    """spec 声明的单位是否属于可折算类（用于建表类型决策）。
    仅当单位字符串恰为映射表中某个已知单位才算；未登记的复合/计数单位不算。"""
    return (unit or "").strip() in FOLDABLE_UNITS



# 各量纲的基准单位名，供说明书告知 LLM「本列统一到哪个单位」。
_DIM_BASE_NAME = {"length": "米", "area": "平方米"}


def base_unit_hint(unit):
    """返回该列折算后的基准单位说明串（含换算要点），供说明书指导 LLM 阈值换算。

    - 比例 '%' → '0~1 小数'（问题里 '20%' 要写成 0.2）
    - 货币 万/亿 → '元'（'3亿' 要写成 300000000）
    - 长度 → '米'（'3千米' 要写成 3000）
    - 面积 → '平方米'（'100公顷' 要写成 1000000、'1万亩'≈6667 平方米）
    非折算单位返回 None。
    """
    s = (unit or "").strip()
    if not s:
        return None
    parts = _fold_parts(unit)
    if any(p not in FOLDABLE_UNITS for p in parts):
        return None
    dims = {_UNIT_TO_DIM.get(p) for p in parts}
    if "%" in parts:
        return "0~1 小数"
    if "万" in parts or "亿" in parts:
        return "元"
    if dims == {"length"}:
        return "米"
    if dims == {"area"}:
        return "平方米"
    # 单一标度但无维度（如纯 '万'）已在上面覆盖；兜底给通用串
    return _DIM_BASE_NAME.get(next(iter(dims), None)) if None not in dims else None



# 量纲分组：同组内单位可互相折算到同一基准，允许"混单位列"整列转数值。
_DIMENSION = {
    "length": {"米", "千米", "公里", "km"},
    "area": {"平方米", "公顷", "平方千米", "平方公里", "万平方米", "万亩", "亩"},
}
_UNIT_TO_DIM = {u: dim for dim, us in _DIMENSION.items() for u in us}


def declared_unit_is_uniformly_foldable(unit):
    """声明单位是否为「单一或斜杠复合、但全部同量纲且都可折」。

    覆盖真实混单位列的声明形态，如 '平方米/公顷/亩'（全属面积）、'米/千米'（全属长度）
    → True，使这类列整列强制建 DECIMAL 并逐格折算。
    跨量纲混合（'米/千克'）或未登记单位（'港元'）→ False。
    货币 %/万/亿 视为各自独立可折（单段即 True）。
    """
    s = (unit or "").strip()
    if not s:
        return False
    parts = _fold_parts(unit)
    if not parts:
        return False
    # 每段都必须是已登记可折单位
    if any(p not in FOLDABLE_UNITS for p in parts):
        return False
    # 非度量衡(比例/货币)：单段即可，多段也要求各段本身可折（不要求同量纲，因无维度冲突）
    dims = {_UNIT_TO_DIM.get(p) for p in parts}
    if None in dims:
        # 含非度量衡的可折单位(%/万/亿)，只要都是同类标度即可（简化：允许）
        return all(p in FOLDABLE_UNITS for p in parts)
    # 度量衡：必须全部落在同一量纲，才能统一折算到一个基准
    return len(dims) == 1

