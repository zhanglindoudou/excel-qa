# docker/backend/app/config.py
import os

class Settings:
    work_dir: str = os.getenv("WORK_DIR", "/work")
    assets_dir: str = os.getenv("ASSETS_DIR", "/assets")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/1")
    skill_old: str = os.getenv("SKILL_OLD", "/skills/excel-smart-qa")
    skill_search: str = os.getenv("SKILL_SEARCH", "/skills/excel-smart-qa-search")
    llm_url: str = os.getenv("LLM_URL", "http://llama-router:8081")
    llm_model: str = os.getenv("LLM_MODEL", "Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive-Q4_K_M")
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0.2"))

settings = Settings()
