import time
from pathlib import Path
import requests
from scripts.eval import config

TERMINAL = {"done", "error", "failed"}

def _get(url: str, **kw) -> dict:
    r = requests.get(url, timeout=10, **kw)
    r.raise_for_status()
    return r.json()

def _post(url: str, **kw) -> dict:
    r = requests.post(url, timeout=30, **kw)
    r.raise_for_status()
    return r.json()

def health() -> bool:
    try:
        return _get(f"{config.BASE_URL}/api/health").get("status") == "ok"
    except Exception:
        return False

def wait_task(task_id: str, kind: str, timeout: int = config.TASK_TIMEOUT) -> dict:
    """轮询 GET /api/{kind}/{task_id}，终态返回任务记录，超时抛 TimeoutError。"""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        info = _get(f"{config.BASE_URL}/api/{kind}/{task_id}")
        if info.get("status") in TERMINAL:
            return info
        time.sleep(3)
    raise TimeoutError(f"{kind} task {task_id} timeout after {timeout}s")

def ingest_upload(excel_path: Path, dataset_name: str) -> tuple[bool, dict]:
    try:
        with excel_path.open("rb") as f:
            r = requests.post(f"{config.BASE_URL}/api/ingest", timeout=60,
                              files={"file": (excel_path.name, f)},
                              data={"dataset": dataset_name})
            r.raise_for_status()
            tid = r.json()["task_id"]
        info = wait_task(tid, "ingest")
        return info.get("status") == "done", info
    except Exception as e:
        return False, {"error": str(e)}

def ask_question(query: str) -> tuple[bool, dict]:
    last = {}
    for _ in range(config.ASK_RETRIES + 1):
        try:
            tid = _post(f"{config.BASE_URL}/api/ask", json={"query": query})["task_id"]
            last = wait_task(tid, "ask")
            return last.get("status") == "done", last
        except (TimeoutError, requests.RequestException) as e:
            last = {"error": str(e)}
    return False, last
