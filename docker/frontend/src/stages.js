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
