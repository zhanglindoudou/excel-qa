from pathlib import Path
import os

# 注意：172.20.0.30 是 my_nginx，不转发 /api；qa-backend 容器实测 IP 为 172.20.0.7。
# 容器重启后 IP 可能再变，跑前用
#   docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' qa-backend
# 核对，或用 EVAL_BASE_URL 环境变量覆盖。
BASE_URL = os.environ.get("EVAL_BASE_URL", "http://172.20.0.7:8000")
EVAL_DIR = Path(__file__).parent / "data"
TASK_TIMEOUT = 300          # 单题/单库轮询超时（秒）
ASK_RETRIES = 1             # 超时重试次数

# 问答路由模式：
#   locked（默认）——每题带 dataset=<dataset_id> 直连目标库，跳过跨库 RAG 检索。
#     消除「每次清库重跑新建 schema → RAG 落库抖动 ±2 题」的噪声，得到可复现、
#     可归因于 SQL 层改动的干净 A/B。做 SQL 语义层优化时用此模式。
#   routed —— 不带 dataset，走完整跨库检索/rerank，测端到端路由质量本身。
ROUTING_MODE = os.environ.get("EVAL_ROUTING", "locked").strip().lower()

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

# 选库清单：Task 2 探查 DuSQL 后选定（2 简单 / 2 中等 JOIN / 1 复杂多表）
SELECTED_DBS: list[str] = [
    "各学校假期",      # 简单：2 表（各省中小学假期/大学假期），96 题，无 JOIN，单表聚合
    "用户出行用车",    # 简单：2 表（滴滴打车出行/共享单车出行），25 题，无 JOIN，单表聚合
    "运动员比赛记录",  # 中等：3 表（篮球运动员/比赛记录/生涯之最），93 题，JOIN
    "企业融资",        # 中等：3 表（企业/企业融资/投资公司），210 题，JOIN
    "中国景点",        # 复杂：11 表（景区/景点/交通站/博物馆等），125 题，多表行列计算
]

# BIRD Mini-Dev 小样本联通验证选库（均 ≤ 4 万行，入库链路压力可控）：
#   superhero   10 表 / 1.06 万行 / 52 题 —— 多表 JOIN 但体量小
#   toxicology   4 表 / 3.7 万行 / 40 题 —— 含 atom/bond 自连接类题目
#   california_schools 3 表 / 3.0 万行 / 30 题 —— 单表过滤+聚合为主
# 大库（financial 108 万行、card_games 80 万行、codebase_community 74 万行）
# 留待后续带截断策略的第二轮，见 docs/superpowers/plans。
SELECTED_BIRD_DBS: list[str] = [
    "superhero",
    "toxicology",
    "california_schools",
]
