# unit-normalize-consistency 任务

## 1. 准备
- [x] 1.1 阅读 proposal 与 parse_excel/load_to_db/rag_pipeline，确认改动边界
- [x] 1.2 补齐 delta spec 验收场景（%/万/亿换算、非纯数字、误判防护、spec声明、问答层不二次换算）
- [x] 1.3 确认验收标准对应 spec 各 requirement/scenario

## 2. 实现（强制 TDD：先失败测试 → 最小实现 → 重构）
- [ ] 2.1 parse_excel：写失败测试——达标带单位列产出 `normalize_on_load=True` + 正确 `scale_factor`（%→0.01,万→1e4,亿→1e8）；未达标列为 False
- [ ] 2.2 parse_excel：实现归一化决策字段输出，测试转绿
- [ ] 2.3 load_to_db：写失败测试——normalize 列 `'10%'`→0.1、`'5000万'`→50000000、无法解析→NULL，列建为数值类型
- [ ] 2.4 load_to_db：实现写库前换算，测试转绿
- [ ] 2.5 spec 渲染：写失败测试——已标准化列说明含"已标准化/无需剥皮"、不含剥皮指令；实现转绿
- [ ] 2.6 rag_pipeline：写失败测试——已标准化列跳过 P3/P7 与剥皮 CAST；未标标准化仍兜底；实现转绿
- [ ] 2.7 回滚开关 QA_UNIT_NORMALIZE_ON_LOAD：关闭时不换算、恢复旧行为，加测试

## 3. 收尾
- [ ] 3.1 跑 skill 全量 pytest 记录零回归
- [ ] 3.2 重建受影响评测集(互联网企业/医院等)入库，逐题问答 + judge，新旧两集消融验证净正收益且零误伤
- [ ] 3.3 勾选本文件所有任务并提交
