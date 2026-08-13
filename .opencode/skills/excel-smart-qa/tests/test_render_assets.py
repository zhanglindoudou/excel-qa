# -*- coding: utf-8 -*-
"""阶段四 知识资产生成渲染的测试（TDD Task 5）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import render_assets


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
    """
    out = tmp_path / "output"
    uuid_name = "3f9a8fe712c24e79"
    render_assets.render(_structure(), _analysis1(), _analysis2(),
                         str(out), uuid_name, dataset_name="管道里程")
    ds_dir = out / uuid_name
    assert ds_dir.is_dir()  # 输出目录用 uuid
    # 说明书「数据集」标题为中文名
    md = (ds_dir / "database-spec.md").read_text(encoding="utf-8")
    assert "中文名：管道里程" in md
    dataset_section = md.split("## 数据集 / Dataset", 1)[1].split("## 整体说明", 1)[0]
    assert uuid_name not in dataset_section  # 展示名区不得出现 uuid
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
