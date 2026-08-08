#!/bin/sh
# docker/opencode/audit.sh — 入库后审核（由后端 docker exec 调用）
# 用法: audit.sh <dataset> <work_dir> <assets_dir>
# 无参数时保持容器存活（等待 docker exec 调用）
if [ $# -eq 0 ]; then
    echo "audit.sh: waiting for docker exec calls..."
    exec tail -f /dev/null
fi
set -e
DATASET="${1:?dataset}"
WORK="${2:?work}"
ASSETS="${3:?assets}"
opencode run --json "审核数据集 ${DATASET} 的知识资产（${ASSETS}/${DATASET}）：
检查 database-spec.md 的枚举值是否与 Excel 实际取值一致、统计口径是否清晰、
chunks 是否纯净（无表名/字段名/SQL）。
问题清单以 JSON 写入 ${WORK}/${DATASET}/audit.json：
{\"dataset\": \"${DATASET}\", \"issues\": [{\"severity\": \"high|low\", \"desc\": \"...\"}], \"verdict\": \"ok|needs_fix\"}"
