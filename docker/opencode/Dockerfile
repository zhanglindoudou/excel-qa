# docker/opencode/Dockerfile
FROM node:20-slim
RUN npm install -g opencode-ai --registry=https://registry.npmmirror.com
WORKDIR /app
COPY audit.sh /app/audit.sh
RUN chmod +x /app/audit.sh
# 审核：入库完成后调用，参数 = dataset 名
CMD ["/bin/sh", "/app/audit.sh"]
