#!/bin/bash
# cleanup.sh — 智能问数系统历史数据一键清理脚本
# 用法:
#   ./cleanup.sh                  # 全部清理（交互确认）
#   ./cleanup.sh --dry-run        # 仅列出将清理的内容，不执行
#   ./cleanup.sh --yes            # 跳过确认，直接清理
#   ./cleanup.sh --keep-redis     # 保留 Redis 缓存
#   ./cleanup.sh --keep-raw-data  # 保留 data/ 目录下的原始 Excel 和目录结构
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
DATA_DIR="$PROJECT_DIR/data"

DRY_RUN=false
SKIP_CONFIRM=false
KEEP_REDIS=false
KEEP_RAW_DATA=false

for arg in "$@"; do
    case "$arg" in
        --dry-run)       DRY_RUN=true ;;
        --yes|-y)        SKIP_CONFIRM=true ;;
        --keep-redis)    KEEP_REDIS=true ;;
        --keep-raw-data) KEEP_RAW_DATA=true ;;
        --help|-h)
            echo "用法: $0 [--dry-run] [--yes] [--keep-redis] [--keep-raw-data]"
            echo ""
            echo "清理范围（全部通过 docker exec 操作容器内服务）:"
            echo "  - PostgreSQL: 删除所有入库数据集 schema"
            echo "  - MinIO: 清空 excel-assets bucket"
            echo "  - Redis: FLUSHDB 任务状态缓存"
            echo "  - data/*/: 清理 chunks/ + 衍生 JSON/MD（保留原始 Excel）"
            exit 0
            ;;
        *) echo "未知参数: $arg (--help 查看用法)"; exit 1 ;;
    esac
done

# ── 读取 .env ──
if [ -f "$SCRIPT_DIR/.env" ]; then
    set -a; source "$SCRIPT_DIR/.env"; set +a
fi

PG_CONTAINER="${PG_CONTAINER:-wenshu-postgres}"
PGUSER="${PGUSER:-wenshu}"
PGDATABASE="${PGDATABASE:-excel_qa}"
MINIO_CONTAINER="${MINIO_CONTAINER:-wenshu-minio}"
MINIO_ACCESS_KEY="${MINIO_ACCESS_KEY:-admin}"
MINIO_SECRET_KEY="${MINIO_SECRET_KEY:-Minio@Admin2026}"
MINIO_BUCKET="${MINIO_BUCKET:-excel-assets}"
REDIS_CONTAINER="${REDIS_CONTAINER:-wenshu-redis}"
REDIS_DB="${REDIS_DB:-1}"

# ── 辅助函数 ──
run_cmd() {
    if [ "$DRY_RUN" = true ]; then
        echo "  [DRY-RUN] $*"
    else
        eval "$@"
    fi
}

pg_exec() {
    # 在 PostgreSQL 容器内执行 SQL
    docker exec "$PG_CONTAINER" psql -U "$PGUSER" -d "$PGDATABASE" -t -A -c "$1" 2>/dev/null
}

pg_exec_verbose() {
    # 同上但保留 stderr（用于 DROP 等写操作）
    docker exec "$PG_CONTAINER" psql -U "$PGUSER" -d "$PGDATABASE" -c "$1" 2>&1
}

redis_exec() {
    docker exec "$REDIS_CONTAINER" redis-cli -n "$REDIS_DB" "$@" 2>&1
}

# ── 确认 ──
echo "╔══════════════════════════════════════════════╗"
echo "║  智能问数系统 - 历史数据清理               ║"
echo "╚══════════════════════════════════════════════╝"
echo ""
echo "配置:"
echo "  PG 容器:     $PG_CONTAINER / $PGUSER@/$PGDATABASE"
echo "  MinIO 容器:  $MINIO_CONTAINER / $MINIO_BUCKET"
echo "  Redis 容器:  $REDIS_CONTAINER / DB#$REDIS_DB"
echo "  data 目录:   $DATA_DIR"
echo ""

if [ "$DRY_RUN" = true ]; then
    echo ">>> DRY-RUN 模式：仅列出操作，不实际执行 <<<"
    echo ""
fi

if [ "$SKIP_CONFIRM" != true ] && [ "$DRY_RUN" != true ]; then
    read -p "确认清理以上所有数据？[y/N] " yn
    case "$yn" in
        [yY]*) ;;
        *) echo "已取消"; exit 0 ;;
    esac
    echo ""
fi

# ═══════════════════════════════════════════════
# 1. PostgreSQL — DROP SCHEMA
# ═══════════════════════════════════════════════
echo "─── 1. PostgreSQL ───"

# 检查容器是否运行
if ! docker ps --format '{{.Names}}' | grep -qx "$PG_CONTAINER"; then
    echo "  ⚠ 容器 $PG_CONTAINER 未运行，跳过 PostgreSQL 清理"
else
    SCHEMAS=$(pg_exec "SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ('public','information_schema','pg_catalog','pg_toast') AND schema_name !~ '^pg_' ORDER BY schema_name;" || echo "")
    if [ -z "$SCHEMAS" ]; then
        echo "  无入库数据集 schema"
    else
        echo "  将删除以下 schema:"
        while IFS= read -r s; do
            [ -z "$s" ] && continue
            echo "    - $s"
        done <<< "$SCHEMAS"
        echo ""
        while IFS= read -r s; do
            [ -z "$s" ] && continue
            run_cmd "docker exec '$PG_CONTAINER' psql -U '$PGUSER' -d '$PGDATABASE' -c 'DROP SCHEMA IF EXISTS \"$s\" CASCADE;'"
        done <<< "$SCHEMAS"
        echo "  ✓ PostgreSQL schemas 已清理"
    fi
fi
echo ""

# ═══════════════════════════════════════════════
# 2. MinIO — 清空 bucket
# ═══════════════════════════════════════════════
echo "─── 2. MinIO ───"

if ! docker ps --format '{{.Names}}' | grep -qx "$MINIO_CONTAINER"; then
    echo "  ⚠ 容器 $MINIO_CONTAINER 未运行，跳过 MinIO 清理"
else
    # 使用 MinIO 容器自带的 mc 客户端
    MINIO_ALIAS="localminio"
    # 先配置别名
    docker exec "$MINIO_CONTAINER" mc alias set "$MINIO_ALIAS" "http://localhost:9000" "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY" 2>/dev/null || true

    OBJ_COUNT=$(docker exec "$MINIO_CONTAINER" mc ls "${MINIO_ALIAS}/${MINIO_BUCKET}" --recursive 2>/dev/null | wc -l || echo "0")
    if [ "$OBJ_COUNT" -gt 0 ]; then
        echo "  将删除 ${MINIO_BUCKET} 中全部 ${OBJ_COUNT} 个对象"
        run_cmd "docker exec '$MINIO_CONTAINER' mc rm --recursive --force '${MINIO_ALIAS}/${MINIO_BUCKET}'"
        echo "  ✓ MinIO bucket 已清空"
    else
        echo "  MinIO bucket 已为空或无法访问"
    fi
fi
echo ""

# ═══════════════════════════════════════════════
# 3. Redis — FLUSHDB
# ═══════════════════════════════════════════════
echo "─── 3. Redis ───"

if [ "$KEEP_REDIS" = true ]; then
    echo "  --keep-redis: 跳过 Redis 清理"
elif ! docker ps --format '{{.Names}}' | grep -qx "$REDIS_CONTAINER"; then
    echo "  ⚠ 容器 $REDIS_CONTAINER 未运行，跳过 Redis 清理"
else
    run_cmd "docker exec '$REDIS_CONTAINER' redis-cli -n '$REDIS_DB' FLUSHDB"
    echo "  ✓ Redis DB#${REDIS_DB} 已清空"
fi
echo ""

# ═══════════════════════════════════════════════
# 4. data/ — 清理衍生文件
# ═══════════════════════════════════════════════
echo "─── 4. data/ 衍生数据 ───"

if [ "$KEEP_RAW_DATA" = true ]; then
    echo "  --keep-raw-data: 跳过 data/ 清理"
elif [ ! -d "$DATA_DIR" ]; then
    echo "  data/ 目录不存在"
else
    for dataset_dir in "$DATA_DIR"/*/; do
        [ ! -d "$dataset_dir" ] && continue
        ds_name=$(basename "$dataset_dir")
        echo "  数据集: $ds_name"

        # 清理 chunks/ 目录
        if [ -d "${dataset_dir}chunks" ]; then
            run_cmd "sudo rm -rf '${dataset_dir}chunks'"
            echo "    - chunks/"
        fi

        # 清理衍生 JSON/MD 文件（保留原始 Excel）
        for pattern in \
            "assets-index.json" \
            "database_metadata.json" \
            "database_schema.json" \
            "database-spec.md" \
            "load-stats.json" \
            "minio-objects.json" \
            "校验报告"*".log" \
            "校验报告.md" \
            "处理报告.md" \
            "诊断修复报告.log"; do
            for f in "$dataset_dir"$pattern; do
                if [ -f "$f" ]; then
                    run_cmd "sudo rm -f '$f'"
                    echo "    - $(basename "$f")"
                fi
            done
        done

        # 清理空目录
        if [ -d "$dataset_dir" ] && [ -z "$(ls -A "$dataset_dir" 2>/dev/null)" ]; then
            run_cmd "sudo rmdir '$dataset_dir'"
            echo "    (空目录已删除)"
        fi
    done
    echo "  ✓ data/ 衍生数据已清理"
fi
echo ""

# ═══════════════════════════════════════════════
echo "═══════════════════════════════════════════════"
if [ "$DRY_RUN" = true ]; then
    echo "  DRY-RUN 完成。使用 --yes 执行实际清理。"
else
    echo "  ✓ 清理完成"
fi
echo "═══════════════════════════════════════════════"
