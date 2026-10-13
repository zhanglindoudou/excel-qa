"""unit_norm 单一事实源测试：折算规则与复合单位排除。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.unit_norm import fold_value, declared_unit_is_foldable


def test_fold_percent():
    assert fold_value("10%") == 0.1
    assert fold_value("80%") == 0.8
    assert fold_value("100%") == 1.0
    assert fold_value("-5%") == -0.05


def test_fold_wan_yi():
    assert fold_value("5000万") == 50000000.0
    assert fold_value("10万") == 100000.0
    assert fold_value("1亿") == 100000000.0
    assert fold_value("288亿") == 28800000000.0
    assert fold_value("1.5亿") == 150000000.0


def test_no_fold_compound_units():
    # 货币复合（币种不同无法折绝对元）不折算。
    # 注：面积复合 '万亩'/'万平方米' 属有意纳入范围（见 test_fold_area_to_square_meter），不在此列。
    assert fold_value("230亿港元") is None
    assert fold_value("30亿元") is None
    assert fold_value("1万亩") == pytest.approx(6666.67, rel=1e-4)  # 面积亩→㎡
    assert fold_value("74.3万平方米") == 743000.0



def test_no_fold_non_scalar_units():
    # 计数/时间/等级/温度等无跨单位换算需求的单位不折算。
    # 注：km/千米/米 属长度（见 test_fold_length_to_meter），已纳入折算，不在此列。
    assert fold_value("30度") is None
    assert fold_value("35天") is None
    assert fold_value("19岁") is None
    assert fold_value("7级") is None
    assert fold_value("L360M") is None
    assert fold_value(None) is None
    assert fold_value(42) is None  # 非字符串



def test_declared_unit_exact_foldable_only():
    assert declared_unit_is_foldable("%") is True
    assert declared_unit_is_foldable("万") is True
    assert declared_unit_is_foldable("亿") is True
    assert declared_unit_is_foldable("万元") is False   # 复合不算
    assert declared_unit_is_foldable("亿元") is False
    assert declared_unit_is_foldable("港元") is False
    assert declared_unit_is_foldable("度") is False
    assert declared_unit_is_foldable("") is False
    assert declared_unit_is_foldable(None) is False


def test_consistency_ddl_and_value_aligned():
    """核心不变量：声明单位可折 => 该单位的裸值也能折算，两侧永不分叉。"""
    for u in ["%", "万", "亿"]:
        assert declared_unit_is_foldable(u)
        sample = f"5{u}"
        assert fold_value(sample) is not None


# ── 度量衡扩展：同量纲跨单位统一到基准 ──────────────────────────────

def test_fold_length_to_meter():
    # 长度统一到「米」
    assert fold_value("500米") == 500.0
    assert fold_value("3千米") == 3000.0
    assert fold_value("150km") == 150000.0
    assert fold_value("42km") == 42000.0
    assert fold_value("5公里") == 5000.0


def test_fold_area_to_square_meter():
    # 面积统一到「平方米」
    assert fold_value("400平方米") == 400.0
    assert fold_value("86公顷") == 860000.0
    assert fold_value("188.95平方千米") == 188950000.0
    assert fold_value("74.3万平方米") == 743000.0
    assert fold_value("1万亩") == pytest.approx(6666.67, rel=1e-4)


def test_area_mixed_units_comparable():
    """混单位列折算后跨行可比：1000亩 vs 50万平方米 都归一到平方米。"""
    a = fold_value("1000亩")      # ≈ 666670 ㎡
    b = fold_value("50万平方米")  # = 500000 ㎡
    assert a is not None and b is not None
    assert a > b                  # 66.7万㎡ > 50万㎡（不折算则无法比较）



def test_no_fold_currency_compound_still():
    """货币复合(币种不同)仍不折, 与面积复合区分开。"""
    assert fold_value("230亿港元") is None
    assert fold_value("30亿元") is None
    assert fold_value("10亿人民币") is None
    assert fold_value("150台币") is None


def test_declared_unit_measurement_foldable():
    from scripts.unit_norm import declared_unit_is_foldable
    assert declared_unit_is_foldable("米") is True
    assert declared_unit_is_foldable("千米") is True
    assert declared_unit_is_foldable("公顷") is True
    assert declared_unit_is_foldable("平方米") is True
    assert declared_unit_is_foldable("万亩") is True
    # 计数/时间/等级仍不可折
    assert declared_unit_is_foldable("个") is False
    assert declared_unit_is_foldable("年") is False
    assert declared_unit_is_foldable("岁") is False
    assert declared_unit_is_foldable("级") is False



def test_uniformly_foldable_composite_same_dimension():
    """斜杠复合但同量纲的声明（混单位列）判定为可整列折算。"""
    from scripts.unit_norm import declared_unit_is_uniformly_foldable as f
    assert f("平方米/公顷/亩") is True      # 全属面积
    assert f("米/千米") is True            # 全属长度
    assert f("万平方米/平方千米") is True   # 全属面积
    # 跨量纲混合不可统一
    assert f("米/千克") is False
    # 含未登记单位不可折
    assert f("平方米/港元") is False
    # 单一单位
    assert f("%") is True
    assert f("万") is True
    assert f("个") is False
    assert f("") is False


def test_fold_fuzzy_quantity_infix():
    """模糊量词 '多'/'余' 折算前剔除，按整数量级处理。"""
    assert fold_value("1000多亩") == pytest.approx(666666.7, rel=1e-4)  # 1000亩
    assert fold_value("600余亩") == pytest.approx(400000.0, rel=1e-4)   # 600亩
    assert fold_value("3万多") == 30000.0          # 剔模糊量词后 '3万'
    # 无前置数字的纯量级串（'万余平方米'）不折——避免臆造数值，保持原样更安全
    assert fold_value("万余平方米") is None



def test_declared_unit_with_editorial_parenthetical():
    """LLM 在单位字段追加编辑注释（如 '平方米/公顷/亩（含单位文本，需剥离）'），
    折算判定应剔除尾部括号只看核心单位。"""
    from scripts.unit_norm import declared_unit_is_uniformly_foldable as f, base_unit_hint as h
    u = "平方米/公顷/平方公里/亩（含单位文本，需剥离）"
    assert f(u) is True
    assert h(u) == "平方米"
    # 半角括号同样处理
    assert f("米/千米(混合)") is True
    # 非折算单位带注释仍不折
    assert f("度（温度）") is False
