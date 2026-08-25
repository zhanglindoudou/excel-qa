# -*- coding: utf-8 -*-
"""端到端测试：模拟 SKILL 五阶段流水线（TDD Task 7）。"""
import json
import os
import re
import sys

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import common, db_utils, load_to_db, parse_excel, render_assets, validate_assets, validate_logical
from scripts.hierarchy import draft_errors

SAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "samples")
HIER_FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "hierarchy")


def _copy_fixture(tmp_path, fixture_name, local_name):
    """把 tests/fixtures/hierarchy/ 下的参考文件复制到 tmp_path（避免写原资产）。"""
    dst = tmp_path / local_name
    with open(os.path.join(HIER_FIXTURES, fixture_name), "rb") as f:
        dst.write_bytes(f.read())
    return dst


def _draft_tables(draft):
    """按程序草案构造分析2 tables（表名/字段名/类型固定，仅填字段说明）。"""
    return [
        {"表名": draft["groups_table"], "表说明": "层级表（每个上级行一行）",
         "columns": draft["groups_columns"], "表关系": []},
        {"表名": draft["detail_table"], "表说明": "明细表（叶子行全部数据）",
         "columns": draft["detail_columns"], "表关系": []},
    ]


def _hierarchy_manual(draft):
    """层级文件最小化分析2：说明书字段按草案列生成（仅 e2e 渲染验证用）。"""
    spec_fields = []
    for tname, cols in ((draft["groups_table"], draft["groups_columns"]),
                        (draft["detail_table"], draft["detail_columns"])):
        for c in cols:
            spec_fields.append({"表名": tname, "字段名": c["字段名"],
                                "字段说明": c.get("说明") or c["字段名"],
                                "用户说法": [c["字段名"]], "单位": None})
    return {
        "数据库说明书": {
            "整体说明": "层级序号表端到端样例。",
            "表清单与粒度": [{"表名": draft["groups_table"], "表说明": "层级表", "粒度": "上级行"},
                            {"表名": draft["detail_table"], "表说明": "明细表", "粒度": "叶子行"}],
            "字段说明与用户说法映射": spec_fields,
            "表关系": [], "指标计算规则": [], "字段分类": [], "统计口径": [],
            "特殊数据处理": [], "时间字段": [], "业务词映射": [], "SQL生成规则": [],
        },
        "检索Chunk": [],
        "数据库schema与入库材料": {"tables": _draft_tables(draft), "清洗规则": []},
    }


def _run_pipeline(xlsx_path, work_dir, output_dir, name, analysis1, analysis2):
    """模拟 SKILL 编排：阶段一 → 三 → 四 → 五（LLM 分析用参数注入）。"""
    # 阶段一：结构解析
    structure = parse_excel.parse(xlsx_path)
    dd = common.DatasetDir(work_dir, name)
    struct_path = dd.work_path("结构描述.json")
    common.save_json(structure, struct_path)

    # 阶段三：逻辑校验（analysis1 已由 LLM 提供且通过校验）
    errors = validate_logical.validate(structure, analysis1)
    assert not any(e["severity"] == "error" for e in errors), errors

    # 阶段四：资产生成
    a1_path = dd.work_path("analysis1.json")
    a2_path = dd.work_path("analysis2.json")
    common.save_json(analysis1, a1_path)
    common.save_json(analysis2, a2_path)
    render_assets.render(structure, analysis1, analysis2, output_dir, name)

    # 阶段五：一致性校验
    chunks = []
    chunks_root = os.path.join(output_dir, name, "chunks")
    if os.path.isdir(chunks_root):
        for root, _dirs, files in os.walk(chunks_root):
            for fn in files:
                if fn == "chunk.json":
                    chunks.append(common.load_json(os.path.join(root, fn)))
    errs = validate_assets.validate(structure, analysis1, analysis2, chunks)
    assert not any(e["severity"] == "error" for e in errs), errs

    return os.path.join(output_dir, name)


def _make_wide_sample(path):
    """宽表_合并单元格.xlsx：表头非首行、合并单元格表头、宽表多列、空值与混合类型。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "运量统计"
    ws.append(["2025 年度货物运量统计表"])
    ws.append(["单位：万吨"])
    ws.merge_cells("A3:D3")
    ws["A3"] = "核心指标"
    ws.append(["地区", "运量", "日期", "备注"])
    ws.append(["华东", 120, "2025-01-01", ""])
    ws.append(["华北", None, "2025-02-01", "含中转"])
    ws.append(["华南", "90.5", "2025-03-01", None])
    wb.save(str(sample_path := str(path)))


def _make_long_sample(path):
    """长表_合计与其中_多Sheet.xlsx：长表、合计行与其中行、多 Sheet、日期列。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "月度明细"
    ws.append(["月份", "地区", "指标", "数值"])
    ws.append(["2025-01", "华东", "运量", 100])
    ws.append(["2025-01", "华东", "其中：铁路", 60])
    ws.append(["2025-01", "合计", "运量", 200])
    ws.append(["2025-02", "华北", "运量", 80])
    ws2 = wb.create_sheet("口径说明")
    ws2.append(["指标", "口径"])
    ws2.append(["运量", "月度总运量"])
    wb.save(str(path))


def _analysis1_for_wide():
    return {
        "业务理解": "各地区月度运量统计",
        "字段语义": [
            {"列名": "地区", "业务含义": "货物流向地区", "字段类型建议": "text", "单位": None, "枚举取值": ["华东", "华北", "华南"]},
            {"列名": "运量", "业务含义": "当月货物运量", "字段类型建议": "number", "单位": "万吨", "枚举取值": []},
            {"列名": "日期", "业务含义": "统计月份", "字段类型建议": "date", "单位": None, "枚举取值": []},
            {"列名": "备注", "业务含义": "补充说明", "字段类型建议": "text", "单位": None, "枚举取值": []},
        ],
        "候选逻辑模型": [{
            "表名": "运量明细", "表说明": "各地区月度运量", "粒度": "地区-月份",
            "字段": [
                {"字段名": "地区", "来源列": "地区", "字段类型": "VARCHAR", "字段说明": "货物流向地区", "单位": None, "主键": False},
                {"字段名": "运量", "来源列": "运量", "字段类型": "DECIMAL", "字段说明": "当月货物运量", "单位": "万吨", "主键": False},
                {"字段名": "月份", "来源列": "日期", "字段类型": "DATE", "字段说明": "统计月份", "单位": None, "主键": True},
                {"字段名": "备注", "来源列": "备注", "字段类型": "VARCHAR", "字段说明": "补充说明", "单位": None, "主键": False},
            ],
            "表关系": [],
        }],
        "数据处理方案": [
            {"规则名称": "date_format", "参数": {"字段": "日期", "说明": "统一格式"}, "目标字段": "月份"},
            {"规则名称": "trim", "参数": {"字段": "地区", "说明": "去空格"}, "目标字段": "地区"},
        ],
        "无依据推断说明": "",
    }


def _analysis2_for_wide():
    return {
        "数据库说明书": {
            "整体说明": "记录各地区各月份货物运量，用于运量趋势与货物流向分析。",
            "表清单与粒度": [{"表名": "运量明细", "表说明": "各地区月度运量", "粒度": "地区-月份"}],
            "字段说明与用户说法映射": [
                {"表名": "运量明细", "字段名": "地区", "字段说明": "货物流向地区", "用户说法": ["地区", "区域"], "单位": None},
                {"表名": "运量明细", "字段名": "运量", "字段说明": "当月货物运量", "用户说法": ["运量"], "单位": "万吨"},
                {"表名": "运量明细", "字段名": "月份", "字段说明": "统计月份", "用户说法": ["月份", "日期"], "单位": None},
                {"表名": "运量明细", "字段名": "备注", "字段说明": "补充说明", "用户说法": ["备注"], "单位": None},
            ],
            "表关系": [],
            "指标计算规则": [{"指标名": "总运量", "计算规则": "SUM(运量)",
                             "说明": "统计周期：月度；统计范围：全部地区；单位：万吨",
                             "涉及字段": ["运量"]}],
            "字段分类": [
                {"字段名": "地区", "分类": "维度"}, {"字段名": "运量", "分类": "度量"},
                {"字段名": "月份", "分类": "时间"}, {"字段名": "备注", "分类": "其他"},
            ],
            "统计口径": [{"口径名": "月度", "说明": "按月统计"}],
            "特殊数据处理": [{"说明": "空值保留，备注列可为空"}],
            "时间字段": [{"字段名": "月份", "类型": "date", "格式": "YYYY-MM"}],
            "业务词映射": [{"业务词": "区域", "标准说法": "地区"}],
            "SQL生成规则": [{"场景": "按月查询总运量", "规则": "SELECT 月份, SUM(运量) FROM 运量明细 GROUP BY 月份"}],
        },
        "检索Chunk": [
            {
                "topic": "运量概览",
                "标题": "各地区月度运量数据",
                "内容": "本数据集记录了各地区各月份的货物运量，可用于分析货物流向与运量趋势。",
                "用途说明": "回答运量、货物流向相关问题",
            },
            {
                "topic": "统计口径说明",
                "标题": "运量统计口径",
                "内容": "运量按月度统计，以万吨为单位，空值与备注不影响统计。",
                "用途说明": "回答统计口径相关问题",
            },
        ],
        "数据库schema与入库材料": {
            "tables": [{
                "表名": "运量明细", "表说明": "各地区月度运量",
                "columns": [
                    {"字段名": "地区", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "默认值": None, "说明": "货物流向地区", "源列": "地区"},
                    {"字段名": "运量", "字段类型": "DECIMAL", "是否可空": True, "主键": False, "默认值": None, "说明": "当月货物运量", "源列": "运量"},
                    {"字段名": "月份", "字段类型": "DATE", "是否可空": False, "主键": True, "默认值": None, "说明": "统计月份", "源列": "日期"},
                    {"字段名": "备注", "字段类型": "VARCHAR", "是否可空": True, "主键": False, "默认值": None, "说明": "补充说明", "源列": "备注"},
                ],
                "表关系": [],
            }],
            "清洗规则": [
                {"表名": "运量明细", "字段名": "月份", "规则": "date_format", "说明": "统一日期格式"},
                {"表名": "运量明细", "字段名": "地区", "规则": "trim", "说明": "去除首尾空格"},
            ],
        },
        "处理说明": "端到端测试样例",
    }


def test_e2e_degraded_pipeline(tmp_path):
    """降级模式端到端：analysis2 无 schema 键（步骤C失败跳过）→ 不产出
    database_schema.json，其余资产齐全，处理报告/索引标注降级。"""
    xlsx = tmp_path / "宽表.xlsx"
    _make_wide_sample(xlsx)
    a2 = _analysis2_for_wide()
    a2.pop("数据库schema与入库材料")
    out_root = _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                             "宽表样例", _analysis1_for_wide(), a2)
    files = os.listdir(out_root)
    assert "database_schema.json" not in files, "降级模式不应产出 database_schema.json"
    for f in ["database-spec.md", "database_metadata.json", "assets-index.json",
              "校验报告.md", "处理报告.md", "chunks"]:
        assert f in files, f"降级模式缺失资产: {f}"
    index = json.load(open(os.path.join(out_root, "assets-index.json"), encoding="utf-8"))
    assert "schema" not in index, "降级模式索引不应含 schema 条目"
    assert "降级模式" in index["说明"]
    report = open(os.path.join(out_root, "处理报告.md"), encoding="utf-8").read()
    assert "降级模式" in report and "database_schema.json" in report
    assert os.path.exists(os.path.join(out_root, "chunks", "运量概览", "chunk.json"))
    spec_md = open(os.path.join(out_root, "database-spec.md"), encoding="utf-8").read()
    assert "运量" in spec_md


def test_e2e_full_pipeline(tmp_path):
    """端到端全流程：产出 6+N 资产齐全。"""
    xlsx = tmp_path / "宽表.xlsx"
    _make_wide_sample(xlsx)
    out_root = _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                             "宽表样例", _analysis1_for_wide(), _analysis2_for_wide())
    files = os.listdir(out_root)
    for f in ["database-spec.md", "database_metadata.json", "database_schema.json",
              "assets-index.json", "校验报告.md", "处理报告.md", "chunks"]:
        assert f in files, f"缺失资产: {f}"


def test_e2e_create_sql_has_if_not_exists(tmp_path):
    xlsx = tmp_path / "宽表.xlsx"
    _make_wide_sample(xlsx)
    out_root = _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                             "宽表样例", _analysis1_for_wide(), _analysis2_for_wide())
    schema = json.load(open(os.path.join(out_root, "database_schema.json"), encoding="utf-8"))
    assert schema["tables"][0]["create_sql"].startswith("CREATE TABLE IF NOT EXISTS")


def test_e2e_chunk_retrievable(tmp_path):
    """Chunk 可被样例 query 命中并可回溯说明书与索引。"""
    xlsx = tmp_path / "宽表.xlsx"
    _make_wide_sample(xlsx)
    out_root = _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                             "宽表样例", _analysis1_for_wide(), _analysis2_for_wide())
    chunks = []
    chunks_root = os.path.join(out_root, "chunks")
    for root, _dirs, files in os.walk(chunks_root):
        for fn in files:
            if fn == "chunk.json":
                chunks.append(json.load(open(os.path.join(root, fn), encoding="utf-8")))
    # query 命中
    hits = [c for c in chunks if "运量" in c["内容"]]
    assert hits, "样例 query「运量」应命中 Chunk"
    hit = hits[0]
    # 元数据回溯
    assert hit["来源Excel"] == "宽表.xlsx"
    assert hit["关联说明书"] == "database-spec.md"
    assert os.path.exists(os.path.join(out_root, hit["关联说明书"]))
    index = json.load(open(os.path.join(out_root, "assets-index.json"), encoding="utf-8"))
    assert hit["topic"] in [c["topic"] for c in index["chunks"]]


def test_e2e_breakpoint_resume(tmp_path, capsys):
    """断点续跑：二次运行已存在资产被跳过。"""
    xlsx = tmp_path / "宽表.xlsx"
    _make_wide_sample(xlsx)
    a1, a2 = _analysis1_for_wide(), _analysis2_for_wide()
    _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                  "宽表样例", a1, a2)
    capsys.readouterr()  # 清空
    _run_pipeline(str(xlsx), str(tmp_path / "work"), str(tmp_path / "output"),
                  "宽表样例", a1, a2)
    assert "已存在，跳过" in capsys.readouterr().out


def test_samples_exist():
    """samples/ 下两个样例文件必须存在（提交为二进制资产）。"""
    assert os.path.exists(os.path.join(SAMPLES, "宽表_合并单元格.xlsx"))
    assert os.path.exists(os.path.join(SAMPLES, "长表_合计与其中_多Sheet.xlsx"))


def test_e2e_hierarchy_pipeline(tmp_path):
    """参考文件 1 走完整管线：结构描述含 hierarchy，schema 草案两表，校验通过。"""
    xlsx = _copy_fixture(tmp_path, "12_支线管道建设库.xlsx", "12.xlsx")
    structure = parse_excel.parse(str(xlsx), "12_支线管道建设库.xlsx")
    assert structure["sheets"][0]["hierarchy"]
    # 分析1/2 由 fixture 注入（同现有 e2e），断言分析2 表集合与草案一致
    draft = structure["sheets"][0]["hierarchy"]["draft"]
    tables = _draft_tables(draft)
    assert draft_errors(structure, tables) == []


def test_e2e_hierarchy_schema_two_tables(tmp_path):
    """spec §5.5：analysis2 tables 含两表名，渲染产物 database_schema.json 的
    tables 列表应为 2 个表（层级表 + 明细表），并嵌入 hierarchy 段。

    参考文件 2（列名无空格/括号，可被 SQL 标识符规则直接渲染）。
    """
    xlsx = _copy_fixture(tmp_path, "17_炼厂加工量预测.xlsx", "17.xlsx")
    structure = parse_excel.parse(str(xlsx), "17_炼厂加工量预测.xlsx")
    draft = structure["sheets"][0]["hierarchy"]["draft"]
    analysis2 = _hierarchy_manual(draft)
    assert [t["表名"] for t in analysis2["数据库schema与入库材料"]["tables"]] == \
        [draft["groups_table"], draft["detail_table"]]
    render_assets.render(structure, {}, analysis2, str(tmp_path / "output"), "hier17",
                         dataset_name="17_炼厂加工量预测")
    schema = json.load(open(os.path.join(str(tmp_path), "output", "hier17",
                                         "database_schema.json"), encoding="utf-8"))
    assert len(schema["tables"]) == 2
    assert {t["表名"] for t in schema["tables"]} == {draft["groups_table"], draft["detail_table"]}
    assert schema["hierarchy"][0]["groups_table"] == draft["groups_table"]
    assert schema["hierarchy"][0]["detail_table"] == draft["detail_table"]


def test_e2e_hierarchy_schema_two_tables_file1(tmp_path):
    """I1 修复：参考文件 1（列名含空格/全角括号）两表渲染 e2e——草案字段名确定性清洗后
    render 跑通（修复前 _safe_identifier 对「长度 （公里）」抛 ValueError），
    database_schema.json 两表 + create_sql/字段名全为合法标识符 + hierarchy 段嵌入。"""
    xlsx = _copy_fixture(tmp_path, "12_支线管道建设库.xlsx", "12.xlsx")
    structure = parse_excel.parse(str(xlsx), "12_支线管道建设库.xlsx")
    draft = structure["sheets"][0]["hierarchy"]["draft"]
    analysis2 = _hierarchy_manual(draft)
    render_assets.render(structure, {}, analysis2, str(tmp_path / "output"), "hier12",
                         dataset_name="12_支线管道建设库")
    schema = json.load(open(os.path.join(str(tmp_path), "output", "hier12",
                                         "database_schema.json"), encoding="utf-8"))
    assert len(schema["tables"]) == 2
    assert {t["表名"] for t in schema["tables"]} == {draft["groups_table"], draft["detail_table"]}
    # 字段名/建表 SQL 全部为合法标识符（无空格/全角括号）；源列保持原始列名
    identifier = re.compile(r"^[一-鿿A-Za-z0-9_]+$")
    detail = next(t for t in schema["tables"] if t["表名"] == draft["detail_table"])
    assert any(c["字段名"] == "长度_公里" and c["源列"] == "长度 （公里）"
               for c in detail["columns"])
    for t in schema["tables"]:
        for c in t["columns"]:
            assert identifier.match(c["字段名"]), f"非法字段名: {c['字段名']}"
        assert "（" not in t["create_sql"] and "）" not in t["create_sql"], t["create_sql"]
    assert schema["hierarchy"][0]["groups_table"] == draft["groups_table"]
    assert schema["hierarchy"][0]["detail_table"] == draft["detail_table"]


class _HierCursor:
    """捕获 INSERT executemany 参数（层级装载断言用），表名取自 SQL 末个引号标识符。"""

    def __init__(self):
        self.exec_params = []  # [(表名, [行...])]

    def execute(self, sql, params=None):
        pass

    def executemany(self, sql, seq_of_params):
        m = re.search(r'INSERT INTO "([^"]+)"\."([^"]+)"', sql)
        if m:
            self.exec_params.append((m.group(2), list(seq_of_params)))

    def fetchone(self):
        return (0,)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _HierConn:
    def __init__(self):
        self.cursor_ = _HierCursor()
        self.committed = False

    def cursor(self):
        return self.cursor_

    def commit(self):
        self.committed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_e2e_hierarchy_header_blank_row_before_data(monkeypatch, tmp_path):
    """最终审查 I2：表头与首条层级行之间有被剔除的空白行 → 表头定位不再错位。

    旧实现 header_row_idx = min(rows[].row) - 2 落在空白行上（列映射为空 →
    「源列 序号 不在表头」崩溃）。修复后按 data_range.start_row - 2 定位表头，
    且 render 嵌入的 hierarchy 段带 data_start_row。load 用 FakeConn 断言装载行数。
    """
    import openpyxl as xl

    wb = xl.Workbook()
    ws = wb.active
    ws.title = "层级样例"
    ws.append(["序号", "项目名称", "长度 （公里）"])   # r1 表头
    ws.append([None, None, None])                    # r2 空白行（被层级识别剔除）
    ws.append(["一", "建设库", None])                 # r3 首条层级行
    ws.append(["1", "中俄东线南段", 639.9])           # r4
    ws.append(["2", "陕京四线增输工程", 66.2])        # r5
    xlsx = tmp_path / "blank.xlsx"
    wb.save(str(xlsx))

    # ---- parse：空白行被剔除，首条层级行行号 > data_range.start_row ----
    structure = parse_excel.parse(str(xlsx), "blank.xlsx")
    sheet = structure["sheets"][0]
    hier = sheet["hierarchy"]
    assert hier is not None
    assert sheet["data_range"]["start_row"] == 2      # 表头在 r1，数据区从 r2 起
    assert min(r["row"] for r in hier["rows"]) == 3   # 空白行 r2 被剔除，首条层级行 r3

    # ---- render：hierarchy 段嵌入 data_start_row（= data_range.start_row）----
    draft = hier["draft"]
    analysis2 = _hierarchy_manual(draft)
    render_assets.render(structure, {}, analysis2, str(tmp_path / "output"), "hierblank",
                         dataset_name="层级样例")
    schema = json.load(open(str(tmp_path / "output" / "hierblank" / "database_schema.json"),
                            encoding="utf-8"))
    assert schema["hierarchy"][0]["data_start_row"] == 2

    # ---- load：两表按 hierarchy 分流装载（FakeConn 断言装载行数）----
    schema_path = tmp_path / "output" / "hierblank" / "database_schema.json"
    conn = _HierConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)
    stats = load_to_db.load_postgres(str(schema_path), str(xlsx), "hierblank",
                                     {"database": "excel_qa", "host": "h"})
    assert stats["tables"]["层级样例"]["inserted"] == 2    # 明细行
    assert stats["tables"]["层级样例_groups"]["inserted"] == 1  # 层级行
    params = dict(conn.cursor_.exec_params)
    groups_rows = params["层级样例_groups"]               # id/序号/名称/层级级别/父级/路径
    assert groups_rows[0][1] == "一" and groups_rows[0][2] == "建设库"
    assert groups_rows[0][3] == 1                          # 层级级别
    assert groups_rows[0][4] == "" and groups_rows[0][5] == "建设库"  # 父级为空/路径
    detail_rows = params["层级样例"]
    assert len(detail_rows) == 2
    # 明细列序：id/序号/项目名称/父级名称/路径/长度_公里
    assert [r[1] for r in detail_rows] == ["1", "2"]       # 序号列（VARCHAR(20)）
    assert detail_rows[0][2] == "中俄东线南段"
    assert detail_rows[0][3] == "建设库"                    # 父级名称
    assert detail_rows[0][4] == "建设库/中俄东线南段"       # 路径（完整路径含自身名）
    assert detail_rows[0][5] == 639.9                      # 长度 （公里）→ 长度_公里


def test_e2e_two_hierarchy_sheets(monkeypatch, tmp_path):
    """最终审查 I3：多层级 Sheet 完整支持——hierarchy 段 list 化。

    parse 两 sheet 均有 hierarchy → render 后 database_schema.json hierarchy
    为 2 元素 → load 两对表各自正确装载（FakeConn 断言装载行数）。
    """
    import openpyxl as xl

    wb = xl.Workbook()
    ws1 = wb.active
    ws1.title = "层级A"
    ws1.append(["序号", "项目名称"])
    ws1.append(["一", "建设库"])
    ws1.append(["1", "中俄东线南段"])
    ws1.append(["2", "陕京四线增输工程"])
    ws2 = wb.create_sheet("层级B")
    ws2.append(["序号", "项目名称"])
    ws2.append(["一", "原料库"])
    ws2.append(["1", "原油"])
    xlsx = tmp_path / "two.xlsx"
    wb.save(str(xlsx))

    # ---- parse：两 sheet 均识别为层级 ----
    structure = parse_excel.parse(str(xlsx), "two.xlsx")
    hier_sheets = [s for s in structure["sheets"] if s.get("hierarchy")]
    assert len(hier_sheets) == 2
    assert {s["name"] for s in hier_sheets} == {"层级A", "层级B"}

    # ---- analysis2：两对表（表名/字段名/类型按草案固定）----
    tables, spec_fields = [], []
    for s in hier_sheets:
        draft = s["hierarchy"]["draft"]
        for tname, cols in ((draft["groups_table"], draft["groups_columns"]),
                            (draft["detail_table"], draft["detail_columns"])):
            tables.append({"表名": tname, "表说明": tname, "columns": cols, "表关系": []})
            for c in cols:
                spec_fields.append({"表名": tname, "字段名": c["字段名"],
                                    "字段说明": c["字段名"], "用户说法": [c["字段名"]], "单位": None})
    analysis2 = {
        "数据库说明书": {"整体说明": "", "表清单与粒度": [], "字段说明与用户说法映射": spec_fields,
                        "表关系": [], "指标计算规则": [], "字段分类": [], "统计口径": [],
                        "特殊数据处理": [], "时间字段": [], "业务词映射": [], "SQL生成规则": []},
        "检索Chunk": [],
        "数据库schema与入库材料": {"tables": tables, "清洗规则": []},
    }

    # ---- render：hierarchy 为 2 元素列表，逐 sheet 说明书章节 ----
    render_assets.render(structure, {}, analysis2, str(tmp_path / "output"), "twohier",
                         dataset_name="两级")
    schema = json.load(open(str(tmp_path / "output" / "twohier" / "database_schema.json"),
                            encoding="utf-8"))
    assert isinstance(schema["hierarchy"], list) and len(schema["hierarchy"]) == 2
    by_sheet = {h["sheet"]: h for h in schema["hierarchy"]}
    assert set(by_sheet) == {"层级A", "层级B"}
    assert by_sheet["层级A"]["data_start_row"] == 2
    assert by_sheet["层级A"]["groups_table"] == "层级A_groups"
    assert by_sheet["层级B"]["detail_table"] == "层级B"
    spec = (tmp_path / "output" / "twohier" / "database-spec.md").read_text(encoding="utf-8")
    assert "层级 Sheet「层级A」" in spec and "层级 Sheet「层级B」" in spec

    # ---- load：两对表各自装载（FakeConn 断言装载行数）----
    conn = _HierConn()
    monkeypatch.setattr(db_utils, "ensure_database", lambda params: None)
    monkeypatch.setattr(db_utils, "connect", lambda params: conn)
    stats = load_to_db.load_postgres(str(tmp_path / "output" / "twohier" / "database_schema.json"),
                                     str(xlsx), "twohier", {"database": "excel_qa", "host": "h"})
    assert stats["tables"]["层级A_groups"]["inserted"] == 1
    assert stats["tables"]["层级A"]["inserted"] == 2
    assert stats["tables"]["层级B_groups"]["inserted"] == 1
    assert stats["tables"]["层级B"]["inserted"] == 1
    params = dict(conn.cursor_.exec_params)
    # 层级A 明细 = 中俄东线南段/陕京四线增输工程（父级建设库）；层级B 明细 = 原油（父级原料库）
    assert [r[2] for r in params["层级A"]] == ["中俄东线南段", "陕京四线增输工程"]
    assert params["层级A"][0][3] == "建设库"
    assert params["层级B"][0][2] == "原油" and params["层级B"][0][3] == "原料库"
    assert params["层级A_groups"][0][2] == "建设库"
    assert params["层级B_groups"][0][2] == "原料库"
