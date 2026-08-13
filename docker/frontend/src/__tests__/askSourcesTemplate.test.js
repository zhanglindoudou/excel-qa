// SSR 回归测试: 数据来源区模板装配(参照 ingestUploadTemplate 模式)
// 1) 有 tables + dataset_id → 渲染全部表名与说明书 [查看] 入口
// 2) tables 缺失(旧任务) → 表行兜底显示 —, 说明书仍可查看
// 3) 无 dataset_id → 表行与说明书都兜底显示 —
import { describe, it, expect } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import Fixture from './AskSourcesFixture.vue'

function render(props) {
  return renderToString(createSSRApp(Fixture, props))
}

describe('数据来源区 模板装配', () => {
  it('有 tables + dataset_id: 渲染全部表名与说明书查看入口', async () => {
    const html = await render({
      datasetId: 'uuid-1',
      datasetName: '进口预测',
      tables: ['lng_import_forecast', 'dim_region'],
    })
    expect(html).toContain('lng_import_forecast')
    expect(html).toContain('dim_region')
    expect(html).toContain('[查看]')
    expect(html).not.toContain('—')
  })

  it('tables 缺失(旧任务 artifacts): 表行兜底显示 —, 说明书仍可查看', async () => {
    const html = await render({ datasetId: 'uuid-1', datasetName: '进口预测', tables: undefined })
    expect(html).not.toContain('lng_import_forecast')
    expect(html).toContain('—')
    expect(html).toContain('[查看]')
  })

  it('无 dataset_id: 表行与说明书均兜底显示 —, 不渲染可点入口', async () => {
    const html = await render({ datasetId: '', datasetName: '', tables: ['lng_import_forecast'] })
    expect(html).not.toContain('lng_import_forecast')
    expect(html).not.toContain('[查看]')
    expect(html).toContain('—')
  })
})
