---
archived-with: 2026-08-05-excel-smart-qa-skill
status: final
---
﻿---
change: excel-smart-qa-skill
design-doc: docs/superpowers/specs/2026-08-04-excel-smart-qa-design.md
base-ref: fbd567107051c3d4c79a6a6d7ac3e36e6536a766
---

# Excel 智能问数 Skill 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `.opencode/skills/excel-smart-qa/` 下新增 OpenCode Skill + Python 程序，将 Excel（.xlsx/.xls）转换为标准化的数据知识资产（说明书双份、检索 Chunk、schema 与入库材料、对应关系索引、两份报告），供后续智能问数消费。

**Architecture:** opencode 会话内 SKILL 编排五阶段流水线；Python 承担全部确定性工作（结构解析 / 校验 / 修正循环调度 / 一致性校验 / 渲染）；两次 LLM 分析由会话模型承担（prompt 外置），模型用写文件工具把分析结果 JSON 写入 `work/<数据集名>/`，SKILL 校验后读取。

**Tech Stack:** Python 3.10 / openpyxl / pandas / jsonschema / xlrd / pytest

## Global Constraints

- 交付形态：`opencode + skill` 编排——SKILL 是会话内流程编排者；**Python 程序不直连 LLM**；LLM 分析由会话模型完成
- LLM 结构化输出通道：**模型写入文件** `work/<数据集名>/analysis1.json` / `analysis2.json`，SKILL 校验文件存在与 JSON 合法性后读取；修正轮次重写整个文件
- 结构校验：`jsonschema`（templates/ 下的 JSON Schema）+ 手写业务规则
- 无依据推断界定：**引用闭合 + 白名单**——分析引用的列名/Sheet 名/枚举必须真实存在于结构描述；清洗规则必须在白名单内；不得出现结构描述之外的源列
- 格式：`.xlsx` / `.xls` 双格式（xlrd 读 .xls）；表头启发式定位 + LLM 分析1 确认
- 中间产物临时保存于 `work/<数据集名>/`，断点续跑（文件存在则跳过）
- 输出资产按 Excel 计 **6 + N 文件**：`database-spec.md`（说明书人读版）、`database_metadata.json`（说明书 LLM 版）、`database_schema.json`（建表定义 + 源列↔库字段↔类型/单位/清洗映射，**支持「表不存在则创建」**）、`assets-index.json`（材料对应关系索引）、`chunks/<topic>/chunk.json`×N（检索 Chunk，仅 json、含来源 Excel/说明书元数据）、`校验报告.md`、`处理报告.md`
- 二次修正循环最大 3 轮，超限输出失败状态与错误清单
- 依赖：`openpyxl`、`pandas`、`jsonschema`、`xlrd`（requirements.txt + 依赖检查脚本）
- 语言：zh-CN（全部产物/提示词/报告用中文）
- 仓库：D:\myfile\excelproc（git 已初始化，master HEAD=fbd5671）

## File Structure

```
.opencode/skills/excel-smart-qa/
  SKILL.md                       # 触发、输入输出、五阶段流水线编排（会话内推进）
  prompts/
    分析1.prompt.md              # LLM 第一次分析提示词
    分析2.prompt.md              # LLM 第二次分析提示词（说明书/Chunk/schema/索引）
    修正.prompt.md               # 修正循环提示词（仅修正错误部分）
  scripts/
    parse_excel.py               # 阶段一：Excel 客观结构解析 → 结构描述.json
    validate_logical.py          # 阶段三：业务规则校验（引用闭合/主键/表关系/白名单/无依据推断）
    validate_assets.py           # 阶段五：知识资产一致性校验
    render_assets.py             # 阶段四后：说明书md/json + chunk + schema + 索引 + 报告渲染
    check_deps.py                # 依赖检查/安装脚本
  templates/
    schema_analysis1.json        # 分析1 返回 JSON Schema（jsonschema）
    schema_analysis2.json        # 分析2 返回 JSON Schema（jsonschema）
    database_spec.md.j2          # 说明书 Markdown 渲染模板
    validation_report.md.j2      # 校验报告渲染模板
    processing_report.md.j2      # 处理报告渲染模板
  samples/
    宽表_合并单元格.xlsx           # 样例1：宽表/合并单元格/表头非首行
    长表_合计与其中_多Sheet.xlsx   # 样例2：长表/合计与其中/多Sheet
  tests/
    test_parse_excel.py
    test_validate_logical.py
    test_render_assets.py
    test_e2e.py
  work/                          # 中间产物（运行时，.gitignore 已排除）
  output/                        # 知识资产输出（运行时，.gitignore 已排除）
  requirements.txt
  __init__.py                    # 空文件，标记包（scripts/ 与 tests/ 导入用）
```

各模块职责与依赖：
- `parse_excel.py` → `结构描述.json`（无依赖上游，唯一输入 Excel 文件）
- `validate_logical.py`：依赖 `结构描述.json` + `analysis1.json`
- `render_assets.py`：依赖最终确认的 `结构描述.json`/`analysis1.json`（确认结果）+ `/analysis2.json`
- `validate_assets.py`：依赖 `database_metadata.json` + `chunks/*` + 最终逻辑模型
- `SKILL.md`：编排以上脚本 + 两次 LLM 分析 + 修正循环，不承载实现逻辑

---

## 任务总览（与 tasks.md 对应）

| 本计划 Task | tasks.md | 内容 | 产出 |
|---|---|---|---|
| Task 1 | 1.1-1.4 | Skill 骨架、SKILL.md、依赖脚本、prompts 占位 | 目录结构 + SKILL.md + requirements.txt + check_deps.py |
| Task 2 | 2.1-2.5 | 阶段一：Excel 客观结构解析 | parse_excel.py + 结构描述.json |
| Task 3 | 3.1-3.3 | 阶段二：LLM 分析1（prompt + jsonschema + 注入收集） | 分析1.prompt.md + schema_analysis1.json |
| Task 4 | 4.1-4.5 | 阶段三：程序校验与自动修正（含无依据推断/白名单） | validate_logical.py + 修正循环 + 校验报告 |
| Task 5 | 5.1-5.8 | 阶段四：LLM 分析2 与资产生成 | 分析2.prompt.md + schema_analysis2.json + render_assets.py |
| Task 6 | 6.1-6.3 | 阶段五：知识资产一致性校验 | validate_assets.py |
| Task 7 | 7.1-7.4 | 收尾与端到端验证 | samples + tests + 示例资产 + 处理报告 |

每个 Task 遵循 TDD：先写失败测试 → 运行确认失败 → 实现 → 运行确认通过 → git 提交（除非步骤另有说明）。所有任务在仓库根 `D:\myfile\excelproc` 下执行，`cd .opencode/skills/excel-smart-qa` 运行 pytest。

---

- [x] Task 1: Skill 骨架与依赖（tasks.md 1.1-1.4）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/__init__.py`（空）
- Create: `.opencode/skills/excel-smart-qa/scripts/__init__.py`（空）
- Create: `.opencode/skills/excel-smart-qa/tests/__init__.py`（空）
- Create: `.opencode/skills/excel-smart-qa/requirements.txt`
- Create: `.opencode/skills/excel-smart-qa/scripts/check_deps.py`
- Create: `.opencode/skills/excel-smart-qa/scripts/common.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_check_deps.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_common.py`

**1.1 失败测试** `tests/test_check_deps.py`：
- `test_verify_returns_list`：`check_deps.verify()` 返回 `list`，且只含未安装模块名
- `test_known_modules_present`：`openpyxl`、`pandas` 不在缺失列表（本机已装）
- `test_main_exit_code`：依赖完整时 `main()` 返回 0

**1.2 失败测试** `tests/test_common.py`：
- `test_load_save_json_roundtrip`：`save_json(obj, path)` 后 `load_json(path)` 深等于原对象（含中文，`ensure_ascii=False`）
- `test_dataset_dir`：`DatasetDir(base, name)` 创建 `base/name/` 目录，`work_path(fname)` 返回其下路径
- `test_read_errors`：读取不存在/非法 JSON 抛 `FileNotFoundError`/`JSONDecodeError`

**1.3 实现**：
- `scripts/common.py`：`load_json(path)`、`save_json(obj, path, indent=2, ensure_ascii=False, 自动建目录)`、`DatasetDir` 类
- `scripts/check_deps.py`：`REQUIRED = ["openpyxl", "pandas", "jsonschema", "xlrd"]`，`verify()` 用 `importlib.util.find_spec` 检查并返回缺失列表；`main()` 缺失时打印 `pip install ...` 并返回 1
- `requirements.txt`：`openpyxl`、`pandas`、`jsonschema`、`xlrd`（每行一个）
- `SKILL.md`：先写最小骨架（frontmatter `name: excel-smart-qa`、`description` 含触发词「Excel 问数/数据知识资产/说明书/Chunk」），主体阶段编排留待 Task 3/5 完善；**1.2 仅占位结构**，最终版在 Task 7 前补齐

**1.4 验证**：`python -m pytest tests/ -v` 全绿；`python scripts/check_deps.py` 输出「依赖完整」退出码 0

**1.5 提交**：`git add .opencode/skills/excel-smart-qa/`；`git commit -m "feat(skill): 骨架与依赖检查/公共工具"`

---

- [x] Task 2: 阶段一——Excel 客观结构解析（tasks.md 2.1-2.5）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/parse_excel.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_parse_excel.py`
- Create: `.opencode/skills/excel-smart-qa/samples/`（本 Task 仅建目录，样例文件 Task 7 生成）

**2.1 失败测试**（用 openpyxl 在临时目录构造工作簿，含：中文表名、空 Sheet、表头非首行、合并单元格、混合类型列、日期列）：
- `test_accepts_xlsx`：`.xlsx` 正常解析返回 dict，含 `file.name`、`sheets`、`total_rows`
- `test_rejects_unsupported`：无扩展名/未知扩展名抛 `ValueError`，消息含「不支持的格式」
- `test_missing_file`：不存在路径抛 `FileNotFoundError`
- `test_empty_sheet_skipped`：空 Sheet 不进入 `sheets`

**2.2 失败测试**（表头启发式定位）：
- `test_header_not_first_row`：前两行是标题/说明文本，表头在第 3 行时，`header_row` 正确识别为 3（启发式：逐行扫描，首个「非空单元格数 ≥2 且其后至少一行非空数据」的行为表头候选）
- `test_merged_cells_recorded`：合并单元格以 `[r1,c1,r2,c2]` 形式记录于 `merged_cells`

**2.3 失败测试**（字段类型推断）：
- `test_type_number`：全数值列推断 `number`
- `test_type_date`：全日期（datetime 值或 "2025-01-01" 字符串）推断 `date`
- `test_type_mixed`：数值+文本混合推断 `mixed`
- `test_type_empty`：全空列推断 `empty`

**2.4 失败测试**（统计画像）：
- `test_null_rate`：空值率 ≈ 空单元格数/总行数（含空字符串视为空）
- `test_unique_count`：唯一值数量正确
- `test_numeric_range`：数值列 `min`/`max` 正确

**2.5 实现**：`parse_excel.py` 用 `openpyxl.load_workbook(data_only=True)` 逐 Sheet 提取；导出 `结构描述.json`（见 Global Constraints 结构）写入 `work/<数据集名>/`；文件头 `if __name__ == "__main__":` 接收 `--input <xlsx> --outdir <work> --name <数据集名>` 参数；**不推断任何业务含义**

**2.6 验证**：`python -m pytest tests/test_parse_excel.py -v` 全绿；手工运行 CLI 对 samples 输出结构描述 JSON 并人工抽查

**2.7 提交**：`git commit -m "feat(skill): 阶段一 Excel 客观结构解析"`

---

- [x] Task 3: 阶段二——LLM 分析1 提示词与 JSON Schema（tasks.md 3.1-3.3）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/prompts/分析1.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/templates/schema_analysis1.json`
- Test: `.opencode/skills/excel-smart-qa/tests/test_schemas.py`

**3.1 失败测试** `tests/test_schemas.py`：
- `test_schema_analysis1_valid_json`：`templates/schema_analysis1.json` 可被 `json.load`
- `test_schema_analysis1_jsonschema_valid`：用 `jsonschema.Draft202012Validator.check_schema` 通过
- `test_analysis1_required_fields`：schema 的 `required` 含 `业务理解`、`字段语义`、`候选逻辑模型`、`数据处理方案` 四个顶级键
- `test_analysis1_no_code`：`数据处理方案` 的清洗规则仅含规则名与参数（测试遍历样例数据校验），引用结构描述之外的源列时校验失败（配合 Task 4）

**3.2 实现 `templates/schema_analysis1.json`**（Draft 2020-12），顶级结构：
```json
{
  "业务理解": "string",
  "表头确认": {"表头行号": "integer|null", "列名修正": [{"原列名": "string", "修正为": "string"}]},
  "字段语义": [{"列名": "string", "业务含义": "string", "字段类型建议": "text|number|date|boolean|mixed", "单位": "string|null", "枚举取值": ["string"]}],
  "候选逻辑模型": [{"表名": "string", "表说明": "string", "粒度": "string", "字段": [{"字段名": "string", "来源列": "string", "字段类型": "string", "字段说明": "string", "单位": "string|null", "主键": "boolean"}], "表关系": [{"关联表": "string", "关联方式": "string", "说明": "string"}]}],
  "数据处理方案": [{"规则名称": "string", "参数": {"字段": "string", "说明": "string"}, "目标字段": "string"}],
  "无依据推断说明": "string"
}
```
- `字段类型建议` enum 限定；`清洗规则名称` 必须匹配白名单：`trim | date_format | currency_unify | percent_convert | empty_policy | unit_unify | enum_map`（与 design doc 一致）
- 文档化：schema 顶部注释说明「禁止代码、仅规则名称与参数」「不得出现结构描述之外的源列」

**3.3 实现 `prompts/分析1.prompt.md`**（独立文件，可单独调参），必须包含：
- 角色与任务说明（业务理解/字段语义/候选逻辑模型/数据处理方案）
- 输入：完整结构描述 JSON（由 SKILL 注入，见 3.4）
- 输出要求：严格按 schema_analysis1.json 输出 JSON，写入文件 `work/<数据集名>/analysis1.json`
- 约束条款：引用闭合（列名/Sheet 名必须存在于结构描述）、清洗规则白名单、禁止代码、候选逻辑模型须含完整 schema 数据（表名/表结构/字段名/字段说明，作为说明书字段级基础）、无依据时如实标注
- 修正指引：列出「常见错误类型与修正要求」

**3.4 更新 SKILL.md 阶段二编排**（会话内）：
- 读取 `work/<数据集名>/结构描述.json` → 加载 `prompts/分析1.prompt.md` 并注入 → 会话模型按模板输出 → 模型用写文件工具写 `analysis1.json` → SKILL 检查文件存在 + `json.load` 成功 + `jsonschema.validate` 通过；失败计入修正轮次

**3.5 验证**：`python -m pytest tests/test_schemas.py -v` 全绿；`python -c "import json,jsonschema; jsonschema.Draft202012Validator(json.load(open('templates/schema_analysis1.json',encoding='utf-8')))"` 无异常

**3.6 提交**：`git commit -m "feat(skill): 分析1 提示词与 JSON Schema"`

---

- [x] Task 4: 阶段三——程序校验与自动修正（tasks.md 4.1-4.5）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/validate_logical.py`
- Create: `.opencode/skills/excel-smart-qa/prompts/修正.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/templates/validation_report.md.j2`
- Test: `.opencode/skills/excel-smart-qa/tests/test_validate_logical.py`

**4.1 失败测试**（字段/引用/类型校验，`validate_logical.py` 输入 `结构描述.json` + `analysis1.json`）：
- `test_unknown_source_column`：`字段语义.来源列` 或 `数据处理方案.参数.字段` 引用了结构描述中不存在的列 → 报告含「引用不存在的源列」
- `test_unknown_sheet`：引用不存在 Sheet → 报告含「引用不存在的 Sheet」
- `test_enum_not_in_data`：`枚举取值` 出现在列的实际唯一值集合之外 → 警告
- `test_type_mismatch`：`字段类型建议` 与结构描述推断类型冲突（如建议 number 但实际全文本）→ 报告含「类型不一致」

**4.2 失败测试**（主键/表关系/白名单）：
- `test_primary_key_unique`：主键字段在结构描述中 `unique_count < 总行数` → 报告含「主键不唯一」
- `test_table_relation_closure`：表关系引用的关联表不在候选逻辑模型中 → 报告含「引用了不存在的表」
- `test_cleaning_rule_whitelist`：清洗规则不在白名单 → 报告含「清洗规则不在白名单」

**4.3 失败测试**（无依据推断检测）：
- `test_no_basis_inference`：`字段语义` 中列的业务含义声称来源但结构描述无依据、且未在 `无依据推断说明` 中标注 → 报告含「无依据推断」（依据 = 引用的列/Sheet/枚举存在于结构描述且未声称结构描述之外的源列）
- `test_documented_inference_ok`：同样情况但 `无依据推断说明` 明确标注 → 通过

**4.4 实现 `validate_logical.py`**：
- 输入：`结构描述.json`、`analysis1.json`、`work/<数据集名>/`
- 输出：错误/警告清单 `[{severity, code, message, path}]`（`severity ∈ error|warning`）
- 校验项 = 4.1-4.3 全部 + 白名单常量 `ALLOWED_CLEANING_RULES`（与 design doc 一致，供 Task 3 schema 与 render 共用）
- 修正循环逻辑放 SKILL（4.5），本脚本只做「校验并输出清单」，纯函数化便于单测

**4.5 实现修正循环 + `prompts/修正.prompt.md`**（SKILL 会话内编排）：
- 规则：错误清单（仅 error 级）反馈给会话模型 → 模型按 `修正.prompt.md` 重写**整个** `analysis1.json`（仅修正错误部分）→ 重新执行 `validate_logical.py` → 全通过则进入阶段四；**上限 3 轮**，超限输出失败状态并终止
- `修正.prompt.md` 内容：错误清单原文注入 + 逐条修正要求 + 强调「保留未错部分、禁止引入新错误、禁止新增结构描述之外的列」

**4.6 渲染校验报告**：`render_assets.py`（Task 5 实现）用 `validation_report.md.j2` 渲染每轮结果/错误清单/修正次数，落盘 `output/校验报告.md`（Task 5 合并处理，本 Task 先定义模板占位）

**4.7 验证**：`python -m pytest tests/test_validate_logical.py -v` 全绿；用构造的坏 analysis1 手工跑 `validate_logical.py` 抽查报告

**4.8 提交**：`git commit -m "feat(skill): 阶段三 逻辑校验与修正循环"`

---

- [x] Task 5: 阶段四——LLM 分析2 与知识资产生成（tasks.md 5.1-5.8）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/prompts/分析2.prompt.md`
- Create: `.opencode/skills/excel-smart-qa/templates/schema_analysis2.json`
- Create: `.opencode/skills/excel-smart-qa/scripts/render_assets.py`
- Create: `.opencode/skills/excel-smart-qa/templates/database_spec.md.j2`
- Create: `.opencode/skills/excel-smart-qa/templates/processing_report.md.j2`
- Test: `.opencode/skills/excel-smart-qa/tests/test_render_assets.py`
- Test: 扩展 `tests/test_schemas.py`（加 analysis2 schema 校验）

**5.1 失败测试**（`test_schemas.py` 扩展）：
- `test_schema_analysis2_valid_json` / `test_schema_analysis2_jsonschema_valid`
- `test_analysis2_required_fields`：顶级键含 `数据库说明书`、`检索Chunk`、`数据库schema与入库材料`、`处理说明`

**5.2 实现 `templates/schema_analysis2.json`**（Draft 2020-12），顶级结构：
```json
{
  "数据库说明书": {
    "整体说明": "string",
    "表清单与粒度": [{"表名": "string", "表说明": "string", "粒度": "string"}],
    "字段说明与用户说法映射": [{"表名": "string", "字段名": "string", "字段说明": "string", "用户说法": ["string"], "单位": "string|null"}],
    "表关系": [{"表名": "string", "关联表": "string", "关联方式": "string", "说明": "string"}],
    "指标计算规则": [{"指标名": "string", "计算规则": "string", "涉及字段": ["string"]}],
    "字段分类": [{"字段名": "string", "分类": "维度|度量|时间|主键|其他"}],
    "统计口径": [{"口径名": "string", "说明": "string"}],
    "特殊数据处理": [{"说明": "string"}],
    "时间字段": [{"字段名": "string", "类型": "date|datetime|text", "格式": "string"}],
    "业务词映射": [{"业务词": "string", "标准说法": "string"}],
    "SQL生成规则": [{"场景": "string", "规则": "string"}]
  },
  "检索Chunk": [{"topic": "string", "标题": "string", "内容": "string", "用途说明": "string"}],
  "数据库schema与入库材料": {
    "tables": [{"表名": "string", "表说明": "string", "columns": [{"字段名": "string", "字段类型": "string", "是否可空": "boolean", "主键": "boolean", "默认值": "string|null", "说明": "string", "源列": "string"}], "表关系": [{"关联表": "string", "关联方式": "string"}]}],
    "清洗规则": [{"表名": "string", "字段名": "string", "规则": "string", "说明": "string"}]
  },
  "处理说明": "string"
}
```
- **禁止引入编造信息**：表清单/字段必须源自确认后的候选逻辑模型；`源列` 必须存在；schema 字段类型用 SQL 类型（`VARCHAR`/`INT`/`DECIMAL`/`DATE`/`DATETIME`/`BOOLEAN`/`TEXT`），`字段类型` enum 限定
- 检索 Chunk 约束：内容描述 Excel 的业务用途（做什么的）与覆盖信息，**不含数据库/表/字段等 schema 细节**（与 design doc 一致）

**5.3 实现 `prompts/分析2.prompt.md`**：输入 = 确认后的结构描述 + analysis1（经 3 轮修正）+ 校验报告；输出严格按 schema_analysis2.json 写入 `work/<数据集名>/analysis2.json`；约束：字段源自候选逻辑模型、源列必须真实、Chunk 不含 schema 细节、说明书双份内容一致

**5.4 失败测试** `tests/test_render_assets.py`（`render_assets.py` 输入 最终确认结构描述 + analysis1 + analysis2）：
- `test_render_database_spec_md`：渲染 `database-spec.md` 含整体说明/表清单/字段说明/表关系/指标/口径/时间字段/SQL 规则章节标题
- `test_render_metadata_consistent`：`database_metadata.json` 与 `database-spec.md` 内容一致（同一数据源渲染；测试断言关键章节字段相等）
- `test_render_chunk_json`：每个 topic 输出 `chunks/<topic>/chunk.json`，含 `来源Excel`、`关联说明书` 元数据字段
- `test_render_schema_creatable`：`database_schema.json` 的 `tables[].columns` 可生成合法 `CREATE TABLE IF NOT EXISTS ...`（含主键、类型、可空），测试断言 SQL 字符串模式
- `test_render_index`：`assets-index.json` 含 来源Excel↔Chunk↔说明书↔schema 映射条目

**5.5 实现 `render_assets.py`**：
- `--work <work> --output <output> --name <数据集名>`；断点续跑：目标文件已存在则跳过并打印「已存在，跳过」
- 输出（每 Excel，`output/<数据集名>/` 下）：`database-spec.md`（j2 模板渲染，中文）、`database_metadata.json`、`database_schema.json`、`assets-index.json`、`chunks/<topic>/chunk.json`（仅 JSON）
- `database_schema.json` 结构（**支持「表不存在则创建」**）：
```json
{
  "database_name": "string",
  "tables": [{"表名": "string", "表说明": "string", "create_sql": "CREATE TABLE IF NOT EXISTS ...", "columns": [...含 源列/类型/单位/清洗映射...], "表关系": [...]}],
  "导入说明": "string"
}
```
  - `create_sql` 用 `CREATE TABLE IF NOT EXISTS` 前缀（满足用户「导入数据库时支持不存在则创建」需求）
  - 清洗规则映射字段：`清洗` 列携带规则名（白名单内），无规则则 `null`

**5.6 渲染处理报告**：`processing_report.md.j2` → `output/<数据集名>/处理报告.md`：输入文件、各阶段耗时、修正轮次、资产清单、断点续跑状态

**5.7 验证**：`python -m pytest tests/test_render_assets.py tests/test_schemas.py -v` 全绿；手工跑 render CLI 抽查输出目录结构

**5.8 提交**：`git commit -m "feat(skill): 阶段四 知识资产生成与渲染"`

---

- [x] Task 6: 阶段五——知识资产一致性校验（tasks.md 6.1-6.3）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/scripts/validate_assets.py`
- Test: `.opencode/skills/excel-smart-qa/tests/test_validate_assets.py`

**6.1 失败测试**（输入 确认结构描述 + analysis1 + analysis2 + 渲染产物）：
- `test_field_exists_in_source`：说明书/Chunk 中引用的字段不在确认逻辑模型 → 报告含「字段不存在」
- `test_metric_dimension_source`：指标计算规则引用的字段不在字段清单 → 报告含「指标引用未知字段」
- `test_table_relation_consistent`：说明书表关系与 schema 表关系不一致 → 报告含「表关系不一致」
- `test_chunk_spec_consistent`：Chunk 标题/内容与说明书对应主题一致（topic 存在于索引，元数据指向的说明书存在）→ 缺失 → 报告含「Chunk 与说明书不一致」

**6.2 失败测试**（Chunk 纯净性）：
- `test_chunk_no_schema_detail`：Chunk 内容出现数据库/表/字段名等 schema 细节关键词（白名单：`CREATE TABLE`、`字段`、`表名`、`SQL` 等）→ 报告含「Chunk 含 schema 细节」

**6.3 实现 `validate_assets.py`**：
- 输出错误/警告清单；修正循环：error 级回喂 LLM（重写 analysis2 对应部分，仅修正错误，上限 3 轮）——修正编排在 SKILL；本脚本纯函数化
- 最终 `校验报告.md` 追加渲染：一致性校验结果、通过/失败状态、修正次数

**6.4 验证**：`python -m pytest tests/test_validate_assets.py -v` 全绿；构造坏资产抽查

**6.5 提交**：`git commit -m "feat(skill): 阶段五 知识资产一致性校验"`

---

- [x] Task 7: 收尾与端到端验证（tasks.md 7.1-7.4）

**Files:**
- Create: `.opencode/skills/excel-smart-qa/samples/宽表_合并单元格.xlsx`
- Create: `.opencode/skills/excel-smart-qa/samples/长表_合计与其中_多Sheet.xlsx`
- Create: `.opencode/skills/excel-smart-qa/tests/test_e2e.py`
- Update: `.opencode/skills/excel-smart-qa/SKILL.md`（补全五阶段编排最终版）
- Update: `.opencode/skills/excel-smart-qa/templates/validation_report.md.j2`（若 Task 5 留占位则补全）

**7.1 失败测试**（端到端，`test_e2e.py`，模拟 SKILL 编排全流程）：
- `test_e2e_full_pipeline`：用样例 Excel 跑 结构解析 → 校验（构造最小合法 analysis1）→ 渲染（最小 analysis2）→ 一致性校验 → 断言 output 下 6+N 资产齐全（`database-spec.md`、`database_metadata.json`、`database_schema.json`、`assets-index.json`、`chunks/*/chunk.json`、`校验报告.md`、`处理报告.md`）
- `test_e2e_create_sql_has_if_not_exists`：`database_schema.json` 的 `create_sql` 以 `CREATE TABLE IF NOT EXISTS` 开头
- `test_e2e_chunk_retrievable`：样例 query 关键词（如「运量」「月度」）能在任一 Chunk 内容中命中，且该 Chunk 的 `关联说明书`/`来源Excel` 元数据能回溯到 `database-spec.md` 与 `assets-index.json` 条目（tasks.md 7.2）
- `test_e2e_breakpoint_resume`：二次运行同一数据集，已存在资产被跳过（打印「已存在，跳过」），不重复生成

**7.2 实现样例 Excel**（openpyxl 脚本生成，提交为二进制资产）：
- `宽表_合并单元格.xlsx`：表头非首行（前 2 行标题/说明）、合并单元格表头、宽表多列、含空值与混合类型列
- `长表_合计与其中_多Sheet.xlsx`：长表（日期+地区+指标+数值）、合计行与其中行并存、多 Sheet、日期列
- 生成脚本可放 `scripts/make_samples.py`（可选，便于复现）

**7.3 实现 SKILL.md 最终版**（opencode 会话内编排，完整五阶段）：
- frontmatter：`name: excel-smart-qa`、`description`（触发词：Excel 问数/数据知识资产/说明书/检索 Chunk/入库材料 等）
- 正文：
  - 输入：Excel 路径或目录；输出：`output/<数据集名>/`
  - **阶段一（程序）**：`python scripts/parse_excel.py --input <xlsx> --outdir work --name <数据集名>`
  - **阶段二（LLM）**：注入 `prompts/分析1.prompt.md` + 结构描述 → 模型写 `work/<数据集名>/analysis1.json` → 文件存在 + `json.load` + jsonschema 校验
  - **阶段三（程序+LLM 修正循环）**：`python scripts/validate_logical.py` → 有 error 则注入 `prompts/修正.prompt.md` 重写整个文件 → 重新校验，**上限 3 轮**，超限终止并输出失败状态
  - **阶段四（LLM→程序渲染）**：注入 `prompts/分析2.prompt.md` → 模型写 `analysis2.json` → jsonschema 校验 → `python scripts/render_assets.py` 生成 6+N 资产
  - **阶段五（程序+LLM 修正）**：`python scripts/validate_assets.py` → error 回喂 LLM 重写 analysis2（仅修正，上限 3 轮）→ 重渲染 → 通过后输出最终 `校验报告.md`
  - 使用说明：依赖检查命令、断点续跑说明、修正轮次与失败处理
- 职责边界：SKILL 只编排、不承载实现逻辑（与 Global Constraints 一致）

**7.4 验证**：
- `python -m pytest tests/ -v` 全部通过（含 e2e）
- 手工端到端：按 SKILL.md 流程对两个样例各跑一遍完整流水线（含触发一次真实 LLM 分析或模拟注入），产出示例知识资产于 `output/<数据集名>/`
- 若触发真实 LLM：检查 analysis1/analysis2 经修正循环后校验通过，说明书双份一致，Chunk 无 schema 细节
- `git status` 确认 work/output 未被跟踪（.gitignore 生效）
- **Review gate**：本 Task 完成后触发 `requesting-code-review`（Superpowers 技能），对 Task 1-7 全部改动做代码评审；修复评审问题后进入下一步

**7.5 提交**：样例 + 测试 + SKILL 最终版一次提交：`git commit -m "feat(skill): 端到端样例与完整编排"`

---

## 验收标准（Definition of Done）

1. `python -m pytest .opencode/skills/excel-smart-qa/tests/ -v` 全部通过
2. 对 `samples/` 两个样例跑通五阶段，产出 6+N 资产；`database_schema.json` 的 `create_sql` 支持「表不存在则创建」（`CREATE TABLE IF NOT EXISTS`）
3. Chunk 可被样例 query 命中并可经索引回溯说明书与 schema
4. 修正循环（阶段三/五）在含错分析下 ≤3 轮收敛，超限给出明确失败状态
5. 说明书双份（md/json）内容一致；Chunk 不含 schema 细节
6. SKILL.md 可在 opencode 会话内触发并完整执行（tasks.md 7.4）
7. 代码评审（Review gate）通过，无未解决 error 级问题
8. build 阶段退出检查：`comet guard excel-smart-qa-skill build --apply` ALL PASSED → phase=verify

## 风险与对策

| 风险 | 对策 |
|---|---|
| 表头启发式误判（标题行被当表头） | 启发式规则（≥2 非空单元格 + 其后有数据）+ LLM 分析1 表头确认环节 |
| LLM 输出非法 JSON / 引用不存在列 | jsonschema + 引用闭合校验 + 白名单 + 修正循环（≤3 轮） |
| 会话模型输出通道不稳定 | 「模型写文件」通道 + 断点续跑：文件存在即跳过，重跑不重复生成 |
| .xls 兼容性 | 统一走 pandas + xlrd 读取路径（parse 层抽象），openpyxl 仅 .xlsx |
| 大 Excel 内存 | read_only 模式迭代读取 + 抽样画像（超阈值列跳过全量统计） |
| 修正循环死循环 | 严格 3 轮上限 + 每轮输出轮次号，超限终止并保留错误清单 |

---
