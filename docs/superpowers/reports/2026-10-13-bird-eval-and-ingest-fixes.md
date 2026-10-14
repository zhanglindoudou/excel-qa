# BIRD Mini-Dev 测评与入库链路缺陷修复（2026-10-13）

> 结论速览：**BIRD 数据可以测，已接入并跑通部分链路**。过程中发现并修复了入库管线的
> 两个真实缺陷（性能 O(n²)、层级误判导致 prompt 爆上下文）。另在追查准确率时又挖出
> **第三个更严重的静默数据丢失缺陷**（占位符 `-` 被当汇总行整行剔除）。
>
> ⚠️ **重要更正**：初版报告的 10% 基线不可信——它建立在「污染数据 + 数据静默丢失」之上。
> 重新入库后为 **25%**，但 superhero 仍缺 17% 数据未解决，该数字仍偏低。详见 §六。

---

## 一、数据接入

链接指向 **BIRD**（NeurIPS 2023 D&B Track，[论文](https://proceedings.neurips.cc/paper_files/paper/2023/hash/83fc8fab1710363050bbd1d4b8cc0021-Abstract.html)）：
12,751 题 / 95 库 / 33.4GB。采用官方轻量版 **Mini-Dev**（500 题 / 11 个 SQLite 库）。

| 项 | 值 |
|---|---|
| 下载源 | `https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip`（801MB，境内快） |
| 落盘 | `scripts/eval/data/bird/`（gitignore） |
| 题目格式 | `{db_id, question, evidence, SQL, difficulty}` |
| 金标库 | 官方直接提供 `.sqlite`，**无需重建**；金标 SQL 为原生 SQLite 方言，**不需要 `normalize_sql`** |

新增适配层（复用现有 DuSQL harness，改动最小化）：

- [fetch_bird.py](../../../scripts/eval/fetch_bird.py) — 按 `db_id` 切题 → `subset/<db>/questions.json`；官方 sqlite 复制为 `gold/<db>.db`
- [run_eval_bird.py](../../../scripts/eval/run_eval_bird.py) — 编排 ingest → ask → 落盘（`run_gold_on` 指定 BIRD 金标路径，跳过 normalize）
- [judge_bird.py](../../../scripts/eval/judge_bird.py) — 复用 judge 三票判定，仅替换金标查找路径
- `build_excel_from_sqlite.py` — 加 `root` / `max_rows` 参数（原硬编码 DuSQL 目录）
- `config.py` — 修正过期 `BASE_URL`（见 §四）

### 选库（本轮小样本）

| 库 | 表数 | 行数 | 难度分布 | 结果 |
|---|---|---|---|---|
| superhero | 10 | 10,614 | simple 14 / moderate 26 / challenging 12 | ✅ 跑通（但丢 17% 行） |
| toxicology | 4 | 36,922 | simple 5 / moderate 17 / challenging 18 | ✅ 跑通 |
| california_schools | 3 | 29,941 | simple 8 / moderate 17 / challenging 5 | ❌ 类型死循环 |

大库（financial 108 万行、card_games 80 万行、codebase_community 74 万行）留待后续带截断策略的第二轮。

---

## 二、缺陷 1：表头启发式 O(rows²) —— 已修复 ✅

**现象**：california_schools 入库超时，`parse_excel` 600s 未完成。

**根因**：`_header_heuristic` 对**每一个候选行**都重建一次「其下方全部值的集合」
（`{... for r in matrix[idx+1:] ...}`）。17,686 行的 `schools` 表单 sheet 即 >240s，
cProfile 显示 20.3 亿次函数调用。任何大表都会撞 ingest 的 600s 硬超时。

**修复**：改为后缀信息一次算出（自下而上增量维护值计数 + 非空格后缀和 +
`last_nonempty_row`），复杂度降到 O(rows × cols)。

**效果**：`california_schools` 解析 **>240s → 15.0s（16×）**；测试套件总时长 46s → 2s。

**等价性保证**（防「为提速改语义」）：
- 先写失败的性能测试（复现 16.2× 平方比）
- 与 git HEAD 原实现做 **12,000 组随机矩阵模糊对照，0 差异**，覆盖 4 种取值分布
  （低基数 / 常规中文 / 高基数 / 混合含空值）
- 中途三次推错等价式（漏排最后一行、`break` vs `continue`、eligible 计数口径），
  均由该 fuzz 抓出，未流入生产代码

位置：[parse_excel.py:168](../../../.opencode/skills/excel-smart-qa/scripts/parse_excel.py#L168)

---

## 三、缺陷 2：层级误判 → 分析 prompt 爆上下文 —— 已修复 ✅

**现象**：性能修好后入库仍失败，LLM 返回 400。因 `llm_client` 用 `raise_for_status()`
丢弃响应体，本地起透明代理抓包才看到真因：

```
This model's maximum context length is 1048576 tokens.
However, you requested 5399910 tokens (5367910 in the messages, 32000 in completion)
```

**根因链**：`frpm` 是扁平事实表，但 `find_seq_col` 把普通数值列误认成「层级序号列」→
近万行被判为「分组行」→ `sum_check` 逐组×逐数值列产出 **6.29M 字符**判定
（`rows` 另有 1.1M）→ structure JSON 共 **7.9MB** 整体注入分析 prompt → 5.37M tokens。

**修法探索过程（重要）**：先后尝试 6 个统计特征想区分真伪层级列，**均无法分离**：

| 特征 | 真层级 | BIRD 误判列 | 可分? |
|---|---|---|---|
| 全局唯一性 uniq/vals | 1.0 | 0.98 | ✗ |
| uniq/rows 基数 | 0.33–1.0 | 0.000–0.697 | 部分重叠 |
| DOT 段长 ≤2 | 成立 | Latitude=37.658212 段长 6 | 部分有效 |
| 组占比 group/rows | 0.33–0.83 | **0.775 / 0.952** | ✗ 完全重叠 |
| 相邻同值 | 0 | 0.000 | ✗ |
| 空值来源列 | 集中在序号列 | 分散 | ✗ |

结论：**靠启发式给宽表判层级本质上不可靠**，继续调阈值是徒劳。

**最终方案：产物规模硬护栏**。`detect_hierarchy` 中分组行数超过
`MAX_HIERARCHY_GROUP_ROWS = 500` 时直接判为非层级并返回 None。依据是真层级表的骨架是
「一个组挂多条明细」，组数是个位到百级；宽表被误判时几乎每行都是组。
宁可漏判超大伪层级，也不让入库整链崩掉。（同时保留了点分段长等有效约束。）

**效果**：structure JSON **7,937,955 → 53,522 字符（缩小 148×）**，全 BIRD 各库最大
57,522 字符，远低于上下文上限。

位置：[hierarchy.py](../../../.opencode/skills/excel-smart-qa/scripts/hierarchy.py)（常量 + `detect_hierarchy` 护栏）

---

## 四、附带修正

- `scripts/eval/config.py` 的 `BASE_URL` 默认值过期：原 `172.20.0.30` 实为 `my_nginx`
  （不转发 `/api`），qa-backend 实测 IP 为 `172.20.0.7`。已改默认值并加注释提醒容器
  重启后需重新核对（或用 `EVAL_BASE_URL` 覆盖）。
- `judge.run()` 的报告路径硬编码为 DuSQL 报告文件，跑 BIRD 会覆盖它。本轮已用
  `git checkout` 恢复；建议后续把报告路径参数化。

---

## 五、准确率追凶：为什么初版只有 10%

你质疑 10% 这个数字，是对的。顺着这条线查出**测评本身被两件事污染**：

### 污染 A：评测跑在「修复前入库」的脏数据上

第一轮跑的 superhero/toxicology 是**修缺陷②之前**入库的，说明书里还留着错误的
层级结构（把 superhero 拆成 `superhero_groups` + `superhero`，折叠掉了 `hero_power`
/ `superpower` / `colour` 等关联表）。检索自然召不回这些表，SQL 只能在单表内用
`LIKE '%Agility%'` 瞎凑。

清掉重入库后，说明书正确列出全部 10 张表，系统开始能走正确的多表 JOIN。
**准确率 10% → 25%（翻 2.5 倍）**，3-D Man 这类题直接答对。

教训：**改了入库代码必须删旧数据集重跑**，否则测的是历史 bug 不是当前能力。

### 污染 B：数据静默丢失（见 §六，新发现的独立缺陷）

即使重入库，superhero 表仍只有 625 行（应 750），缺 17%。这使 25% 仍然偏低。

---

## 六、缺陷 3：占位符 `-` 被当汇总行整行剔除 —— 新发现 🔴

**现象**：入库后 PG 里 superhero 表 625 行，Excel 实际 750 行，**丢 125 行**；
其他表（publisher/race/colour…）行数正常。缺失的 id 散布全表（4, 8, 21, 22…），
无明显规律，一度让人以为是主键冲突或 DATA_START_ROW 问题。

**定位过程**：
1. 排除主键冲突——Excel 里 id 全唯一，PG 主键约束正常；
2. 排除 `DATA_START_ROW=5`——那只丢前 3 行，且首行 id=4 与「id=4 缺失」矛盾；
3. 逐表对比行数——**只有 superhero 丢 125**，锁定与该表数据内容相关；
4. 直接调 `_read_table_rows('superhero', …)` → 返回 **625 行**，与 PG 完全吻合
   （本函数读出但 PG 没有的 id 数 = 0）。丢行发生在**读取阶段内部**。

**根因**：`load_to_db._read_table_rows` 里的 `_is_summary_row` 把单元格文本为
`"—"` / `"-"` 的行当作展示性汇总行整行剔除。而 superhero 的 `full_name` 列有
**125 个 `"-"`**（业务含义是「该英雄无公开全名」的占位符），于是这 125 条明细
被误删。

**影响面**：不限于 BIRD——**任何用 `-`/`—` 作「无此信息」占位符的表都会静默丢明细行**。
中文业务里这种占位符极常见（报表导出、CRM 导出、人工填报）。这是三个缺陷里最危险的，
因为它**不报错、不告警**，悄悄少数据，下游所有统计口径都被污染。

**修法方向**（待定，需你定夺）：
- 汇总行判定应收紧：`-`/`—` 只有在「该行除标识列外全为空」或「位于表尾连续区」时才视为
  汇总；单列出现占位 dash 不应触发整行剔除。
- 或者：占位符剔除只作用于**被识别为合计/汇总用途**的列，而非任意列。
- 兜底：`load_postgres` 回读 COUNT 与 Excel 数据行数比对，差异超阈值时告警而非静默通过。

位置：[load_to_db.py `_is_summary_row`](../../../.opencode/skills/excel-smart-qa/scripts/load_to_db.py)

---

## 七、BIRD 基线（修正后：superhero + toxicology，各 10 题）

```
accuracy = 25.00%   correct 5 / denom 20
verdicts: wrong 13 · correct 5 · unclear 1 · (入库失败 1 = california_schools)
stages:   结果错误 13 · 空结果闸门 2 · 入库失败 1
```

⚠️ 此数字仍受 §六 数据丢失拖累（superhero 缺 17%），修完缺陷③应再刷新。

### 剩余失败模式（修完数据丢失后的真实短板）

**A 类·跨语种语义映射**：英文问题 vs 中文调优的改写/说明书/rerank。
**B 类·聚合口径**：`COUNT(DISTINCT CASE WHEN)` 去重语义、条件聚合分母偏差
（toxicology 集中，与原 DuSQL 报告 B/F 类同源）。
**C 类·并列排名**：ORDER BY 平级处理与金标 RANK() 语义不一致。

注：修好数据丢失后，很多「结果错误」可能消失（如 superhero 计数差源于缺行）。

---

## 八、下一步建议（按 ROI 重排）

1. **修缺陷 3（占位符丢行）**——最高优先级。静默数据丢失是所有统计的地基裂缝，
   且中文业务高频命中。修完才能拿到可信基线。
2. **修缺陷 4（编码列 number/text 死循环）**——解锁 california_schools，通用性强。
3. **B/C 类聚合与排名口径**治理，对 DuSQL 同样有收益。
4. **跨语种改造**（成本高，视业务是否需要英文问数）。
5. **大库第二轮**：带 `max_rows` 截断跑 financial/card_games，专测承载。

---

## 九、遗留缺陷（未修）

### 缺陷 4：编码列 number/text 类型死循环

**现象**：california_schools 报「分析1 修正超限（3 轮 + opencode 兜底均失败）」。

**根因**：`CDSCode` / `County Code` / `District Code` / `School Code` / `cds` 等**编码列**
以数字存储，结构层 `_infer_type` 推断为 `number`，LLM 按业务语义判为 `text`，
`validate_logical` 要求两者一致 → 每轮报 `TYPE_MISMATCH`，LLM 无法两全 → 3 轮耗尽。

**影响面**：任何「编码用数字存储」的中文表（工号、身份证号、邮编、行政区划码）都会触发。

**修法方向**：编码列识别（列名含 code/id/编号 + 值为定长数字串）后，允许 LLM 判 text
而不报 TYPE_MISMATCH，或在结构层就把编码列归 text。

### 已知既有失败（与本次无关）

`tests/test_db_utils.py` 2 项、`tests/test_e2e.py` 4 项在**修改前即失败**
（已用 git stash 对照确认），属环境/历史问题。

---

## 十、产物索引

| 产物 | 路径 |
|---|---|
| 逐题记录 | `scripts/eval/data/eval_results_bird.json` |
| judge 统计（修正后） | `scripts/eval/data/judge_bird_fixed.json` |
| judge 统计（初版，勿用） | `scripts/eval/data/judge_bird_partial.json` |
| 适配脚本 | `scripts/eval/{fetch_bird,run_eval_bird,judge_bird}.py` |
| 缺陷 1 修复 | `.opencode/skills/excel-smart-qa/scripts/parse_excel.py` |
| 缺陷 2 修复 | `.opencode/skills/excel-smart-qa/scripts/hierarchy.py` |
| 缺陷 3 定位 | `.opencode/skills/excel-smart-qa/scripts/load_to_db.py::_is_summary_row` |
| 新增测试 | `tests/test_parse_excel.py`（性能+等价）、`tests/test_hierarchy.py`（误判+护栏） |

### 复现命令

```bash
# 数据准备
curl -o scripts/eval/data/bird/minidev.zip \
  https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip
unzip -q scripts/eval/data/bird/minidev.zip -d scripts/eval/data/bird
python3 -m scripts.eval.fetch_bird

# Excel 生成
ROOT=scripts/eval/data/bird/minidev/MINIDEV/dev_databases
for db in superhero toxicology california_schools; do
  python3 -m scripts.eval.build_excel_from_sqlite \
    $db scripts/eval/data/bird/excel/$db.xlsx $ROOT
done

# 跑题 + 判定（注意：改入库代码后须先删旧 dataset 再跑）
EVAL_BASE_URL=http://172.20.0.7:8000 python3 -m scripts.eval.run_eval_bird --per 10
python3 -m scripts.eval.judge_bird --out scripts/eval/data/judge_bird_fixed.json

# 回归测试
cd .opencode/skills/excel-smart-qa && python3 -m pytest tests/ -q
```

---

