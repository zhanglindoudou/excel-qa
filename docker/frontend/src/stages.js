// 入库流水线阶段定义（IngestProgress 进度条与入库历史列表共用）
export const STAGE_LABELS = {
  parsing: '结构解析',
  analyzing1: '业务分析',
  validating1: '逻辑校验',
  analyzing2: '深度建模',
  validating2: '一致性校验',
  materializing: '落地入库',
  vectorizing: '向量化',
  done: '就绪',
  failed: '失败',
}

export const STAGES = [
  { key: 'parsing', label: '结构解析', desc: '读取 Excel 表结构与字段' },
  { key: 'analyzing1', label: '业务分析', desc: '识别指标、实体与关系' },
  { key: 'validating1', label: '逻辑校验', desc: '验证分析结果的一致性' },
  { key: 'analyzing2', label: '深度建模', desc: '生成说明书、Schema 与 Chunk' },
  { key: 'validating2', label: '一致性校验', desc: '复核模型与原始数据' },
  { key: 'materializing', label: '落地入库', desc: '写入数据库与索引' },
  { key: 'vectorizing', label: '向量化', desc: '构建语义检索向量' },
  { key: 'done', label: '就绪', desc: '数据集可查询' },
]

// 入库任务状态标签（上传队列展示用）
export const STATUS_LABELS = {
  pending: '排队中',
  running: '处理中',
  success: '完成',
  error: '失败',
}

// ── 问答流水线阶段（AskPage 处理流水线展示共用）──
export const Q_STAGES = [
  { key: 'rewriting', label: '改写' },
  { key: 'retrieving', label: '检索' },
  { key: 'reranking', label: '精排' },
  { key: 'generating_sql', label: '生成SQL' },
  { key: 'executing_sql', label: '执行' },
  { key: 'summarizing', label: '总结' },
  { key: 'done', label: '完成' },
]

const Q_ORDER = Object.fromEntries(Q_STAGES.map((s, i) => [s.key, i]))

/**
 * 计算问答流水线各阶段展示状态。
 * 规则：failed → 全部 error；done → 全部 success（含"完成"自身——修复
 * "回答完成但完成按钮持续闪烁"：done 与最后标签 order 相等曾被算成
 * process 而无限 pulse）；进行中 → 已完成 success / 当前唯一 process / 后续 wait；
 * 未知/空阶段 → 全部 wait（安全降级，无动画）。
 */
export function computeStageTags(stage) {
  return Q_STAGES.map(s => {
    let state
    if (stage === 'failed') {
      state = 'error'
    } else if (stage === 'done') {
      state = 'success'
    } else if (Q_ORDER[stage] == null) {
      state = 'wait'
    } else if (Q_ORDER[stage] > Q_ORDER[s.key]) {
      state = 'success'
    } else if (Q_ORDER[stage] === Q_ORDER[s.key]) {
      state = 'process'
    } else {
      state = 'wait'
    }
    return { ...s, state }
  })
}
