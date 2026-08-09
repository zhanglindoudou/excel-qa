# docker/backend/app/config.py
import os

class Settings:
    work_dir: str = os.getenv("WORK_DIR", "/work")
    assets_dir: str = os.getenv("ASSETS_DIR", "/assets")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/1")
    skill_old: str = os.getenv("SKILL_OLD", "/skills/excel-smart-qa")
    skill_search: str = os.getenv("SKILL_SEARCH", "/skills/excel-smart-qa-search")
    llm_url: str = os.getenv("LLM_URL", "https://api.deepseek.com")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-chat")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    embed_url: str = os.getenv("EMBED_URL", "http://flm-embed:8006")
    embed_model: str = os.getenv("EMBED_MODEL", "embed-gemma:300m")
    log_level: str = os.getenv("LOG_LEVEL", "info").strip().lower()

settings = Settings()
