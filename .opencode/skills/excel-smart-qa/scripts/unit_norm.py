"""单位标准化单一事实源（unit-normalize-consistency）。

集中定义「哪些带单位后缀可折算为标准绝对口径、如何折算」，供入库(load_to_db)与
建表(render_assets)共同引用，杜绝两侧规则漂移导致的口径不一致。

折算语义：把带中文数量级/百分比单位的值折算成可直接数值比较的标准量——
  比例 '%'      → ÷100（'10%' → 0.1）
  金额 '万'     → ×1e4（'5000万' → 50000000）
  金额 '亿'     → ×1e8（'1亿' → 100000000）

设计约束（防误伤）：
- 只认**独立成词**的 % / 万 / 亿；复合单位（亿港元、万亩、万余平方米…）不折算，
  避免把「230亿港元」当纯「亿」处理。判定用整串精确匹配，非子串包含。
- 计数/时间/度量衡/等级等其它单位（个/家/人/年/天/km/米/度/级…）一律不折算，
  维持原量纲（下游走前导数字提取）。
"""
import re

# 唯一权威映射：可折算后缀 → 乘数
FOLDABLE_UNITS = {"%": 0.01, "万": 1e4, "亿": 1e8}

# 严格整串匹配：数字 + (可选空格) + 恰好一个可折算后缀，后缀后不得再有其它字符。
# 因此 '亿港元'/'万亩' 不匹配（后缀后还有字），只有裸 '万'/'亿'/'%' 触发。
_TRAILING_FOLD_UNIT = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*(" + "|".join(re.escape(u) for u in FOLDABLE_UNITS) + r")\s*$"
)


def fold_value(v):
    """若 v 是 '数字+可折算单位' 返回折算后的 float，否则 None。不做开关判断。"""
    if not isinstance(v, str):
        return None
    m = _TRAILING_FOLD_UNIT.match(v)
    if not m:
        return None
    return float(m.group(1)) * FOLDABLE_UNITS[m.group(2)]


def declared_unit_is_foldable(unit):
    """spec 声明的单位是否属于可折算类（用于建表类型决策）。
    仅当单位字符串恰为 %/万/亿 之一才算；'亿元'/'港元' 等复合不算，避免误建 DECIMAL。"""
    return (unit or "").strip() in FOLDABLE_UNITS
