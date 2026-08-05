# -*- coding: utf-8 -*-
"""依赖检查脚本的测试（TDD Task 1）。"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import check_deps


def test_verify_returns_list():
    missing = check_deps.verify()
    assert isinstance(missing, list)


def test_openpyxl_present():
    assert "openpyxl" not in check_deps.verify()


def test_main_full_exit_code(monkeypatch):
    monkeypatch.setattr(check_deps, "verify", lambda: [])
    assert check_deps.main() == 0
