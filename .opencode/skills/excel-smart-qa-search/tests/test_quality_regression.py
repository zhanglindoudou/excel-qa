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
ASSETS = os.path.join(_REPO_ROOT, "data", "knowledge-assets", "智能问数测试数据_酒店经营V1")

HIT_RATE_THRESHOLD = 0.8

# (query, 应命中的关键词集合)——按样例数据集专属
QUERIES = [
    ("哪个区域的确认收入最高", ["区域", "确认收入"]),
    ("各预订渠道的订单量", ["预订渠道", "订单"]),
    ("客人男女比例", ["性别", "客人"]),
    ("各会员等级人数", ["会员等级"]),
    ("五星级酒店有几家", ["五星", "酒店"]),
    ("各区域收入目标达成率", ["区域", "目标"]),
    ("各支付方式金额占比", ["支付方式"]),
    ("哪些房型最受欢迎", ["房型"]),
    ("月度订单数目标", ["订单数目标"]),
    ("酒店房间总数", ["房间总数"]),
    ("各酒店订单量排名", ["酒店", "订单"]),
    ("客人年龄段分布", ["年龄段"]),
]

# (必需字段, 场景名)——典型业务问题 SQL 可达性（预订事实表字段）
SQL_CASES = [
    (["确认收入"], "总量"),
    (["确认收入", "区域"], "分区域"),
    (["预订ID"], "清单"),
    (["确认收入", "预订渠道"], "分渠道"),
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
        assert c.get("来源Excel") == "智能问数测试数据_酒店经营V1.xlsx"
        assert c.get("关联说明书") == "database-spec.md"


def test_sql_reachability():
    """典型业务问题的必需字段应存在于 schema 建表定义（可跨表 join）。"""
    schema_path = os.path.join(ASSETS, "database_schema.json")
    assert os.path.exists(schema_path), f"schema 缺失: {schema_path}"
    schema = json.load(open(schema_path, encoding="utf-8"))
    col_names = {c["字段名"] for t in schema["tables"] for c in t["columns"]}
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
