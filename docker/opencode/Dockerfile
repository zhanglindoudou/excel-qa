# docker/opencode/Dockerfile
FROM node:20-slim
RUN npm install -g opencode-ai --registry=https://registry.npmmirror.com
WORKDIR /work
COPY audit.sh /app/audit.sh
RUN chmod +x /app/audit.sh

# opencode serve: 常驻 HTTP API，供后端通过内网调用
# 健康检查: GET /global/health
# 发送任务: POST /session → POST /session/:id/message
# 安全: 设置 OPENCODE_SERVER_PASSWORD 环境变量以启用 HTTP Basic Auth
# OpenAPI 文档: GET /doc
EXPOSE 4096

ENV OPENCODE_SERVER_PASSWORD=""
CMD ["opencode", "serve", "--hostname", "0.0.0.0", "--port", "4096"]
