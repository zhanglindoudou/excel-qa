// 数据来源区增强(表名 + 数据库说明书)装配逻辑测试:
// 从 AskPage.vue 的普通 <script> 块导入纯函数, 验证表名列表兜底、
// 说明书入口可用性与两个弹窗(表数据/说明书)的状态机(loadRows/loadSpec 注入 mock)。
import { describe, it, expect, vi } from 'vitest'
import { sourceTables, canViewSpec, createSourceDialogs, createAskSourceDialogs } from '../views/AskPage.vue'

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

describe('生产注入接线 (createAskSourceDialogs): 解包 axios .data', () => {
  // 回归: datasetApi.rows/spec 返回 axios 响应 { data: payload, status, ... },
  // payload 在 .data 上。若注入处不去 .data, 弹窗将拿到顶层包装对象,
  // columns/rows/spec 恒为 undefined → 表数据弹窗永远"0 行"、说明书"暂无内容"(静默失败)。
  // 这里 mock 的是真实 axios 响应形状, 走与 AskPage.vue 完全相同的生产接线。
  it('成功响应: 弹窗拿到解包后的 payload(columns/rows/total 与 spec)', async () => {
    const api = {
      rows: vi.fn().mockResolvedValue({
        data: { columns: ['a', 'b'], rows: [[1, 2]], total: 1 },
        status: 200,
      }),
      spec: vi.fn().mockResolvedValue({
        data: { dataset_id: 'uuid-1', name: '进口预测', spec: '# 说明书\n- 表: t' },
        status: 200,
      }),
    }
    const { dataDialog, specDialog, openTableData, openSpec } = createAskSourceDialogs(api)

    await openTableData('uuid-1', '进口预测', 'lng_import_forecast')
    expect(dataDialog.error).toBe('')
    expect(dataDialog.columns).toEqual(['a', 'b'])
    expect(dataDialog.rows).toEqual([{ a: 1, b: 2 }])
    expect(dataDialog.total).toBe(1)

    await openSpec('uuid-1', '进口预测')
    expect(specDialog.error).toBe('')
    expect(specDialog.spec).toBe('# 说明书\n- 表: t')
  })

  it('请求失败: 包装原样抛出, 弹窗记录 error', async () => {
    const api = {
      rows: vi.fn().mockRejectedValue(new Error('网络断开')),
      spec: vi.fn().mockRejectedValue(new Error('404 Not Found')),
    }
    const { dataDialog, specDialog, openTableData, openSpec } = createAskSourceDialogs(api)

    await openTableData('uuid-1', '进口预测', 't')
    expect(dataDialog.error).toContain('网络断开')

    await openSpec('uuid-1', '进口预测')
    expect(specDialog.error).toContain('404')
  })
})
