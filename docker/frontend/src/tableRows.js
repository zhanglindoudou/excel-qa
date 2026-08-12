// 查询结果行转换：后端返回数组的数组（[[v1, v2, ...], ...]），
// el-table 需要对象数组（[{列名: v1, ...}, ...]）。
export function rowsToObjects(columns, rows) {
  if (!columns || !rows) return rows
  return rows.map(r => {
    const obj = {}
    columns.forEach((c, i) => { obj[c] = r[i] })
    return obj
  })
}
