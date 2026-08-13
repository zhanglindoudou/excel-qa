# docker/backend/app/config.py
import os

from pydantic import BaseModel, Field


def _env_bool(name: str, default: bool = True) -> bool:
    """读取布尔型环境变量。空串视为未配置，返回 default。"""
    v = os.getenv(name, "").strip().lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


class Settings(BaseModel):
    """应用配置（环境变量注入，pydantic 自动类型校验与转换）。

    优先级：环境变量 > config.json > 内置默认值
    空串视为未配置，自动 fallback。
    """

    model_config = {"extra": "ignore"}

    # ── 路径 ──
    work_dir: str = Field(default="/work", description="工作目录（中间产物）")
    assets_dir: str = Field(default="/assets", description="知识资产输出目录")
    skill_old: str = Field(default="/skills/excel-smart-qa", description="主 Skill 根目录")
    skill_search: str = Field(default="/skills/excel-smart-qa-search", description="检索 Skill 根目录")

    # ── PostgreSQL ──
    pg_host: str = Field(default="localhost", description="PostgreSQL 主机")
    pg_port: str = Field(default="5432", description="PostgreSQL 端口")
    pg_user: str = Field(default="postgres", description="PostgreSQL 用户")
    pg_password: str = Field(default="", description="PostgreSQL 密码")
    pg_database: str = Field(default="excel_qa", description="PostgreSQL 数据库")
    pg_maintenance_db: str = Field(default="postgres", description="PostgreSQL 维护库")

    # ── Redis ──
    redis_url: str = Field(default="redis://localhost:6379/1", description="Redis 连接 URL")

    # ── MinIO ──
    minio_endpoint: str = Field(default="localhost:9000", description="MinIO 服务地址")
    minio_access_key: str = Field(default="", description="MinIO Access Key")
    minio_secret_key: str = Field(default="", description="MinIO Secret Key")
    minio_bucket: str = Field(default="excel-assets", description="MinIO Bucket")

    # ── LLM ──
    llm_url: str = Field(default="https://api.deepseek.com", description="LLM API 地址")
    llm_model: str = Field(default="deepseek-chat", description="LLM 模型名")
    llm_api_key: str = Field(default="", description="LLM API Key（Bearer 认证）")
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0, description="LLM 温度参数")
    llm_max_tokens: int = Field(default=16000, ge=1, description="LLM 最大输出 token 数")
    llm_timeout: int = Field(default=180, ge=1, description="LLM 请求超时秒数")
    llm_no_think: bool = Field(default=True, description="关闭 LLM thinking 模式（省 token）")

    # ── Embedding ──
    embed_url: str = Field(default="http://llama_embed:8006", description="Embedding 服务地址")
    embed_model: str = Field(default="Qwen3-Embedding-0.6B-Q8_0", description="Embedding 模型名")
    embed_dim: int = Field(default=1024, ge=1, description="向量维度")

    # ── Rerank ──
    rerank_url: str = Field(default="http://llama-router:8081", description="Rerank 服务地址")
    rerank_model: str = Field(default="bge-reranker-v2-m3-q8_0", description="Rerank 模型名")
    rerank_top_k: int = Field(default=1, ge=1, description="Rerank 返回 top-k")

    # ── 日志 ──
    log_level: str = Field(default="info", description="日志级别: debug/info/warning/error")

    # ── OpenCode 兜底诊断 ──
    opencode_url: str = Field(default="http://qa-opencode:4096", description="OpenCode serve 地址")
    opencode_server_password: str = Field(default="", description="OpenCode 服务密码")

    # ── 修正循环 ──
    fix_max_rounds: int = Field(default=3, ge=1, le=10, description="校验修正最大轮次")

    # ── SQL 查询 ──
    max_query_rows: int = Field(default=500, ge=1, description="SQL 查询最大返回行数")

    # ── 任务清扫 ──
    task_stale_seconds: int = Field(default=1800, ge=60,
                                    description="running/pending 任务超过该时长无更新视为僵尸，标记失败")

    # ── LLM 重试 ──
    retry_llm_model: str = Field(default="", description="空结果重试使用的模型名（默认同 LLM_MODEL）")

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量构建 Settings。空串视为未配置，使用 Field default。"""
        def _str(name: str, default: str) -> str:
            v = os.getenv(name, "").strip()
            return v if v else default

        def _int(name: str, default: int) -> int:
            v = os.getenv(name, "").strip()
            return int(v) if v else default

        def _float(name: str, default: float) -> float:
            v = os.getenv(name, "").strip()
            return float(v) if v else default

        return cls(
            # 路径
            work_dir=_str("WORK_DIR", "/work"),
            assets_dir=_str("ASSETS_DIR", "/assets"),
            skill_old=_str("SKILL_OLD", "/skills/excel-smart-qa"),
            skill_search=_str("SKILL_SEARCH", "/skills/excel-smart-qa-search"),
            # PostgreSQL
            pg_host=_str("PGHOST", "localhost"),
            pg_port=_str("PGPORT", "5432"),
            pg_user=_str("PGUSER", "postgres"),
            pg_password=_str("PGPASSWORD", ""),
            pg_database=_str("PGDATABASE", "excel_qa"),
            pg_maintenance_db=_str("PGMAINTENANCE_DB", "postgres"),
            # Redis
            redis_url=_str("REDIS_URL", "redis://localhost:6379/1"),
            # MinIO
            minio_endpoint=_str("MINIO_ENDPOINT", "localhost:9000"),
            minio_access_key=_str("MINIO_ACCESS_KEY", ""),
            minio_secret_key=_str("MINIO_SECRET_KEY", ""),
            minio_bucket=_str("MINIO_BUCKET", "excel-assets"),
            # LLM
            llm_url=_str("LLM_URL", "https://api.deepseek.com"),
            llm_model=_str("LLM_MODEL", "deepseek-chat"),
            llm_api_key=_str("LLM_API_KEY", ""),
            llm_temperature=_float("LLM_TEMPERATURE", 0.2),
            llm_max_tokens=_int("LLM_MAX_TOKENS", 16000),
            llm_timeout=_int("LLM_TIMEOUT", 180),
            llm_no_think=_env_bool("LLM_NO_THINK", True),
            # Embedding
            embed_url=_str("EMBED_URL", "http://llama_embed:8006"),
            embed_model=_str("EMBED_MODEL", "Qwen3-Embedding-0.6B-Q8_0"),
            embed_dim=_int("EMBED_DIM", 1024),
            # Rerank
            rerank_url=_str("RERANK_URL", "http://llama-router:8081"),
            rerank_model=_str("RERANK_MODEL", "bge-reranker-v2-m3-q8_0"),
            rerank_top_k=_int("RERANK_TOP_K", 1),
            # 日志
            log_level=_str("LOG_LEVEL", "info").lower(),
            # OpenCode
            opencode_url=_str("OPENCODE_URL", "http://qa-opencode:4096"),
            opencode_server_password=_str("OPENCODE_SERVER_PASSWORD", ""),
            # 修正循环
            fix_max_rounds=_int("FIX_MAX_ROUNDS", 3),
            # SQL
            max_query_rows=_int("MAX_QUERY_ROWS", 500),
            # 任务清扫
            task_stale_seconds=_int("TASK_STALE_SECONDS", 1800),
            # LLM 重试
            retry_llm_model=_str("LLM_RETRY_MODEL", ""),
        )


settings = Settings.from_env()
