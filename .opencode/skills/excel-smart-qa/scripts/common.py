# -*- coding: utf-8 -*-
"""公共 JSON 与路径工具（Task 1）。"""

import json
import os


def load_json(path):
    """读取 UTF-8 JSON 文件并解析。文件不存在抛 FileNotFoundError，非法 JSON 抛 JSONDecodeError。"""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(obj, path):
    """将对象以 UTF-8 JSON 写入 path，自动创建父目录。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


class DatasetDir:
    """数据集工作目录：管理某数据集在 work/ 下的中间产物路径。"""

    def __init__(self, base, name):
        self.root = os.path.join(base, name)
        os.makedirs(self.root, exist_ok=True)

    def work_path(self, fname):
        """返回该数据集目录下指定文件名（或相对路径）的完整路径。"""
        return os.path.join(self.root, fname)
