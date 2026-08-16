import { describe, it, expect, vi } from 'vitest'
import { normalizeDatasets, useDatasets } from '../composables/useDatasets'

describe('normalizeDatasets', () => {
  it('新格式 [{dataset_id, name, name_en}] 原样解析', () => {
    const out = normalizeDatasets([
      { dataset_id: '1a2b3c4d5e6f7890', name: '十五五期间原油管网项目规划表', name_en: 'pipeline' },
    ])
    expect(out).toEqual([
      { dataset_id: '1a2b3c4d5e6f7890', name: '十五五期间原油管网项目规划表', name_en: 'pipeline',
        source_file: '', file_md5: '', is_active: true, inactive_reason: '' },
    ])
  })

  it('旧格式 ["name1"] 兼容：dataset_id 回退为名字本身', () => {
    expect(normalizeDatasets(['甲数据集', '乙数据集'])).toEqual([
      { dataset_id: '甲数据集', name: '甲数据集', name_en: '' },
      { dataset_id: '乙数据集', name: '乙数据集', name_en: '' },
    ])
  })

  it('非数组返回空列表', () => {
    expect(normalizeDatasets(null)).toEqual([])
    expect(normalizeDatasets(undefined)).toEqual([])
    expect(normalizeDatasets([])).toEqual([])
  })
})

describe('useDatasets', () => {
  it('loadDatasets 解析新格式（value=dataset_id, label=name）', async () => {
    const listFn = vi.fn().mockResolvedValue({
      data: [
        { dataset_id: 'abcd1234ef567890', name: '计算机周边设备销售', name_en: '' },
      ],
    })
    const { datasets, loadDatasets } = useDatasets(listFn)
    await loadDatasets()
    expect(listFn).toHaveBeenCalledTimes(1)
    expect(datasets.value).toEqual([
      { dataset_id: 'abcd1234ef567890', name: '计算机周边设备销售', name_en: '',
        source_file: '', file_md5: '', is_active: true, inactive_reason: '' },
    ])
  })

  it('nameOf: uuid 映射为展示名，未知回退原值', async () => {
    const listFn = vi.fn().mockResolvedValue({
      data: [{ dataset_id: 'aabbccddeeff0011', name: '管输', name_en: '' }],
    })
    const { loadDatasets, nameOf } = useDatasets(listFn)
    await loadDatasets()
    expect(nameOf('aabbccddeeff0011')).toBe('管输')
    expect(nameOf('deadbeef00001111')).toBe('deadbeef00001111')
    expect(nameOf('')).toBe('')
    expect(nameOf(null)).toBe('')
  })

  it('nameOf 在未加载时也能回退原值不抛错', () => {
    const { nameOf } = useDatasets(vi.fn())
    expect(nameOf('abc')).toBe('abc')
  })
})
