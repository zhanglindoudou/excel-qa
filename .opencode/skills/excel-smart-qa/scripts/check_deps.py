# -*- coding: utf-8 -*-
"""依赖检查脚本（Task 1）。"""

import importlib.util

REQUIRED = ["openpyxl", "pandas", "jsonschema", "xlrd"]


def verify():
    """返回缺失依赖模块名列表；全部已装则为空列表。"""
    missing = []
    for mod in REQUIRED:
        if importlib.util.find_spec(mod) is None:
            missing.append(mod)
    return missing


def main():
    missing = verify()
    if missing:
        print("缺失依赖: " + ", ".join(missing))
        print("执行: pip install " + " ".join(missing))
        return 1
    print("依赖完整: " + ", ".join(REQUIRED))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
