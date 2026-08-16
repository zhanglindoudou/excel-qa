import { describe, it, expect } from 'vitest'
import { filterHistory } from '../historyFilter'

const rows = [
  { task_id: 'a', dataset: '计算机周边设备销售', filename: '智能问数测试数据_随机.xlsx', dataset_id: 'ds1', status: 'success', _isActive: true },
  { task_id: 'b', dataset: '计算机周边设备销售', filename: '智能问数测试数据_随机.xlsx', dataset_id: 'ds2', status: 'success', _isActive: false },
  { task_id: 'c', dataset: '酒店经营数据', filename: '智能问数测试数据_酒店经营V1.xlsx', dataset_id: 'ds3', status: 'error', _isActive: true },
  { task_id: 'd', dataset: '炼厂加工量预测', filename: '17_炼厂加工量预测.xlsx', dataset_id: 'ds4', status: 'running', _isActive: true },
]

describe('filterHistory', () => {
  it('空条件返回全部', () => {
    expect(filterHistory(rows)).toHaveLength(4)
  })
  it('关键字匹配数据集名/文件名/ID（忽略大小写）', () => {
    expect(filterHistory(rows, { keyword: '酒店' })).toEqual([rows[2]])
    expect(filterHistory(rows, { keyword: '17_' })).toEqual([rows[3]])
    expect(filterHistory(rows, { keyword: 'ds1' })).toEqual([rows[0]])
  })
  it('状态过滤', () => {
    expect(filterHistory(rows, { status: 'error' })).toEqual([rows[2]])
    expect(filterHistory(rows, { status: 'running' })).toEqual([rows[3]])
  })
  it('版本过滤（有效/已失效）', () => {
    expect(filterHistory(rows, { active: 'active' })).toEqual([rows[0], rows[2], rows[3]])
    expect(filterHistory(rows, { active: 'inactive' })).toEqual([rows[1]])
  })
  it('组合条件', () => {
    expect(filterHistory(rows, { keyword: '计算机', active: 'inactive' })).toEqual([rows[1]])
  })
})
