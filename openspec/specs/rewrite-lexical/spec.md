# rewrite-lexical

## Purpose

在查询改写阶段把边界词（最多/至少/不超过…）与易含糊的统计表达归一为无歧义、贴近模型训练分布的表述，并让 SQL 生成消费该归一文本，以「输入移进舒适区」替代已被证伪的「prompt 规则硬约束」。

注：本能力经 BIRD 消融裁定**默认关闭**合入（机制就位、无机制性正信号），详见 `docs/superpowers/reports/2026-10-16-rewrite-lexical-ablation.md`。启用需显式设置 `QA_REWRITE_LEXICAL_SQL=1`。

## Requirements

### Requirement: 改写输出含归一化查询字段
系统 SHALL 在改写阶段输出的 JSON 中新增 `normalized_query` 字段：对问题中的边界比较词按既定算子口径写成显式无歧义表述；无可归一内容时该字段等于 `query` 本身。原 `query` 字段语义与用途不变。

#### Scenario: 上界词显式化
- **WHEN** 用户问题含「最多 5 个」（规则 15 口径 `<=`，含边界）
- **THEN** `normalized_query` 中出现「不超过 5 个（含 5）」或等价的显式含界表述，不再残留裸词「最多」

#### Scenario: DuSQL 惯例下界词显式化
- **WHEN** 用户问题含「最少 40」且按规则 15 口径映射为严格 `>`
- **THEN** `normalized_query` 写成「高于 40（不含 40）」等等价严格表述，与自然中文的 ≥ 直觉明确区分

#### Scenario: 无边界词时不强行改写
- **WHEN** 问题不含任何边界比较词与需归一的统计表达
- **THEN** `normalized_query` 与 `query` 相同，不引入额外措辞

### Requirement: 归一口径与规则 15 单一事实源一致
系统 SHALL 保证改写侧的边界词→算子口径与 `SQL_SYSTEM_PROMPT` 规则 15 的映射逐词一致（含「最少/最低→严格 >」的 DuSQL 刻意偏离），不得出现第二份独立口径。守护测试 MUST 断言两处的每个边界词映射方向一致。

#### Scenario: 口径漂移被测试拦截
- **WHEN** 有人修改规则 15 某词的算子而未同步改写侧指令
- **THEN** 守护测试失败并指出漂移的具体词项

### Requirement: SQL 生成优先消费归一化查询
系统 SHALL 在 SQL 生成入口使用 `normalized_query`（存在、非空、且长度合理时）替代原始问题作为 SQL prompt 的问题文本；条件不满足时回退现行为（原始问题）。检索、证据闸门、总结环节的输入文本不因本变更改变。

#### Scenario: 正常注入
- **WHEN** task artifacts 中存在有效 `normalized_query`
- **THEN** SQL prompt 的问题部分为该归一文本，日志记录注入来源标记

#### Scenario: 降级回退
- **WHEN** 改写失败或 LLM 未输出 `normalized_query` 字段
- **THEN** SQL 生成收到原始问题，链路与变更前逐字节等价（除日志外）

### Requirement: 归一化开关可控
系统 SHALL 提供环境变量开关 `QA_REWRITE_LEXICAL_SQL`（**默认关闭 `"0"`**，消融裁定后调整，见 R5 与报告）使 normalized_query 注入显式开启方可生效；关闭时 SQL 生成路径行为与本变更前一致，用于消融实验与紧急回滚。

#### Scenario: 开关缺省即关闭
- **GIVEN** 环境变量未设置
- **WHEN** 任意问答请求进入 SQL 生成且 artifacts 存在 `normalized_query`
- **THEN** SQL prompt 仍使用原始问题（来源标记 original_switch_off）

#### Scenario: 开关显式开启
- **GIVEN** 环境变量设为 `"1"`
- **WHEN** 问答请求进入 SQL 生成且 artifacts 存在有效 `normalized_query`
- **THEN** SQL prompt 使用该归一文本

### Requirement: 双基准消融验证净收益
本次变更 MUST 以双基准全量消融定去留：A=现基线、B=注入 normalized_query。判定标准：DuSQL 准确率相对基线掉分不得超过噪声带（±1 题）；BIRD 相对 46.67% 记录净变化并在报告中给出保留/回退裁定。实验前必须重启 backend 并以运行时探针证明新 prompt 已加载。

#### Scenario: 生效性前置检查
- **WHEN** B 组开跑前
- **THEN** 运行时探针确认 REWRITE_SYSTEM_PROMPT 含新指令且 ask_service 读取 normalized_query，否则禁止开跑

#### Scenario: DuSQL 回归护栏触发回退
- **WHEN** B 组 DuSQL 较 A 组掉分超过 ±1 题
- **THEN** 裁定为回退（开关置关），结论写入报告，不得带伤合入
