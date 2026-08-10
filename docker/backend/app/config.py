# docker/backend/app/config.py
import os

from pydantic import BaseModel, Field


class Settings(BaseModel):
    """应用配置（环境变量注入，pydantic 自动类型校验与转换）。"""

    model_config = {"extra": "ignore"}

    work_dir: str = Field(default="/work", description="工作目录（中间产物）")
    assets_dir: str = Field(default="/assets", description="知识资产输出目录")
    redis_url: str = Field(default="redis://localhost:6379/1", description="Redis 连接 URL")
    skill_old: str = Field(default="/skills/excel-smart-qa", description="主 Skill 根目录")
    skill_search: str = Field(default="/skills/excel-smart-qa-search", description="检索 Skill 根目录")

    # LLM
    llm_url: str = Field(default="https://api.deepseek.com", description="LLM API 地址")
    llm_model: str = Field(default="deepseek-chat", description="LLM 模型名")
    llm_api_key: str = Field(default="", description="LLM API Key（Bearer 认证）")
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0, description="LLM 温度参数")

    # Embedding
    embed_url: str = Field(default="http://llama_embed:8006", description="Embedding 服务地址")
    embed_model: str = Field(default="Qwen3-Embedding-0.6B-Q8_0", description="Embedding 模型名")
    embed_dim: int = Field(default=1024, ge=1, description="向量维度")

    # 日志
    log_level: str = Field(default="info", description="日志级别: debug/info/warning/error")

    # OpenCode 兜底诊断
    opencode_url: str = Field(default="http://qa-opencode:4096", description="OpenCode serve 地址")

    # 修正循环（ingest_service）
    fix_max_rounds: int = Field(default=3, ge=1, le=10, description="校验修正最大轮次")

    # SQL 查询
    max_query_rows: int = Field(default=500, ge=1, description="SQL 查询最大返回行数")

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量构建 Settings（兼容旧 os.getenv 调用方式）。"""
        return cls(
            work_dir=os.getenv("WORK_DIR", "/work"),
            assets_dir=os.getenv("ASSETS_DIR", "/assets"),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/1"),
            skill_old=os.getenv("SKILL_OLD", "/skills/excel-smart-qa"),
            skill_search=os.getenv("SKILL_SEARCH", "/skills/excel-smart-qa-search"),
            llm_url=os.getenv("LLM_URL", "https://api.deepseek.com"),
            llm_model=os.getenv("LLM_MODEL", "deepseek-chat"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.2")),
            embed_url=os.getenv("EMBED_URL", "http://llama_embed:8006"),
            embed_model=os.getenv("EMBED_MODEL", "Qwen3-Embedding-0.6B-Q8_0"),
            embed_dim=int(os.getenv("EMBED_DIM", "1024")),
            log_level=os.getenv("LOG_LEVEL", "info").strip().lower(),
            opencode_url=os.getenv("OPENCODE_URL", "http://qa-opencode:4096"),
            fix_max_rounds=int(os.getenv("FIX_MAX_ROUNDS", "3")),
            max_query_rows=int(os.getenv("MAX_QUERY_ROWS", "500")),
        )


settings = Settings.from_env()
