#!/bin/bash
# docker/build.sh — 智能问数系统本地镜像构建脚本
# 用法: cd docker && bash build.sh
# 构建完成后: docker compose up -d
set -e
cd "$(dirname "$0")"

echo "=== 构建 qa-backend ==="
docker build -t qa-backend:latest ./backend

echo "=== 构建 qa-frontend ==="
docker build -t qa-frontend:latest ./frontend

echo "=== 构建 qa-opencode ==="
docker build -t qa-opencode:latest ./opencode

echo ""
echo "✓ 所有镜像构建完成"
echo "  启动: docker compose up -d"
echo "  停止: docker compose down"
