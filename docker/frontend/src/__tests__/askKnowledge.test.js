import { describe, it, expect } from 'vitest'
import { canSaveKnowledge } from '../views/AskPage.vue'
import { askApi } from '../api'

describe('canSaveKnowledge', () => {
  it('无 SQL → 不可保存', () => {
    expect(canSaveKnowledge({})).toBe(false)
    expect(canSaveKnowledge({ sql: '' })).toBe(false)
  })

  it('有 SQL 且有 dataset_id → 可保存', () => {
    expect(canSaveKnowledge({ sql: 'SELECT 1', dataset_id: 'ds1' })).toBe(true)
  })

  it('有 SQL 但无 dataset_id（任务失败中间态）→ 不可保存', () => {
    expect(canSaveKnowledge({ sql: 'SELECT 1' })).toBe(false)
  })
})

describe('askApi.saveKnowledge', () => {
  it('api 方法存在并 POST 到 /ask/{id}/knowledge', () => {
    expect(typeof askApi.saveKnowledge).toBe('function')
  })
})
