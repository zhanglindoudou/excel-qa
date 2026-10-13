"""unit_norm 单一事实源测试：折算规则与复合单位排除。"""
import sys
from pathlib import Path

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
    # 复合单位不折算（后缀后还有其它字符），避免 '230亿港元' 被当纯亿误存
    assert fold_value("230亿港元") is None
    assert fold_value("30亿元") is None
    assert fold_value("1万亩") is None
    assert fold_value("74.3万平方米") is None
    assert fold_value("10亿人民币") is None


def test_no_fold_non_scalar_units():
    assert fold_value("30度") is None
    assert fold_value("35天") is None
    assert fold_value("150km") is None
    assert fold_value("19岁") is None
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
