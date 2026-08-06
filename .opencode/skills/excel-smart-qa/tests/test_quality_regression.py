# -*- coding: utf-8 -*-
"""质量回归：Chunk 命中率 + SQL 可达性（Task 5）。

query 集合按样例数据集专属——新数据集需更新 QUERIES 与 SQL_CASES。
测试资产由端到端流水线生成至仓库根 data/knowledge-assets/<数据集名>/。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 仓库根 = skill 目录向上 3 级（scripts -> skill -> skills -> .opencode -> 仓库根）
_SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_SKILL_ROOT)))
ASSETS = os.path.join(_REPO_ROOT, "data", "knowledge-assets", "LNG接收站-进口量-预测-年")

HIT_RATE_THRESHOLD = 0.8

# (query, 应命中的关键词集合)——按样例数据集专属
QUERIES = [
    ("中国LNG进口量预测", ["LNG", "进口量", "预测"]),
    ("接收站有哪些", ["接收站"]),
    ("各省进口对比", ["各省", "分省"]),
    ("液化天然气接收站分布", ["液化天然气", "接收站", "分布"]),
    ("唐山接收站", ["唐山"]),
    ("天然气供应", ["天然气", "供应"]),
    ("进口能力", ["进口能力", "进口量"]),
    ("区域分布", ["区域", "分布"]),
    ("广东省有哪些接收站", ["广东省", "接收站"]),
    ("深圳大鹏LNG", ["深圳大鹏"]),
    ("进口量单位是什么", ["单位", "亿方", "口径"]),
    ("江苏有几个接收站", ["江苏省", "接收站"]),
]

# (必需字段, 场景名)——典型业务问题 SQL 可达性
SQL_CASES = [
    (["import_volume"], "总量"),
    (["import_volume", "province"], "分省"),
    (["station_name"], "清单"),
    (["station_name", "import_volume"], "最大站"),
]


def _load_chunks():
    chunks = []
    root = os.path.join(ASSETS, "chunks")
    if not os.path.isdir(root):
        return []
    for d, _dirs, files in os.walk(root):
        for fn in files:
            if fn == "chunk.json":
                chunks.append(json.load(open(os.path.join(d, fn), encoding="utf-8")))
    return chunks


def test_chunk_hit_rate():
    """典型 query 应命中 Chunk，命中率不低于阈值。"""
    chunks = _load_chunks()
    assert chunks, f"样例资产缺失: {ASSETS}（先运行端到端流水线生成）"
    texts = [c["内容"] for c in chunks]
    hits = 0
    for _q, kws in QUERIES:
        if any(k in txt for txt in texts for k in kws):
            hits += 1
    rate = hits / len(QUERIES)
    assert rate >= HIT_RATE_THRESHOLD, f"Chunk 命中率 {hits}/{len(QUERIES)}={rate:.0%} < {HIT_RATE_THRESHOLD:.0%}"


def test_chunk_metadata_links():
    """Chunk 元数据应指向来源 Excel 与关联说明书。"""
    chunks = _load_chunks()
    assert chunks, f"样例资产缺失: {ASSETS}"
    for c in chunks:
        assert c.get("来源Excel") == "LNG接收站-进口量-预测-年.xlsx"
        assert c.get("关联说明书") == "database-spec.md"


def test_sql_reachability():
    """典型业务问题的必需字段应存在于 schema 建表定义。"""
    schema_path = os.path.join(ASSETS, "database_schema.json")
    assert os.path.exists(schema_path), f"schema 缺失: {schema_path}"
    schema = json.load(open(schema_path, encoding="utf-8"))
    table = schema["tables"][0]
    col_names = {c["字段名"] for c in table["columns"]}
    for need, label in SQL_CASES:
        missing = [n for n in need if n not in col_names]
        assert not missing, f"{label}: 缺字段 {missing}"


def test_schema_has_constraints():
    """建表定义应含字段约束（VARCHAR 长度或 DECIMAL 精度，或回退警告记录）。"""
    schema_path = os.path.join(ASSETS, "database_schema.json")
    assert os.path.exists(schema_path)
    schema = json.load(open(schema_path, encoding="utf-8"))
    create_sql = schema["tables"][0]["create_sql"]
    has_length = "VARCHAR(" in create_sql
    has_precision = "DECIMAL(" in create_sql
    has_fallback = "schema约束回退警告" in schema and schema["schema约束回退警告"]
    assert has_length or has_precision or has_fallback, "建表定义既无约束也无回退警告"
