#!/bin/sh
# docker/opencode/audit.sh — 入库后审核
# ⚠ 已迁移到后端 HTTP API（ingest_service.py:_trigger_audit），
#    本脚本保留作为手动调试用途，不再由 docker exec 自动调用。
# 用法: audit.sh <dataset> <work_dir> <assets_dir>
# 无参数时保持容器存活
if [ $# -eq 0 ]; then
    echo "audit.sh: HTTP API mode available at http://qa-opencode:4096"
    echo "  Health:  GET /global/health"
    echo "  Session: POST /session"
    echo "  Message: POST /session/:id/message"
    echo "  Docs:    GET /doc"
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
