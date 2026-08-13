// 数据来源区增强(表名 + 数据库说明书)装配逻辑测试:
// 从 AskPage.vue 的普通 <script> 块导入纯函数, 验证表名列表兜底、
// 说明书入口可用性与两个弹窗(表数据/说明书)的状态机(loadRows/loadSpec 注入 mock)。
import { describe, it, expect, vi } from 'vitest'
import { sourceTables, canViewSpec, createSourceDialogs } from '../views/AskPage.vue'

function makeDialogs() {
  const loadRows = vi.fn()
  const loadSpec = vi.fn()
  const dialogs = createSourceDialogs({ loadRows, loadSpec })
  return { loadRows, loadSpec, dialogs }
}

describe('sourceTables 表名列表兜底', () => {
  it('tables 缺失(旧任务 artifacts 无此字段)时兜底为空数组', () => {
    expect(sourceTables(undefined)).toEqual([])
    expect(sourceTables(null)).toEqual([])
  })
  it('非数组(如字符串/对象)时兜底为空数组', () => {
    expect(sourceTables('lng_import_forecast')).toEqual([])
    expect(sourceTables({ 0: 'x' })).toEqual([])
  })
  it('正常数组: 保留全部表名', () => {
    expect(sourceTables(['lng_import_forecast', 'dim_region'])).toEqual([
      'lng_import_forecast',
      'dim_region',
    ])
  })
  it('混合数组: 过滤掉非字符串与空白项', () => {
    expect(sourceTables(['a', '', null, 42, '  ', 'b'])).toEqual(['a', 'b'])
  })
})

describe('canViewSpec 说明书入口可用性', () => {
  it('有 dataset_id 时可查看说明书', () => {
    expect(canViewSpec('c96c6a25-3e2e-4e2b-9b1e-1f2f3f4f5f6f')).toBe(true)
  })
  it('无 dataset_id 时不可查看(显示 —)', () => {
    expect(canViewSpec('')).toBe(false)
    expect(canViewSpec(null)).toBe(false)
    expect(canViewSpec(undefined)).toBe(false)
  })
})

describe('表数据弹窗 openTableData', () => {
  it('打开后先进入 loading, 成功后 rows 由数组的数组转为对象', async () => {
    const { loadRows, dialogs } = makeDialogs()
    loadRows.mockResolvedValue({ columns: ['a', 'b'], rows: [[1, 2], [3, 4]], total: 2 })

    const p = dialogs.openTableData('uuid-1', '进口预测', 'lng_import_forecast')
    expect(dialogs.dataDialog.visible).toBe(true)
    expect(dialogs.dataDialog.loading).toBe(true)
    expect(dialogs.dataDialog.title).toBe('进口预测 › lng_import_forecast')
    expect(loadRows).toHaveBeenCalledWith('uuid-1', 'lng_import_forecast')

    await p
    expect(dialogs.dataDialog.loading).toBe(false)
    expect(dialogs.dataDialog.error).toBe('')
    expect(dialogs.dataDialog.rows).toEqual([{ a: 1, b: 2 }, { a: 3, b: 4 }])
    expect(dialogs.dataDialog.total).toBe(2)
  })

  it('接口失败时记录 error 并关闭 loading', async () => {
    const { loadRows, dialogs } = makeDialogs()
    loadRows.mockRejectedValue(new Error('网络断开'))

    await dialogs.openTableData('uuid-1', '进口预测', 't')
    expect(dialogs.dataDialog.loading).toBe(false)
    expect(dialogs.dataDialog.error).toContain('加载数据失败')
    expect(dialogs.dataDialog.error).toContain('网络断开')
  })
})

describe('说明书弹窗 openSpec', () => {
  it('打开后进入 loading, 成功后写入 spec 全文', async () => {
    const { loadSpec, dialogs } = makeDialogs()
    loadSpec.mockResolvedValue({ dataset_id: 'uuid-1', name: '进口预测', spec: '# 说明书\n- 表: lng_import_forecast' })

    const p = dialogs.openSpec('uuid-1', '进口预测')
    expect(dialogs.specDialog.visible).toBe(true)
    expect(dialogs.specDialog.loading).toBe(true)
    expect(dialogs.specDialog.title).toBe('「进口预测」数据库说明书')
    expect(loadSpec).toHaveBeenCalledWith('uuid-1')

    await p
    expect(dialogs.specDialog.loading).toBe(false)
    expect(dialogs.specDialog.error).toBe('')
    expect(dialogs.specDialog.spec).toBe('# 说明书\n- 表: lng_import_forecast')
  })

  it('接口失败时记录 error 并关闭 loading', async () => {
    const { loadSpec, dialogs } = makeDialogs()
    loadSpec.mockRejectedValue(new Error('404 Not Found'))

    await dialogs.openSpec('uuid-1', '进口预测')
    expect(dialogs.specDialog.loading).toBe(false)
    expect(dialogs.specDialog.error).toContain('加载说明书失败')
    expect(dialogs.specDialog.error).toContain('404')
  })
})
