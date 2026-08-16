import { ref } from 'vue'

/**
 * 数据集列表解析 + uuid ↔ 展示名映射。
 *
 * 数据集标识 uuid 化后，前端下拉 value=dataset_id(uuid)、label=name(中文展示名)，
 * 数据来源区等展示点把 uuid 映射回中文名。
 *
 * listFn 由调用方注入（默认用 datasetApi.list），便于测试。
 */
export function normalizeDatasets(data) {
  if (!Array.isArray(data)) return []
  if (data.length === 0) return []
  if (typeof data[0] === 'object' && data[0] !== null) {
    // 新格式: [{dataset_id, name, name_en, source_file, file_md5, is_active, inactive_reason}]
    return data.map((d) => ({
      dataset_id: d.dataset_id,
      name: d.name,
      name_en: d.name_en || '',
      source_file: d.source_file || '',
      file_md5: d.file_md5 || '',
      is_active: d.is_active !== false,   // 缺省视为有效（旧数据）
      inactive_reason: d.inactive_reason || '',
    }))
  }
  // 旧格式兼容: ["name1", "name2"] —— dataset_id 回退为名字本身
  return data.map((n) => ({ dataset_id: n, name: n, name_en: '' }))
}

export function useDatasets(listFn) {
  const datasets = ref([])

  async function loadDatasets() {
    const { data } = await listFn()
    datasets.value = normalizeDatasets(data)
  }

  /** uuid → 展示名；未知 id 返回原值（如旧数据或已删除数据集） */
  function nameOf(datasetId) {
    if (!datasetId) return ''
    const hit = datasets.value.find((d) => d.dataset_id === datasetId)
    return hit ? hit.name : datasetId
  }

  return { datasets, loadDatasets, nameOf }
}
