# code-column-detection 技术方案

## 上下文

编码列识别需在「能扫全量值」的 parse 阶段产出信号，validate 阶段只消费。原因：structure.samples 仅前 3 值，缩写编码列（NCESSchool/SOC/Ext）前几值恰无前导零，靠样本判定会漏。

约束：
- `_infer_type` 已把 Excel 数字与「纯数字文本串」都归 number，前导零信息在类型层被抹平——必须在 profiling 时单独提取。
- validate_logical 只能读 structure 里已有的字段统计，拿不到原始矩阵，故信号必须由 parse 预先算好写入 fields。
- 向后兼容：旧 structure 无新键不得报错。

## 方案

### parse_excel.py — 新增 `code_like` 统计项

在字段 profiling（构建 fields dict 处，约 line 296-315）新增计算：

```python
def _is_code_like(values):
    """编码列形态：全部非空值为纯数字串，且存在前导零值（长度>1 且 '0' 开头）。"""
    strs = [str(v).strip() for v in values if not _is_empty(v)]
    if len(strs) < 2:
        return False
    if not all(s.isdigit() for s in strs):   # 全纯数字（含 Excel 数字转字符串）
        return False
    return any(len(s) > 1 and s[0] == "0" for s in strs)  # 存在前导零
```

fields 输出增加 `"code_like": _is_code_like(nonempty_values)`。

判据说明：
- `isdigit()` 覆盖 int/float→str 与原生数字串；小数（'3.5'）非 isdigit → 不误判。
- 前导零是编码的强特征：真实数值不会以 0 打头。DOC='00'、NCESDist='0691051' 命中；Enrollment='1200'、AvgScrRead='450' 不命中。
- 阈值「≥1 个前导零」而非比例：短码列（DOC 2位）前导零占比可能低但仍是编码。

### validate_logical.py — 消费 code_like

`_is_code_column(col_name, stats=None)` 扩展签名，保留词法分支，追加：

```python
if stats and stats.get("code_like"):
    return True
```

调用点（line ~133）改为传入 `stats`：`_is_code_column(col, stats)`。

### 数据流

parse(全列扫描) → fields[code_like] → structure JSON → validate(_field_stats 取到) → TYPE_MISMATCH 豁免。

## 备选方案与取舍

1. **仅扩词法**（加 nces/doc/soc/ext 等词）：治标不治本，换个数据集又冒新缩写，否决。
2. **validate 里重扫原值**：validate 无原始矩阵，需回传 Excel，破坏分层，否决。
3. **samples 判前导零**：样本太少漏判（已验证 NCESSchool 前3值无前导零），否决。
4. **采用：parse 预计算 code_like + validate 消费**——职责清晰、全量视野、向后兼容。

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 误判普通列为编码列 | 判据要求「全纯数字 且 有前导零」双重条件；测试用 Enrollment/AvgScrRead 反例守边界 |
| 电话号/邮编被判 text 后无法做数值运算 | 本就是正确语义——这些不该做加减；如需运算 LLM 可不建议 text |
| 旧 structure 无 code_like | `.get("code_like")` 缺省 falsy，退化为缺陷④词法行为，不抛异常 |
| float 型编码（罕见）| isdigit 排除小数，保守不误伤 |
| 性能 | 每列一次 O(n) 扫描，profiling 已在遍历值，增量可忽略 |
