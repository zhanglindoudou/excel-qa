/**
 * 入库历史列表过滤（纯函数，可测）。
 *
 * rows: ingest 任务列表（含 dataset/filename/dataset_id/status/_isActive）
 * filters: { keyword, status, active }
 *   keyword: 匹配数据集名/源文件名/数据集 id（忽略大小写）
 *   status: pending|running|success|error（空串不过滤）
 *   active: 'active'|'inactive'（空串不过滤）
 */
export function filterHistory(rows, { keyword = '', status = '', active = '' } = {}) {
  const kw = String(keyword || '').trim().toLowerCase()
  return (rows || []).filter((row) => {
    if (kw) {
      const haystack = [row.dataset, row.filename, row.dataset_id]
        .filter(Boolean).join(' ').toLowerCase()
      if (!haystack.includes(kw)) return false
    }
    if (status && row.status !== status) return false
    if (active === 'active' && row._isActive === false) return false
    if (active === 'inactive' && row._isActive !== false) return false
    return true
  })
}
