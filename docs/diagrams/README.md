# 交互式架构图（Archify 生成）

本目录存放由 [Archify](https://github.com/tt-a1i/archify) 生成的**可交互 HTML 架构图**，基于提交 `98fe96647cad8e80ee53c64b83cc1113a5f1cfa6`（2026-10-14）的真实代码绘制。每张图均通过 Archify 四道自动化门：schema 校验（validate）、原子交付（deliver）、严格溯源检查（check）、真实浏览器渲染检查（browser-check）。

## 图索引

| 图 | 打开 | 源 JSON | 内容 |
|---|---|---|---|
| **整体技术架构** | [excel-qa-architecture.html](excel-qa-smart/excel-qa-architecture.html)* | `candidate.json` | 组件全景 + 信任边界：Vue/Nginx → FastAPI → rag_pipeline → PG(pgvector)，Redis 任务/SSE、MinIO 资产、LLM/Embedding/Rerank 外部服务、opencode 兜底侧挂 |
| **问答时序** | [ask-roundtrip.html](sequence-excel-qa-ask-roundtrip/ask-roundtrip.html) | `candidate.json` | 一次问答的完整往返：请求受理 → 检索重排 → SQL 生成执行 → 总结回传（8 参与者生命线） |
| **数据血缘** | [excel-qa-dataflow.html](dataflow-excel-qa-lineage/excel-qa-dataflow.html) | `candidate.json` | Excel 从上传到可查询的数据流：解析 → LLM 分析 → 物化入库 → 向量汇聚 → 检索消费 |
| **问句处理流程** | [ask-question-workflow.html](workflow-excel-qa-ask-pipeline/ask-question-workflow.html) | `candidate.json` | 含分支的主流程：路由判定 → 改写/检索 → 安全只读/表列/语义校验 → 空结果证据闸门重试 → 「未找到数据」终止 |

\* 实际路径为 `docs/diagrams/architecture-excel-qa-smart/excel-qa-architecture.html`

## 查看方式

HTML 为**自包含单文件**，无需任何依赖，直接浏览器打开即可。交互快捷键：

- `?` 显示全部快捷键 · `/` 搜索聚焦节点 · 点击节点看上下游关系卡
- `R` 追踪两点间路径 · `L` 角色对比 · `T` 深浅主题 · `F` 演示模式 · `E` 导出 PNG/JPEG/WebP/SVG

## 修改与重新生成

每个目录里的 `candidate.json` 是图的**唯一事实源**。改完后在项目根目录运行：

```bash
node /root/.dsh/profiles/web/node_modules/@tt-a1i/archify-dsh/skills/archify/bin/archify.mjs \
  finalize <type> docs/diagrams/<目录>/candidate.json docs/diagrams/<目录>/<输出>.html \
  --repo-root /data/excel-smart-qa --quality standard --json
```

注意：`meta.output` 字段必须保持相对 DSH 工作区（`/root/dsh/seven`）的路径；若在工作区外直接跑，需同步调整该字段。

## 已知取舍（如实记录）

1. **粒度合并**：原始拓扑（13 节点/15 边、11 参与者/32 消息）超出 Archify 固定网格的几何约束（同列竖直通道被堵、长回边必穿节点），已按 schema 允许的方式合并同层节点（如 embed_svc+pgvector+minio_store → 「向量与资产存储」）并折叠进程内函数调用往返。语义未丢，粒度变粗。
2. **质量档**：除架构图为 showcase 外，其余三张用 standard 档（showcase 的额外几何约束在多图节点下难以同时满足）。
3. **源码溯源（SRC 标记）未启用**：Archify 仅支持 github/gitee 的 web 链接，本项目 origin 为 github.com/zhanglindoudou/excel-qa，故图中无「点节点跳 Git 行号」功能；`candidate.json` 中保留的 sources 字段仅作本地参考。
4. 代码大版本变更后请重新生成，旧图不自动失效但会过时。
