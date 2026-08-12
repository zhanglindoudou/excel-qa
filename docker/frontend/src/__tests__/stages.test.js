import { describe, it, expect } from 'vitest'
import { STAGE_LABELS, STAGES } from '../stages'

const EXPECTED_KEYS = ['parsing', 'analyzing1', 'validating1', 'analyzing2',
  'validating2', 'materializing', 'vectorizing', 'done', 'failed']

describe('STAGE_LABELS', () => {
  it('覆盖全部阶段 key', () => {
    for (const k of EXPECTED_KEYS) {
      expect(STAGE_LABELS[k], `缺少阶段 ${k}`).toBeTruthy()
    }
  })
  it('就绪阶段映射正确', () => {
    expect(STAGE_LABELS.done).toBe('就绪')
  })
})

describe('STAGES', () => {
  it('每个节点有 key/label/desc', () => {
    for (const s of STAGES) {
      expect(s.key).toBeTruthy()
      expect(s.label).toBeTruthy()
      expect(s.desc).toBeTruthy()
    }
  })
  it('首节点是结构解析', () => {
    expect(STAGES[0].key).toBe('parsing')
  })
})
