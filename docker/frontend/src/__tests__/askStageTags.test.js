import { describe, it, expect } from 'vitest'
import { computeStageTags } from '../stages'

describe('computeStageTags', () => {
  it('回答完成（done）时所有标签均为 success——完成按钮不得继续闪烁', () => {
    // 复现 bug：stage=done 时最后标签（完成）state 被算成 process → pulse 无限动画
    const tags = computeStageTags('done')
    expect(tags.length).toBeGreaterThan(0)
    for (const t of tags) {
      expect(t.state).toBe('success')
    }
  })

  it('failed 时全部标签为 error', () => {
    const tags = computeStageTags('failed')
    for (const t of tags) {
      expect(t.state).toBe('error')
    }
  })

  it('进行中：已完成阶段 success、当前阶段 process、后续 wait', () => {
    const tags = computeStageTags('retrieving')
    const names = tags.map(t => t.state)
    expect(names.filter(s => s === 'success')).toContain('success') // rewriting 完成
    expect(names.filter(s => s === 'process').length).toBe(1) // 当前阶段唯一
    expect(names.filter(s => s === 'wait').length).toBeGreaterThan(0)
  })

  it('未知阶段安全降级：全部 wait（或按序 wait）', () => {
    const tags = computeStageTags('')
    expect(tags.every(t => t.state === 'wait')).toBe(true)
  })
})
