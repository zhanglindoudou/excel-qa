# -*- coding: utf-8 -*-
"""公共 JSON/路径工具的测试（TDD Task 1）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import common


def test_load_save_json_roundtrip(tmp_path):
    obj = {"名称": "运量", "列表": [1, 2], "嵌套": {"a": None}}
    p = tmp_path / "sub" / "x.json"
    common.save_json(obj, str(p))
    assert common.load_json(str(p)) == obj


def test_save_creates_dirs(tmp_path):
    p = tmp_path / "deep" / "nested" / "y.json"
    common.save_json({"k": "v"}, str(p))
    assert p.exists()


def test_load_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        common.load_json(str(tmp_path / "nope.json"))


def test_load_invalid_json(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{ not valid json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        common.load_json(str(p))


def test_dataset_dir_work_path(tmp_path):
    dd = common.DatasetDir(str(tmp_path), "数据集")
    assert dd.root == str(tmp_path / "数据集")
    assert os.path.isdir(dd.root)
    assert dd.work_path("a.json").endswith(os.path.join("数据集", "a.json"))
