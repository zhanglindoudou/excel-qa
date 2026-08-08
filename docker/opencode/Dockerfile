# docker/opencode/Dockerfile（占位，Task 9 完善）
FROM node:20-slim
RUN npm install -g opencode-ai
WORKDIR /app
CMD ["opencode", "serve", "--hostname", "0.0.0.0", "--port", "8000"]
