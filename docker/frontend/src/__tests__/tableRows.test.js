import { describe, it, expect } from 'vitest'
import { rowsToObjects } from '../tableRows'

describe('rowsToObjects', () => {
  it('数组的数组转对象数组（按列名映射）', () => {
    const columns = ['year', 'station_name', 'import_volume']
    const rows = [[2026, '中石油唐山曹妃甸LNG接收站', 56.98]]
    expect(rowsToObjects(columns, rows)).toEqual([
      { year: 2026, station_name: '中石油唐山曹妃甸LNG接收站', import_volume: 56.98 },
    ])
  })

  it('多行多列正确映射', () => {
    const columns = ['a', 'b']
    const rows = [[1, 'x'], [2, 'y']]
    expect(rowsToObjects(columns, rows)).toEqual([
      { a: 1, b: 'x' },
      { a: 2, b: 'y' },
    ])
  })

  it('行长度不足的列为 undefined', () => {
    const columns = ['a', 'b', 'c']
    const rows = [[1, 2]]
    expect(rowsToObjects(columns, rows)).toEqual([{ a: 1, b: 2, c: undefined }])
  })

  it('无 columns 或 rows 时原样返回', () => {
    expect(rowsToObjects(null, [])).toEqual([])
    expect(rowsToObjects(['a'], null)).toBeNull()
    expect(rowsToObjects(['a'], undefined)).toBeUndefined()
  })

  it('rows 为空数组时返回空数组', () => {
    expect(rowsToObjects(['a'], [])).toEqual([])
  })
})
