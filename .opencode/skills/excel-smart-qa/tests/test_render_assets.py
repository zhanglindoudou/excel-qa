# -*- coding: utf-8 -*-
"""阶段四 知识资产生成渲染的测试（TDD：Task 4 渲染与装载 — database_schema 嵌 hierarchy 段）。"""
import copy
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import common, render_assets


def _structure():
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表", "header_row": 1,
            "columns": [{"name": "地区", "col_idx": 0}, {"name": "运量", "col_idx": 1}],
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1, "end_col": 2},
            "merged_cells": [],
            "fields": {
                "地区": {"type": "text", "samples": ["华东", "华北"], "null_rate": 0.0, "unique_count": 2, "min": None, "max": None},
                "运量": {"type": "number", "samples": [120, 90], "null_rate": 0.0, "unique_count": 2, "min": 90, "max": 120},
            },
        }],
        "total_rows": 2,
    }


def _analysis1():
    return {
        "业务理解": "各地区运量",
        "字段语义": [
            {"列名": "地区", "业务含义": "地区", "字段类型建议": "text", "单位": None, "枚举取值": ["华东", "华北"]},
            {"列名": "运量", "业务含义": "运量", "字段类型建议": "number", "单位": "万吨", "枚举取值": []},
        ],
        "候选逻辑模型": [{
            "表名": "运量表", "表说明": "各地区运量", "粒度": "地区",
            "字段": [
                {"字段名": "地区", "来源列": "地区", "字段类型": "VARCHAR", "字段说明": "地区", "单位": None, "主键": True},
                {"字段名": "运量", "来源列": "运量", "字段类型": "DECIMAL", "字段说明": "运量", "单位": "万吨", "主键": False},
            ],
            "表关系": [],
        }],
        "数据处理方案": [{"规则名称": "trim", "参数": {"字段": "地区", "说明": "去空格"}, "目标字段": "地区"}],
        "无依据推断说明": "",
    }


def _analysis2():
    return {
        "数据库说明书": {
            "整体说明": "记录各地区月度运量。",
            "表清单与粒度": [{"表名": "运量表", "表说明": "各地区运量", "粒度": "地区"}],
            "字段说明与用户说法映射": [
                {"表名": "运量表", "字段名": "地区", "字段说明": "货物流向地区", "用户说法": ["地区", "区域"], "单位": None},
                {"表名": "运量表", "字段名": "运量", "字段说明": "货物运量", "用户说法": ["运量"], "单位": "万吨"},
            ],
            "表关系": [],
            "指标计算规则": [{"指标名": "总运量", "计算规则": "SUM(运量)", "涉及字段": ["运量"]}],
            "字段分类": [{"字段名": "地区", "分类": "维度"}, {"字段名": "运量", "分类": "度量"}],
            "统计口径": [{"口径名": "月度", "说明": "按月汇总"}],
            "特殊数据处理": [{"说明": "无"}],
            "时间字段": [{"字段名": "月份", "类型": "date", "格式": "YYYY-MM-DD"}],
            "业务词映射": [{"业务词": "区域", "标准说法": "地区"}],
            "SQL生成规则": [{"场景": "按月查询", "规则": "GROUP BY 月份"}],
        },
        "检索Chunk": [{
            "topic": "运量概览",
            "标题": "各地区月度运量数据",
            "内容": "本数据集记录了各地区各月份的货物运量，可用于分析货物流向与运量趋势。",
            "用途说明": "回答运量相关问题",
        }],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "运量表", "表说明": "各地区运量",
                "columns": [
                    {"字段名": "地区", "字段类型": "VARCHAR", "是否可空": False, "主键": True, "默认值": None, "说明": "货物流向地区", "源列": "地区"},
                    {"字段名": "运量", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "默认值": None, "说明": "货物运量", "源列": "运量"},
                ],
                "表关系": [],
            }],
            "清洗规则": [{"表名": "运量表", "字段名": "地区", "规则": "trim", "说明": "去空格"}],
        },
        "处理说明": "样例",
    }


def _render(tmp_path):
    """调用 render_assets.render 产出全部资产。"""
    out = tmp_path / "output"
    meta = render_assets.render(_structure(), _analysis1(), _analysis2(), str(out), "数据集A")
    return out, meta


def test_render_database_spec_md(tmp_path):
    out, _ = _render(tmp_path)
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    for section in ["整体说明", "表清单与粒度", "字段说明与用户说法映射", "表关系", "指标计算规则",
                    "统计口径", "时间字段", "SQL生成规则"]:
        assert section in md


def test_render_metadata_consistent(tmp_path):
    out, meta = _render(tmp_path)
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert meta["数据库说明书"]["整体说明"] == "记录各地区月度运量。"
    assert "记录各地区月度运量" in md
    assert meta["数据库说明书"]["表清单与粒度"][0]["表名"] == "运量表"
    assert "运量表" in md


def test_render_chunk_json(tmp_path):
    out, _ = _render(tmp_path)
    chunk_dir = out / "数据集A" / "chunks" / "运量概览"
    assert (chunk_dir / "chunk.json").exists()
    chunk = json.loads((chunk_dir / "chunk.json").read_text(encoding="utf-8"))
    assert chunk["topic"] == "运量概览"
    assert "来源Excel" in chunk
    assert chunk["来源Excel"] == "t.xlsx"
    assert "关联说明书" in chunk
    assert chunk["关联说明书"] == "database-spec.md"
    assert "数据库" not in chunk["内容"] and "字段" not in chunk["内容"]


def test_render_schema_creatable(tmp_path):
    out, _ = _render(tmp_path)
    schema = json.loads((out / "数据集A" / "database_schema.json").read_text(encoding="utf-8"))
    assert schema["database_name"] == "数据集A"
    create_sql = schema["tables"][0]["create_sql"]
    assert create_sql.startswith("CREATE TABLE IF NOT EXISTS")
    assert "地区" in create_sql
    assert "运量" in create_sql


def test_render_index(tmp_path):
    out, _ = _render(tmp_path)
    index = json.loads((out / "数据集A" / "assets-index.json").read_text(encoding="utf-8"))
    assert index["来源Excel"] == "t.xlsx"
    assert "说明书" in index
    assert index["说明书"] == "database-spec.md"
    assert "schema" in index
    assert index["schema"] == "database_schema.json"
    assert "chunks" in index
    assert "运量概览" in [c["topic"] for c in index["chunks"]]


def test_render_processing_report(tmp_path):
    out, _ = _render(tmp_path)
    report = (out / "数据集A" / "处理报告.md").read_text(encoding="utf-8")
    assert "处理报告" in report
    assert "t.xlsx" in report


def _analysis2_degraded():
    """降级产物：深拷贝 _analysis2() 后移除 schema 键（步骤C失败跳过的形态）。"""
    a2 = copy.deepcopy(_analysis2())
    a2.pop("数据库schema与入库材料")
    return a2


def _render_degraded(tmp_path):
    out = tmp_path / "output"
    meta = render_assets.render(_structure(), _analysis1(), _analysis2_degraded(), str(out), "数据集A")
    return out, meta


def test_render_degraded_skips_schema_asset(tmp_path):
    out, _ = _render_degraded(tmp_path)
    ds_dir = out / "数据集A"
    assert not (ds_dir / "database_schema.json").exists(), "降级模式不应产出 database_schema.json"
    # 其余资产照常
    for fname in ["database-spec.md", "database_metadata.json", "assets-index.json",
                  "处理报告.md", "校验报告.md"]:
        assert (ds_dir / fname).exists(), f"降级模式缺失资产: {fname}"
    assert (ds_dir / "chunks" / "运量概览" / "chunk.json").exists()
    assert "运量表" in (ds_dir / "database-spec.md").read_text(encoding="utf-8")


def test_render_degraded_index_without_schema_entry(tmp_path):
    out, _ = _render_degraded(tmp_path)
    index = json.loads((out / "数据集A" / "assets-index.json").read_text(encoding="utf-8"))
    assert "schema" not in index, "降级模式 assets-index.json 不应含 schema 条目"
    assert "降级模式" in index["说明"]


def test_render_degraded_processing_report_marks(tmp_path):
    out, _ = _render_degraded(tmp_path)
    report = (out / "数据集A" / "处理报告.md").read_text(encoding="utf-8")
    assert "降级模式" in report
    assert "database_schema.json" in report and "未生成" in report
    # 非降级对照不含降级字样
    out2, _ = _render(tmp_path / "normal")
    normal = (out2 / "数据集A" / "处理报告.md").read_text(encoding="utf-8")
    assert "降级模式" not in normal


def test_render_degraded_report_refreshes_after_recovery(tmp_path):
    """处理报告 marker 对比刷新：降级→全量（恢复）与全量→降级均覆盖写。"""
    out, _ = _render_degraded(tmp_path)
    pr = out / "数据集A" / "处理报告.md"
    assert "降级模式" in pr.read_text(encoding="utf-8")
    # 恢复：全量重渲染（同一目录），报告应刷新掉降级字样
    render_assets.render(_structure(), _analysis1(), _analysis2(), str(out), "数据集A")
    recovered = pr.read_text(encoding="utf-8")
    assert "降级模式" not in recovered
    assert "database_schema.json（建表定义 + 入库材料）" in recovered
    assert (out / "数据集A" / "database_schema.json").exists()
    # 反向：再降级渲染，报告应重新标注
    render_assets.render(_structure(), _analysis1(), _analysis2_degraded(), str(out), "数据集A")
    assert "降级模式" in pr.read_text(encoding="utf-8")


def test_render_overwrite_on_rerun(tmp_path, capsys):
    """二次渲染应覆盖写入（无跳过消息），输出确定一致；并清理孤儿 chunk topic。"""
    out, _ = _render(tmp_path)

    # 在 chunks 下创建孤儿 topic 目录 + 伪造文件，验证渲染后会清理
    orphan_dir = out / "数据集A" / "chunks" / "已删除的旧Topic"
    orphan_dir.mkdir(parents=True, exist_ok=True)
    (orphan_dir / "chunk.json").write_text("{}", encoding="utf-8")
    assert orphan_dir.exists()

    render_assets.render(_structure(), _analysis1(), _analysis2(), str(out), "数据集A")
    captured = capsys.readouterr()

    # 资产文件不再有"已存在，跳过"消息（校验报告/处理报告除外）
    assert "已存在，跳过: database" not in captured.out
    assert "已存在，跳过: assets-index" not in captured.out
    assert "已存在，跳过: chunks/" not in captured.out
    # 孤儿 topic 目录被清理
    assert "已清理孤儿 chunk" in captured.out
    assert not orphan_dir.exists()
    # 资产文件仍存在且内容正确（覆盖写入）
    assert (out / "数据集A" / "database-spec.md").exists()
    assert (out / "数据集A" / "chunks" / "运量概览" / "chunk.json").exists()


def test_rendered_output_layout(tmp_path):
    """6+N 资产齐全。"""
    out, _ = _render(tmp_path)
    files = os.listdir(out / "数据集A")
    for f in ["database-spec.md", "database_metadata.json", "database_schema.json",
              "assets-index.json", "校验报告.md", "处理报告.md", "chunks"]:
        assert f in files, f"缺失资产: {f}"


# ---- Task 3: 数据集标识 uuid 化 ----

def test_render_with_uuid_name_and_chinese_dataset_name(tmp_path):
    """--name 传 uuid（目录），--dataset-name 传中文名（展示）：
    说明书「数据集」标题/database_name/索引「数据集」为中文名；dataset_id 为 uuid。
    说明书数据集区同时自述 schema uuid（LLM 写 SQL 的字典必须自包含）。
    """
    out = tmp_path / "output"
    uuid_name = "3f9a8fe712c24e79"
    render_assets.render(_structure(), _analysis1(), _analysis2(),
                         str(out), uuid_name, dataset_name="管道里程")
    ds_dir = out / uuid_name
    assert ds_dir.is_dir()  # 输出目录用 uuid
    # 说明书「数据集」标题为中文名 + schema uuid 自述
    md = (ds_dir / "database-spec.md").read_text(encoding="utf-8")
    assert "中文名：管道里程" in md
    assert f"数据集ID（schema）：{uuid_name}" in md
    # database_name 为中文名
    schema = json.loads((ds_dir / "database_schema.json").read_text(encoding="utf-8"))
    assert schema["database_name"] == "管道里程"
    # assets-index：dataset_id=uuid（顶层 + 每个 chunk），数据集=中文名
    index = json.loads((ds_dir / "assets-index.json").read_text(encoding="utf-8"))
    assert index["dataset_id"] == uuid_name
    assert index["数据集"] == "管道里程"
    assert index["chunks"] and all(c["dataset_id"] == uuid_name for c in index["chunks"])


# ---- 安全边界：SQL 标识符校验 ----

def test_create_sql_sanitizes_identifiers():
    """含 SQL 注入字符的表名/字段名必须被拒绝（抛 ValueError），不得进入 create_sql。"""
    t = {
        "表名": "恶意表; DROP TABLE x; --",
        "columns": [{"字段名": "a", "字段类型": "VARCHAR", "是否可空": True, "主键": False}],
    }
    with pytest.raises(ValueError, match="非法 表名"):
        render_assets._render_create_sql(t)
    t2 = {
        "表名": "正常表",
        "columns": [{"字段名": "c'd", "字段类型": "INT", "是否可空": True, "主键": False}],
    }
    with pytest.raises(ValueError, match="非法 字段名"):
        render_assets._render_create_sql(t2)


def test_create_sql_allows_chinese_identifiers():
    """中文表名/字段名必须保留。"""
    t = {
        "表名": "运量明细",
        "columns": [{"字段名": "月份", "字段类型": "DATE", "是否可空": False, "主键": True}],
    }
    sql = render_assets._render_create_sql(t)
    assert "运量明细" in sql
    assert "月份" in sql


# ---- Task 1: 输出目录调整 ----

def test_main_default_output_dir():
    """--output 缺省时应指向仓库根 data/knowledge-assets。"""
    ap = render_assets._build_parser()
    ns = ap.parse_args(["--structure", "s.json", "--analysis1", "a1.json",
                        "--analysis2", "a2.json", "--name", "数据集"])
    assert ns.output.endswith(os.path.join("data", "knowledge-assets"))
    assert os.path.isabs(ns.output)


# ---- Task 2: schema 建表约束增强 ----

def test_create_sql_with_constraints():
    """VARCHAR 长度、DECIMAL 精度/标度、索引标记应渲染进 create_sql。"""
    t = {
        "表名": "t",
        "columns": [
            {"字段名": "name", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 50},
            {"字段名": "amount", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "精度": 12, "标度": 2},
            {"字段名": "code", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 10, "索引": "unique"},
        ],
    }
    sql = render_assets._render_create_sql(t)
    assert "VARCHAR(50)" in sql
    assert "DECIMAL(12,2)" in sql
    assert "UNIQUE" in sql


def test_create_sql_constraint_fallback():
    """缺约束时回退默认长度/精度并返回警告。"""
    t = {"表名": "t", "columns": [
        {"字段名": "a", "字段类型": "VARCHAR", "是否可空": True, "主键": False},
        {"字段名": "b", "字段类型": "DECIMAL", "是否可空": True, "主键": False},
    ]}
    sql, warnings = render_assets._render_create_sql_with_warnings(t)
    assert "VARCHAR(255)" in sql
    assert "DECIMAL(18,2)" in sql
    assert len(warnings) == 2


# ---- Task 3: 处理报告行数修正 ----

def test_processing_report_corrected_rows():
    """表头修正后，处理报告总行数应为修正后的有效行数。"""
    st = _structure()
    st["sheets"][0]["data_range"]["end_row"] = 53
    st["total_rows"] = 51
    a1 = _analysis1()
    a1["表头确认"] = {"表头行号": 4, "列名修正": []}
    report = render_assets.render_processing_report(st, a1, _analysis2(), "数据集A")
    assert "总行数: 49" in report  # end_row 53 - 表头 4 = 49


# ---- verify 阶段修复：列级 INDEX 非法，需独立 CREATE INDEX ----

def test_create_sql_index_uses_separate_statement():
    """索引=index 应生成独立 CREATE INDEX 语句，而非列级 INDEX（非法语法）。"""
    t = {
        "表名": "t",
        "columns": [
            {"字段名": "province", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 50, "索引": "index"},
            {"字段名": "code", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 10, "索引": "unique"},
        ],
    }
    sql, extras = render_assets._render_create_sql_with_warnings(t)
    # 列定义不得含 "INDEX"（非法列级语法）
    assert "INDEX" not in sql
    assert "UNIQUE" in sql  # unique 列级是标准，保留
    # 独立 CREATE INDEX 语句生成（dict 形式）
    index_stmts = [e["stmt"] for e in extras if isinstance(e, dict) and e.get("type") == "index"]
    assert any("CREATE INDEX" in s and "province" in s for s in index_stmts)


def test_create_sql_executable_in_sqlite():
    """create_sql 与附加索引语句必须可被真实数据库执行（SQLite 模拟 PostgreSQL）。"""
    import sqlite3
    t = {
        "表名": "t",
        "columns": [
            {"字段名": "id", "字段类型": "INT", "是否可空": False, "主键": True},
            {"字段名": "province", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "长度": 50, "索引": "index"},
            {"字段名": "vol", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "精度": 10, "标度": 2},
        ],
    }
    sql, extras = render_assets._render_create_sql_with_warnings(t)
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()
    cur.execute(sql)
    for e in extras:
        if isinstance(e, dict) and e.get("type") == "index":
            cur.execute(e["stmt"])
    cur.execute("INSERT INTO t (id, province, vol) VALUES (1, '河北省', 22.73)")
    assert cur.execute("SELECT vol FROM t").fetchone()[0] == 22.73
    conn.close()


def test_render_spec_md_includes_enum_values(tmp_path):
    """说明书字段说明应包含真实枚举值（LLM 生成 SQL 时能看到取值）。"""
    from scripts.render_assets import _render_database_spec_md
    analysis2 = {
        "数据库说明书": {
            "整体说明": "测试数据集",
            "表清单与粒度": [{"表名": "dim_product", "表说明": "产品表", "粒度": "产品"}],
            "字段说明与用户说法映射": [
                {"表名": "dim_product", "字段名": "product_category", "字段说明": "产品类别",
                 "用户说法": ["产品分类"], "单位": None},
            ],
            "表关系": [],
            "字段分类": [],
            "统计口径": [],
            "特殊数据处理": [],
            "指标计算规则": [],
            "时间字段": [],
            "业务词映射": [],
            "SQL生成规则": [],
        },
        "检索Chunk": [],
    }
    enum_map = {"product_category": ["网络设备", "软件产品", "云服务"]}
    md = _render_database_spec_md(analysis2, enum_map)
    assert "网络设备" in md
    assert "软件产品" in md


def test_build_enum_map_skips_noise_columns():
    """枚举映射跳过 ID/日期/纯数字/超长列表（「名称」类与 31 值不再跳过）。"""
    from scripts.render_assets import _build_enum_map
    structure = {
        "sheets": [{
            "name": "订单明细",
            "columns": [
                {"name": "订单编号", "col_idx": 0},
                {"name": "产品类别", "col_idx": 1},
                {"name": "订单状态", "col_idx": 2},
                {"name": "单价", "col_idx": 3},
                {"name": "销售渠道", "col_idx": 4},
                {"name": "站名", "col_idx": 5},
            ],
            "fields": {
                "订单编号": {"枚举值": ["SO001", "SO002"]},
                "产品类别": {"枚举值": ["网络设备", "软件产品", "云服务"]},
                "订单状态": {"枚举值": ["处理中", "已完成"]},
                "单价": {"枚举值": [100, 200]},
                "销售渠道": {"枚举值": [f"渠道{i}" for i in range(31)]},  # 31 个值(原超长跳过用例)
                "站名": {"枚举值": ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]},
            },
        }]
    }
    analysis2 = {"数据库schema与入库材料": {"tables": [{
        "表名": "fact_order", "columns": [
            {"字段名": "order_id", "源列": "订单编号"},
            {"字段名": "product_category", "源列": "产品类别"},
            {"字段名": "order_status", "源列": "订单状态"},
            {"字段名": "unit_price", "源列": "单价"},
            {"字段名": "sales_channel", "源列": "销售渠道"},
            {"字段名": "station_name", "源列": "站名"},
        ],
    }]}}
    enum_map, totals = _build_enum_map(structure, analysis2)
    assert enum_map.get("product_category") == ["网络设备", "软件产品", "云服务"]
    assert enum_map.get("order_status") == ["处理中", "已完成"]
    # 「名称」类字段(站名)纳入
    assert enum_map.get("station_name") == ["新天唐山LNG接收站", "中石油唐山曹妃甸LNG接收站"]
    # 噪音列不注入
    assert "order_id" not in enum_map
    assert "unit_price" not in enum_map
    # 31 值不再跳过(上限 200 内注入)
    assert "sales_channel" in enum_map
    assert len(enum_map["sales_channel"]) == 31
    assert totals == {}  # 未达上限不产生截断标注


def test_build_enum_map_truncates_at_200():
    """超过 MAX_ENUM_VALUES 的枚举截断到 200，并记录真实总数。"""
    from scripts.render_assets import _build_enum_map, MAX_ENUM_VALUES
    values = [f"站{i}" for i in range(210)]  # 210 个去重值
    structure = {
        "sheets": [{
            "name": "主表",
            "columns": [{"name": "站名", "col_idx": 0}],
            "fields": {
                "站名": {"枚举值": values, "unique_count": 210},
            },
        }]
    }
    analysis2 = {"数据库schema与入库材料": {"tables": [{
        "表名": "dim_station", "columns": [
            {"字段名": "station_name", "源列": "站名"},
        ],
    }]}}
    enum_map, totals = _build_enum_map(structure, analysis2)
    assert MAX_ENUM_VALUES == 200
    assert len(enum_map["station_name"]) == 200
    assert totals["station_name"] == 210  # 全量去重数（unique_count 兜底）


def test_spec_md_truncation_marker():
    """截断字段的字段说明应标注「共N个，仅展示前200，可能不全」。"""
    from scripts.render_assets import _render_database_spec_md
    analysis2 = {
        "数据库说明书": {
            "整体说明": "测试数据集",
            "表清单与粒度": [{"表名": "dim_station", "表说明": "站点表", "粒度": "站点"}],
            "字段说明与用户说法映射": [
                {"表名": "dim_station", "字段名": "station_name", "字段说明": "站名",
                 "用户说法": ["站点"], "单位": None},
            ],
            "表关系": [],
            "字段分类": [],
            "统计口径": [],
            "特殊数据处理": [],
            "指标计算规则": [],
            "时间字段": [],
            "业务词映射": [],
            "SQL生成规则": [],
        },
        "检索Chunk": [],
    }
    enum_map = {"station_name": [f"站{i}" for i in range(200)]}
    md = _render_database_spec_md(analysis2, enum_map, totals={"station_name": 210})
    assert "仅展示前200" in md
    assert "共210个" in md
    assert "可能不全" in md


# ---- 可回答问题透传（向量化拼接前置字段，2026-08-14）----

def test_render_chunk_json_keeps_answerable_questions(tmp_path):
    """chunk.json 渲染必须保留「可回答问题」字段（向量化拼接用）。

    背景：chunk 生成提示词已要求「可回答问题」必填 2-3 条（用户 query 天然
    形态，向量化时拼接进 embedding 文本），但 _clean_chunk_meta 写死字段
    集合将其丢弃，导致拼接逻辑空转。
    """
    import copy

    a2 = copy.deepcopy(_analysis2())
    a2["检索Chunk"][0]["可回答问题"] = [
        "2026年哪个地区运量最大",
        "运量排名前10的地区是哪些",
    ]
    out_dir = tmp_path / "output"
    render_assets.render(_structure(), _analysis1(), a2, str(out_dir), "数据集A")

    chunk = json.loads((out_dir / "数据集A" / "chunks" / "运量概览" / "chunk.json")
                       .read_text(encoding="utf-8"))
    assert chunk["可回答问题"] == [
        "2026年哪个地区运量最大",
        "运量排名前10的地区是哪些",
    ]


def test_render_chunk_json_answerable_absent_ok(tmp_path):
    """无「可回答问题」字段的旧 chunk → 渲染不崩溃、不伪造字段。"""
    chunk = render_assets._clean_chunk_meta(
        {"topic": "t", "标题": "h", "内容": "c", "用途说明": "u"}, "x.xlsx")
    assert chunk["topic"] == "t"
    assert "可回答问题" not in chunk


# ---- 说明书自包含 schema uuid（LLM 写 SQL 的数据库字典，2026-08-14）----

def test_render_spec_md_contains_dataset_id(tmp_path):
    """说明书必须包含数据集 ID（schema uuid）——LLM 写 SQL 需要它定位表。

    背景：说明书是注入 SQL 生成 prompt 的数据库字典，此前只有中文名，
    schema 全靠外部注入。字典自述 schema 后 LLM 才能脱离外部拼接写准确
    的限定 SQL（"schema"."表名"）。
    """
    uuid_ds = "2f2e16efda594a8f"
    out_dir = tmp_path / "output"
    render_assets.render(_structure(), _analysis1(), _analysis2(),
                         str(out_dir), uuid_ds, dataset_name="计算机周边设备销售")
    md = (out_dir / uuid_ds / "database-spec.md").read_text(encoding="utf-8")
    assert f"- 数据集ID（schema）：{uuid_ds}" in md
    assert "计算机周边设备销售" in md  # 中文名保留（给人看的展示名）


# ---- Task 3 (enum-analysis-plan): 说明书字段标注（「枚举判定」数据驱动，2026-08-14）----


def _structure_with_fields(fields):
    """构造带「枚举判定」的 structure：fields 按 {列名: 字段画像} 传入。"""
    return {
        "file": {"path": "t.xlsx", "name": "t.xlsx"},
        "sheets": [{
            "name": "主表", "header_row": 1,
            "columns": [{"name": cname, "col_idx": i} for i, cname in enumerate(fields)],
            "data_range": {"start_row": 2, "end_row": 3, "start_col": 1, "end_col": len(fields)},
            "merged_cells": [],
            "fields": fields,
        }],
        "total_rows": 2,
    }


def _field_profile(judgement, ftype="text", values=None, unique_count=None, has_null=False,
                   samples=None, min=None, max=None, invalid_values=None):
    """字段画像（键与 parse_excel._build_sheet 产出一致，含「枚举判定」）。"""
    return {
        "type": ftype, "samples": samples or [], "null_rate": 0.0,
        "unique_count": unique_count, "min": min, "max": max,
        "枚举判定": judgement, "含空值": has_null, "枚举值": values,
        "无效值": invalid_values or [],
    }


def _a2_for_fields(field_map):
    """analysis2：字段说明映射 + schema 列（字段名 ↔ 源列 对应 structure 列名）。"""
    a2 = copy.deepcopy(_analysis2())
    a2["数据库说明书"]["字段说明与用户说法映射"] = [
        {"表名": "运量表", "字段名": fn, "字段说明": meta.get("说明", fn),
         "用户说法": meta.get("用户说法", [fn]), "单位": None}
        for fn, meta in field_map.items()
    ]
    a2["数据库schema与入库材料"]["tables"] = [{
        "表名": "运量表", "表说明": "各地区运量",
        "columns": [
            {"字段名": fn, "字段类型": "VARCHAR", "是否可空": True, "主键": False,
             "默认值": None, "说明": meta.get("说明", fn), "源列": meta["源列"]}
            for fn, meta in field_map.items()
        ],
        "表关系": [],
    }]
    return a2


def _render_spec_md_with(structure, a2, tmp_path):
    """渲染并返回 database-spec.md 内容（字段标注断言语料）。"""
    out_dir = tmp_path / "output"
    render_assets.render(structure, _analysis1(), a2, str(out_dir), "数据集A")
    return (out_dir / "数据集A" / "database-spec.md").read_text(encoding="utf-8")


def test_spec_annotation_enum_field(tmp_path):
    """判定=enum：标注（取值：…，共N个，含空值NULL，用 = / IN）——N=unique_count。"""
    st = _structure_with_fields({
        "订单状态": _field_profile("enum", values=["处理中", "已完成"],
                                   unique_count=2, has_null=True),
    })
    a2 = _a2_for_fields({"status": {"源列": "订单状态", "说明": "订单状态"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "（取值：处理中、已完成，共2个，含空值NULL，用 = / IN）" in md


def test_spec_annotation_free_text_field(tmp_path):
    """判定=free_text：标注（自由文本：示例…，用 LIKE），示例最多取 5 个。"""
    values = [f"长文本{i}" for i in range(8)]  # 8 个示例 > 5
    st = _structure_with_fields({
        "备注": _field_profile("free_text", values=values, unique_count=8),
    })
    a2 = _a2_for_fields({"note": {"源列": "备注", "说明": "备注"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "（自由文本：示例长文本0、长文本1、长文本2、长文本3、长文本4，用 LIKE）" in md
    assert "长文本5" not in md  # 示例不超过 5 个


@pytest.mark.parametrize("samples, expected", [
    (["2026-08-14", "2026-08-15"], "YYYY-MM-DD"),
    (["2026", "2026"], "YYYY"),
    (["未知格式"], "未识别格式"),
])
def test_spec_annotation_date_format(tmp_path, samples, expected):
    """判定=skip + type=date：日期格式从 samples 推断；推断不出标「未识别格式」。"""
    st = _structure_with_fields({
        "日期": _field_profile("skip", ftype="date", samples=samples),
    })
    a2 = _a2_for_fields({"dt": {"源列": "日期", "说明": "日期"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert f"（日期格式：{expected}）" in md


def test_spec_annotation_numeric_no_range(tmp_path):
    """判定=skip + type=number：不标注数值范围（用户确认不需要取值范围标注）。

    只保留日期时间格式类标注；数字字段的范围对 SQL 生成无指导价值。
    """
    st = _structure_with_fields({
        "单价": _field_profile("skip", ftype="number", min=90, max=120),
    })
    a2 = _a2_for_fields({"price": {"源列": "单价", "说明": "单价"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "数值范围" not in md
    assert "90 ~ 120" not in md


def test_spec_annotation_no_enum_noise_colname_guess(tmp_path):
    """列名含「编号」但判定=enum：仍按枚举标注（数据驱动，列名黑名单不再作主判据）。

    旧的 noise_cols 过滤会把「订单编号」直接跳过；数据驱动后只要判定=enum
    就注入取值标注——验证列名猜测逻辑已废弃。
    """
    st = _structure_with_fields({
        "订单编号": _field_profile("enum", values=["SO001", "SO002"], unique_count=2),
    })
    a2 = _a2_for_fields({"order_id": {"源列": "订单编号", "说明": "订单编号"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "（取值：SO001、SO002，共2个，用 = / IN）" in md


# ---- 无效值标注（状态枚举统计默认排除，2026-08-14）----

def test_spec_annotation_invalid_values(tmp_path):
    """枚举字段含「无效值」→ 说明书标注无效值 + 统计默认排除。"""
    st = _structure_with_fields({
        "订单状态": _field_profile("enum", values=["处理中", "已取消", "已完成", "退货"],
                                    unique_count=4, invalid_values=["已取消", "退货"]),
    })
    a2 = _a2_for_fields({"order_status": {"源列": "订单状态", "说明": "订单状态"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "无效值：已取消、退货" in md
    assert "统计默认排除" in md


def test_spec_annotation_no_invalid_values(tmp_path):
    """无无效值 → 不标注无效值段。"""
    st = _structure_with_fields({
        "等级": _field_profile("enum", values=["主干层", "干线层"], unique_count=2),
    })
    a2 = _a2_for_fields({"level": {"源列": "等级", "说明": "等级"}})
    md = _render_spec_md_with(st, a2, tmp_path)
    assert "无效值" not in md


# ---- Task 4: database_schema.json 嵌入 hierarchy 段 ----

def _hier_structure():
    return {"file": {"name": "12.xlsx"}, "sheets": [{
        "name": "12_支线管道建设库", "columns": [{"name": "序号", "col_idx": 0}],
        "fields": {}, "hierarchy": {
            "seq_col": "序号", "name_col": "项目名称",
            "level_specs": [{"level": 1, "pattern": "chinese", "example": "一"}],
            "rows": [{"row": 2, "level": 1, "name": "建设库", "path": "建设库",
                      "parent_path": None, "is_detail": False},
                     {"row": 4, "level": 3, "name": "中俄东线南段", "path": "建设库/支线管道",
                      "parent_path": "建设库/支线管道", "is_detail": True}],
            "draft": {"groups_table": "12_支线管道建设库_groups",
                      "detail_table": "12_支线管道建设库",
                      "groups_columns": [], "detail_columns": []},
            "sum_check": {}}}]}


def test_render_embeds_hierarchy(tmp_path):
    """database_schema.json 应嵌入 hierarchy 段（I3 起为列表：seq_col/sheet/两表名/
    rows/sum_check/data_start_row）。"""
    structure = _hier_structure()
    structure["sheets"][0]["data_range"] = {"start_row": 3, "end_row": 4}
    analysis2 = {"数据库说明书": {"整体说明": "", "表清单与粒度": "", "表关系": "",
                    "字段分类": "", "统计口径": "", "特殊数据处理": "",
                    "字段说明与用户说法映射": [], "指标计算规则": "", "时间字段": "",
                    "业务词映射": "", "SQL生成规则": ""},
                 "检索Chunk": [],
                 "数据库schema与入库材料": {"tables": [{"表名": "12_支线管道建设库",
                     "表说明": "", "columns": [], "表关系": []}], "清洗规则": []}}
    out = render_assets.render(structure, {}, analysis2, str(tmp_path), "abc123")
    schema = common.load_json(str(tmp_path / "abc123" / "database_schema.json"))
    assert isinstance(schema["hierarchy"], list) and len(schema["hierarchy"]) == 1
    assert schema["hierarchy"][0]["groups_table"] == "12_支线管道建设库_groups"
    assert schema["hierarchy"][0]["rows"][0]["path"] == "建设库"
    assert schema["hierarchy"][0]["data_start_row"] == 3


def test_render_omits_hierarchy_for_plain_structure(tmp_path):
    """非层级结构（sheets 无 hierarchy 键）渲染的 database_schema.json 不含 hierarchy 键，
    说明书也不含「层级结构」章节。"""
    out, _ = _render(tmp_path)
    schema = common.load_json(str(out / "数据集A" / "database_schema.json"))
    assert "hierarchy" not in schema
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert "层级结构" not in md


def test_spec_has_hierarchy_section(tmp_path):
    """层级表说明书追加「层级结构」章节：结构说明/强制口径/合计校验标注/重名分组提示。"""
    structure = _hier_structure()
    structure["sheets"][0]["hierarchy"]["sum_check"] = {"2": {"长度 （公里）": "total"}}
    # 触发重名分组分支：建设库与前期库下各有「支线管道」组（design spec 示例重名，
    # 用完整路径限定）。_hier_structure 与 test_render_embeds_hierarchy 共用，
    # 故不改 fixture，仅在本测试副本中追加行。
    structure["sheets"][0]["hierarchy"]["rows"].extend([
        {"row": 9, "level": 1, "name": "前期库", "path": "前期库",
         "parent_path": None, "is_detail": False},
        {"row": 10, "level": 2, "name": "支线管道", "path": "前期库/支线管道",
         "parent_path": "前期库", "is_detail": False},
        {"row": 11, "level": 2, "name": "支线管道", "path": "建设库/支线管道",
         "parent_path": "建设库", "is_detail": False},
    ])
    analysis2 = {  # 与 test_render_embeds_hierarchy 相同的最小结构
        "数据库说明书": {"整体说明": "", "表清单与粒度": "", "表关系": "",
            "字段分类": "", "统计口径": "", "特殊数据处理": "",
            "字段说明与用户说法映射": [], "指标计算规则": "", "时间字段": "",
            "业务词映射": "", "SQL生成规则": ""},
        "检索Chunk": [],
        "数据库schema与入库材料": {"tables": [{"表名": "12_支线管道建设库",
            "表说明": "", "columns": [], "表关系": []}], "清洗规则": []}}
    render_assets.render(structure, {}, analysis2, str(tmp_path), "abc123")
    spec = (tmp_path / "abc123" / "database-spec.md").read_text(encoding="utf-8")
    assert "层级结构" in spec
    assert "建设库/支线管道" in spec
    assert "合计值" in spec and "重名" in spec


def test_render_injects_derived_markers_from_draft(tmp_path):
    """回归：database_schema.json 的层级表列必须带 派生 标记（来自结构描述草案）——
    否则 load_postgres 无法识别 id/level/parent/path 派生列（生产实测「层级表未知列: id」）。"""
    from scripts import render_assets, common
    structure = _hier_structure()
    structure["sheets"][0]["hierarchy"]["draft"] = {
        "groups_table": "12_支线管道建设库_groups",
        "detail_table": "12_支线管道建设库",
        "groups_columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""},
            {"字段名": "序号", "字段类型": "VARCHAR", "长度": 20, "源列": "序号", "派生": None, "说明": ""}],
        "detail_columns": [
            {"字段名": "id", "字段类型": "INT", "源列": None, "派生": "id", "说明": ""},
            {"字段名": "路径", "字段类型": "VARCHAR", "长度": 500, "源列": None, "派生": "path", "说明": ""}],
    }
    analysis2 = {  # 同 test_render_embeds_hierarchy 的最小结构
        "数据库说明书": {"整体说明": "", "表清单与粒度": "", "表关系": "",
            "字段分类": "", "统计口径": "", "特殊数据处理": "",
            "字段说明与用户说法映射": [], "指标计算规则": "", "时间字段": "",
            "业务词映射": "", "SQL生成规则": ""},
        "检索Chunk": [],
        "数据库schema与入库材料": {"tables": [
            {"表名": "12_支线管道建设库_groups", "表说明": "", "columns": [
                {"字段名": "id", "字段类型": "INT", "源列": None},
                {"字段名": "序号", "字段类型": "VARCHAR", "长度": 20, "源列": "序号"}],
             "表关系": []},
            {"表名": "12_支线管道建设库", "表说明": "", "columns": [
                {"字段名": "id", "字段类型": "INT", "源列": None},
                {"字段名": "路径", "字段类型": "VARCHAR", "长度": 500, "源列": None}],
             "表关系": []}],
            "清洗规则": []}}
    render_assets.render(structure, {}, analysis2, str(tmp_path), "abc123")
    schema = common.load_json(str(tmp_path / "abc123" / "database_schema.json"))
    by_table = {t["表名"]: {c["字段名"]: c.get("派生") for c in t["columns"]} for t in schema["tables"]}
    assert by_table["12_支线管道建设库_groups"]["id"] == "id"
    assert by_table["12_支线管道建设库"]["id"] == "id"
    assert by_table["12_支线管道建设库"]["路径"] == "path"
    assert by_table["12_支线管道建设库_groups"]["序号"] is None  # 非派生列不注入


def test_render_spec_unit_column_annotation(tmp_path):
    """带单位数值列 + 数值型入库 DDL（DECIMAL）→ 标注「已按数值存储，禁止 CAST」，
    不再指导 REGEXP_REPLACE（对 numeric 列包装会报函数签名错误）。"""
    st = _structure()
    st["sheets"][0]["fields"]["运量"] = {
        "type": "text", "samples": ["30天", "35天"], "null_rate": 0.0,
        "unique_count": 2, "min": None, "max": None,
        "枚举判定": "enum", "枚举值": ["30天", "35天"], "数值单位": "天",
    }
    out = tmp_path / "output"
    render_assets.render(st, _analysis1(), _analysis2(), str(out), "数据集A")
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert "带单位数值列" in md
    assert "已按数值存储" in md
    assert "禁止 CAST/REGEXP_REPLACE" in md
    assert "用 = / IN" not in md


def test_render_spec_unit_column_text_ddl_keeps_cast_guidance(tmp_path):
    """带单位数值列 + VARCHAR 入库 DDL → 仍标注 CAST(REGEXP_REPLACE) 剥单位指引。"""
    st = _structure()
    st["sheets"][0]["fields"]["运量"] = {
        "type": "text", "samples": ["30天", "35天"], "null_rate": 0.0,
        "unique_count": 2, "min": None, "max": None,
        "枚举判定": "enum", "枚举值": ["30天", "35天"], "数值单位": "天",
    }
    a2 = _analysis2()
    for t in a2["数据库schema与入库材料"]["tables"]:
        for c in t.get("columns", []):
            if c.get("字段名") == "运量":
                c["字段类型"] = "VARCHAR"
                c["长度"] = 64
    out = tmp_path / "output"
    render_assets.render(st, _analysis1(), a2, str(out), "数据集A")
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert "带单位数值列" in md
    assert "REGEXP_REPLACE" in md
    assert "已按数值存储" not in md


def test_render_spec_relation_join_key(tmp_path):
    """表关系渲染必须包含关联键（P0-1：说明书显式关联键供 SQL JOIN 使用）。"""
    a2 = _analysis2()
    a2["数据库说明书"]["表关系"] = [
        {"表名": "运量表", "关联表": "目标表", "关联方式": "多对一", "说明": "按地区关联", "关联字段": "地区 = 目标地区"},
    ]
    out = tmp_path / "output"
    render_assets.render(_structure(), _analysis1(), a2, str(out), "数据集A")
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert "关联键：地区 = 目标地区" in md


def test_render_metric_unit_in_spec(tmp_path):
    """指标计算规则含「单位」字段 → 说明书指标规则行包含单位（P1-6）。"""
    a2 = _analysis2()
    a2["数据库说明书"]["指标计算规则"] = [
        {"指标名": "总运量", "计算规则": "SUM(运量)", "涉及字段": ["运量"], "单位": "万吨"}
    ]
    out = tmp_path / "output"
    render_assets.render(_structure(), _analysis1(), a2, str(out), "数据集A")
    md = (out / "数据集A" / "database-spec.md").read_text(encoding="utf-8")
    assert "单位：万吨" in md


def test_coerce_unit_numeric_percent_wan_yi():
    """T3: 可折算单位(%/万/亿)列在建表前强制 DECIMAL，不依赖 LLM draft 类型。"""
    from scripts.render_assets import _coerce_unit_numeric
    tables = [{"表名": "t", "columns": [
        {"字段名": "revenue_ratio", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "registered_capital", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "temperature", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "brand_id", "字段类型": "VARCHAR", "业务角色": "identifier", "主键": True},
    ]}]
    fa = {
        "revenue_ratio": {"数值单位": "%"},
        "registered_capital": {"数值单位": "万元"},   # 含"万"子串? 需精确匹配
        "temperature": {"数值单位": "度"},
        "brand_id": {"数值单位": None},
    }
    _coerce_unit_numeric(tables, fa)
    cols = {c["字段名"]: c for c in tables[0]["columns"]}
    assert cols["revenue_ratio"]["字段类型"] == "DECIMAL"      # % → DECIMAL
    assert cols["temperature"]["字段类型"] == "VARCHAR"        # 度 → 不动
    assert cols["brand_id"]["字段类型"] == "VARCHAR"           # identifier → 跳过


def test_coerce_unit_numeric_exact_unit_match():
    """仅裸单位 %(万/亿) 折算建 DECIMAL；复合单位(万元/亿港元)不折算，与值折算规则对齐。

    真实数据里 capital 列值多为 '5000万'/'1亿'（裸单位），值级 fold_value 逐格折算；
    但 spec 若声明复合单位 '亿元'/'亿港元' 则不强制 DECIMAL，避免 '230亿港元' 被当纯亿误存。
    两侧规则以 unit_norm 为唯一事实源，绝不漂移。
    """
    from scripts.render_assets import _coerce_unit_numeric
    tables = [{"表名": "t", "columns": [
        {"字段名": "cap_wan", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "rev_yi", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "hkd", "字段类型": "VARCHAR", "业务角色": "measure"},
        {"字段名": "deg", "字段类型": "VARCHAR", "业务角色": "measure"},
    ]}]
    fa = {"cap_wan": {"数值单位": "万"}, "rev_yi": {"数值单位": "亿"},
          "hkd": {"数值单位": "亿港元"}, "deg": {"数值单位": "度"}}
    _coerce_unit_numeric(tables, fa)
    cols = {c["字段名"]: c for c in tables[0]["columns"]}
    assert cols["cap_wan"]["字段类型"] == "DECIMAL"   # 裸 万 → 折算
    assert cols["rev_yi"]["字段类型"] == "DECIMAL"    # 裸 亿 → 折算
    assert cols["hkd"]["字段类型"] == "VARCHAR"       # 亿港元 → 不折算
    assert cols["deg"]["字段类型"] == "VARCHAR"       # 度 → 不折算



# ---- 缺陷⑤：普通表字段名含空格未清洗导致建表报错 ----

def test_create_sql_cleans_space_in_field_name():
    """字段名含空格（如 'Academic Year'）应确定性清洗为下划线，不再报错。

    复现 BIRD california_schools：普通表路径（非层级表）下 analysis2 字段名
    直接沿用原始列名 'Academic Year'，旧 _safe_identifier 遇空格抛 ValueError
    致 render_assets 崩溃、入库失败。层级表路径本有 _clean_field_name 清洗，
    普通表缺此兜底。清洗仅作用于「字段名」，「源列」保持原始名供装载映射。
    """
    t = {
        "表名": "frpm",
        "columns": [
            {"字段名": "Academic Year", "源列": "Academic Year", "字段类型": "VARCHAR",
             "是否可空": True, "主键": False},
            {"字段名": "Enrollment (K-12)", "源列": "Enrollment (K-12)",
             "字段类型": "INT", "是否可空": True, "主键": False},
        ],
    }
    sql, extras = render_assets._render_create_sql_with_warnings(t)
    assert "Academic_Year" in sql, f"空格应清洗为下划线: {sql}"
    assert "Academic Year" not in sql.split("(")[0], "非法空格不得留在标识符中"
    # 源列不被破坏：清洗只改字段名，源列仍是原始 'Academic Year'（load 靠它映射单元格）
    assert t["columns"][0]["源列"] == "Academic Year"


def test_create_sql_still_rejects_injection_chars():
    """清洗不得放松安全边界：SQL 注入字符（引号/分号/注释符）仍须拒绝。"""
    t = {
        "表名": "正常表",
        "columns": [{"字段名": "a'; DROP TABLE x; --", "源列": "x",
                     "字段类型": "VARCHAR", "是否可空": True, "主键": False}],
    }
    with pytest.raises(ValueError, match="非法 字段名"):
        render_assets._render_create_sql_with_warnings(t)


def test_cleaned_field_name_dedup_collision():
    """清洗后重名的字段追加 _2/_3 去重（对齐 hierarchy 规则）。"""
    t = {
        "表名": "t",
        "columns": [
            {"字段名": "a b", "源列": "a b", "字段类型": "INT", "是否可空": True, "主键": False},
            {"字段名": "a-b", "源列": "a-b", "字段类型": "INT", "是否可空": True, "主键": False},
        ],
    }
    sql, _ = render_assets._render_create_sql_with_warnings(t)
    assert "a_b" in sql and "a_b_2" in sql, f"重名应去重: {sql}"
