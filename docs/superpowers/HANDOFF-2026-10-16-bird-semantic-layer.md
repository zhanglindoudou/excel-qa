# Session 交接：BIRD 测评与语义层优化

> 新 session 读本文件即可接续。日期：2026-10-16

## 一、任务背景

用户分享 BIRD benchmark（NeurIPS 2023 D&B），问「这个数据能测试么」。选定范围：小样本联通验证（3 个小库 × 10 题）。

演进路径：**初测 10% → 用户质疑 → 全清重测 25% → 用户说"修" → 修 5 个入库缺陷 → 可信基线 46.67% → 攻语义层（本次未完成）**

## 二、已完成并提交的工作（git log 可查）

| commit | 内容 |
|---|---|
| `236cb3e5` | 缺陷⑤ render 层字段名安全兜底清洗（空格/括号→下划线，注入字符仍拒绝） |
| `b5a15fb0` | 缺陷④+ code_like 系统性治理：parse 阶段值形态识别编码列，validate 豁免 number→text |
| `464e7944` | 缺陷② 层级序号列收紧 + 产物规模护栏（structure JSON 7.9MB→53KB） |
| `3a265f82` | BIRD Mini-Dev 测评适配层（fetch_bird / run_eval_bird / judge_bird） |
| `8e90d5de`~`98fe9664` | SDD change `code-column-detection` 验证报告(PASS) + 归档 |

另有早前提交的缺陷①（表头启发式 O(n²)→O(rows×cols)，california_schools 解析 240s→15s）、缺陷③（占位符 `-` 误删明细行，superhero 找回 125/750 行）。

### 五个已修缺陷速览
1. **①** `_header_heuristic` O(n²) 性能 → 后缀计数法，16× 提速，12000 组 fuzz 对拍零差异
2. **②** 扁平表误判层级致 structure JSON 撑爆 prompt（5.37M tokens > 上限 1048576）→ `MAX_HIERARCHY_GROUP_ROWS=500` 硬护栏
3. **③** `_is_summary_row` 把占位符 `-` 当汇总行整行剔除 → 收窄为只剔合计/总计/小计/Grand Total
4. **④** 编码列（CDSCode/NCESDist/DOC/SOC/Ext…）number↔text 修正死循环 → parse 产 `code_like`（全纯数字且含前导零）+ validate 消费
5. **⑤** 普通表路径字段名含空格/括号致 render ValueError 崩溃 → `_clean_identifier` 安全清洗（先检注入字符拒绝，再洗排版分隔符）

## 三、可信基线（重要）

**BIRD Mini-Dev 三库 × 10 题 = 30 题，准确率 46.67%（14 correct）**

按库：superhero 8/10、toxicology 6对+1partial/10、california_schools 0对/10（首次入库成功但语义全错）

失败分布：**入库失败 0 / 检索失败 0 / 空结果闸门 0** —— 基础设施类失败清零，剩余全是"结果错误"（语义层问题）。

数据文件：`scripts/eval/data/judge_bird_final.json`（这是 A 组基线，勿删）

## 四、本次未完成的工作：语义层 A+B 两类修复

### 诊断结论（16 道错题分类）

**先剔除 4 道"假错题"**：金标返回行数超系统 `max_query_rows=500` 被截断误判（金标实际 7806/1239/1165/8574 行）。已改 `scripts/eval/_scratch/backend.env` 的 `MAX_QUERY_ROWS=20000`。

真语义问题 12 道，选定了两类做修复：
- **A 类（3题）缺 RANK() 窗口函数**：问题要求排名时只 ORDER BY，不产出名次列
- **B 类（3题）聚合去重缺失 COUNT(DISTINCT)**：JOIN 放大后用裸 COUNT(*) 导致虚高（如碳占比 81.36% vs 金标 38.81%）

未选修的：凭空多加 rtype='S' 约束（业务上不算错，属过度推理）、JOIN 类型错、列选错、数据边界差 1。

### 实现与实验结果：**净负收益，建议回退**

走完了 SDD 流程（change `rank-and-distinct-sql-guidance`，open 守卫已过），在 `SQL_SYSTEM_PROMPT` 插入两条规则：
- **11c** 展示型排名要给名次列（RANK() OVER，不套用规则9的LIMIT 1）
- **11d** JOIN 放大下的去重计数（COUNT(DISTINCT 主键)）

TDD 测试全绿（296 passed，含 TestDisplayRankRule 6 例 + TestCountDistinctRule 8 例 + 守护测试）。

**消融实验结果（关键）**：

| 组 | 配置 | 分数 | SQL 与A相同率 |
|---|---|---|---|
| A | 无新规则 | **46.67%** (14/30) | — |
| B | 只 11c | 40.00% (12/30) | 0/30 全变 |
| C | 只 11d | 40.00% (12/30) | 0/30 全变 |
| D | 11c+11d | 40.00% (12/30) | 0/30 全变 |

决定性证据：**B 组与 C 组的 SQL 逐字节完全相同（30/30）**，且：
- 三道 Rank 题在 B 组里**依然没用 RANK()** —— 规则进了 prompt 但模型不遵守
- B 组（不含 11d）也出现了 `COUNT(DISTINCT` —— 那不是规则的功劳，模型本来就会

**结论：往 system prompt 加这类结构规则推不动模型的既有先验，且扰动注意力致整体退步。此路不通。**

## 五、⚠️ 重要过程教训（务必记住）

**uvicorn 长驻进程会缓存 Python 模块。改完 skill 代码不重启 backend，跑的就是旧代码。**

本会话前三轮消融全部无效（B/C/D 三组 SQL 逐字节相同），就是因为改了 `rag_pipeline.py` 没重启容器。修正方法：
```bash
docker restart qa-backend && sleep 14
# 验证真的加载了新内容：
docker exec qa-backend sh -c 'cd /app && python3 -c "
import sys; sys.path.insert(0,\"/skills/excel-smart-qa-search\")
from scripts import rag_pipeline as rp
print(\"has 11c:\", \"11c.\" in rp.SQL_SYSTEM_PROMPT, \"| has 11d:\", \"11d.\" in rp.SQL_SYSTEM_PROMPT)"'
```

其他教训：
- 报基线数字前要确认测评口径与系统护栏一致（500 行截断那事是我上一轮的疏漏）
- 消融实验必须先证明"改动确实生效"，再看效果；否则得出的是噪声

## 六、当前工作区状态（✅ 已处理，2026-10-16 本 session）

**11c/11d 已回退，基线固化。** 详见存档报告 `docs/superpowers/reports/2026-10-16-rank-distinct-ablation.md`。

- `rag_pipeline.py` / `test_rag_pipeline.py` 已 `git checkout` 恢复基线（skill 测试 282 passed）
- `docker restart qa-backend` 后运行时验证 `has 11c: False | has 11d: False`
- change 产物（openspec change + plan）保留作记录，最终裁定见上述报告；不走 verify/archive

消融辅助脚本（gitignored，在 `scripts/eval/_scratch/`）：
- `ablate_rules.py <both|only_c|only_d|none>` — 按标记切换规则组合
- `rag_pipeline.ablation_base.py` — 含 11c+11d 的备份

## 七、环境速查

- **backend**: `qa-backend` 容器，IP `172.20.0.7:8000`，bind mount `/skills`(ro)、`/assets`、`/app/app`
  - 重建命令：`docker run -d --name qa-backend --network docker_backend --restart unless-stopped -v /data/excel-smart-qa/.opencode/skills:/skills:ro -v /data/excel-smart-qa/data:/assets:rw -v /data/excel-smart-qa/docker/backend/app:/app/app:rw --env-file scripts/eval/_scratch/backend.env docker-qa-backend:latest uvicorn app.main:app --host 0.0.0.0 --port 8000 --timeout-graceful-shutdown 5`
  - LLM: deepseek-v4-flash，余额充足（已充值 ~99元）
- **跑测评**：`EVAL_BASE_URL=http://172.20.0.7:8000 python3 -m scripts.eval.run_eval_bird --per 10`（约 20 分钟）
- **judge**：`python3 -m scripts.eval.judge_bird --out <file>`，跑完必须 `git checkout -- docs/superpowers/reports/2026-08-18-dusql-eval.md`（judge 报告路径硬编码到 DuSQL 文件）
- **清库**：drop 16-hex PG schema CASCADE + `TRUNCATE asset_chunk_vectors,asset_chunks,asset_tables,asset_files,asset_datasets RESTART IDENTITY CASCADE` + redis DEL `ingest:* ask:* task_index:*`（**bull:* 是别的服务的队列，绝不能动**）
- **改代码后必做**：`docker restart qa-backend`（见第五节教训）

## 八、下一步候选方向

1. ~~**回退 11c/11d**，固化 46.67% 基线，把消融结论写进报告存档~~ ✅ 已完成（见第六节 + `reports/2026-10-16-rank-distinct-ablation.md`）
2. **换思路攻语义层**：prompt 规则推不动，可考虑
   - few-shot 示例注入（给具体 Q→SQL 范例而非抽象规则）
   - SQL 后置校验器（确定性检测"排名题缺名次列"并触发重生成）
   - 历史参考 SQL 闭环强化（qa-pipeline.md §12 已有机制）
3. **扩样本**：当前 30 题太小，每题影响 3.3pp。若要对外汇报建议每库 30 题起
4. **回到中文主场**：DuSQL 原基线 80%，在中文场景验证任何优化的真实收益更有说服力

## 九、必读文档

- `docs/tech/qa-pipeline.md` — 问答链路全图（§16 已知局限清单，B3 正是本次碰到的比率口径问题）
- `docs/tech/ingest-full-reference.md` — 入库管线参数与机制全量
- `openspec/specs/code-column/spec.md` — 已归档的编码列识别 canonical spec
- `openspec/changes/rank-and-distinct-sql-guidance/` — 本次已关闭的 change（proposal/design/tasks 完整；最终裁定见 `reports/2026-10-16-rank-distinct-ablation.md`）
- `docs/superpowers/plans/2026-10-15-rank-and-distinct-sql-guidance.md` — 实现计划
- `docs/superpowers/reports/2026-10-13-bird-eval-and-ingest-fixes.md` — 缺陷①~⑤ 与 25% 基线的原始报告
