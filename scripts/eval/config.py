from pathlib import Path
import os

BASE_URL = os.environ.get("EVAL_BASE_URL", "http://172.20.0.30:8000")
EVAL_DIR = Path(__file__).parent / "data"
TASK_TIMEOUT = 300          # 单题/单库轮询超时（秒）
ASK_RETRIES = 1             # 超时重试次数

# LLM 判定配置（judge 用，与系统同款模型）
LLM_URL = os.environ.get("EVAL_LLM_URL", "https://api.deepseek.com")
LLM_MODEL = os.environ.get("EVAL_LLM_MODEL", "deepseek-v4-flash")

def load_env(path: Path | None = None) -> None:
    """读 .env 到 os.environ（简单 key=value 解析，忽略 # 注释与空行）。"""
    path = path or Path(__file__).parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

load_env()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")

# 选库清单：Task 2 探查 DuSQL 后回填为 5 个库名
SELECTED_DBS: list[str] = []
