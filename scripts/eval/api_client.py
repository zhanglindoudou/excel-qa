import time
from pathlib import Path
import requests
from scripts.eval import config

# 系统终态字段值实测：成功 = status "success"（stage "done"），失败 = "error"/"failed"
TERMINAL = {"success", "done", "error", "failed"}

def _ok(info: dict) -> bool:
    """终态任务是否成功（兼容 success 与历史 done 两种取值）。"""
    return info.get("status") in ("success", "done")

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

def ingest_upload(excel_path: Path, dataset_name: str,
                  timeout: int = config.TASK_TIMEOUT) -> tuple[bool, dict]:
    """上传入库，轮询到终态。

    返回 (True, info)：info 为任务记录（含 dataset_id/meta），
    或服务端命中"相同文件已存在"(409) 时返回 (True, {"status": "done",
    "dedup": True, "dataset_id": 已存在数据集, ...}) —— 文件内容一致视为已入库。
    """
    try:
        with excel_path.open("rb") as f:
            r = requests.post(f"{config.BASE_URL}/api/ingest", timeout=60,
                              files={"file": (excel_path.name, f)},
                              data={"dataset": dataset_name})
            r.raise_for_status()
            tid = r.json()["task_id"]
        info = wait_task(tid, "ingest", timeout=timeout)
        return _ok(info), info
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 409:
            try:
                body = e.response.json()
                # FastAPI 将 HTTPException 载荷包在 detail 下
                existing = (body.get("existing")
                            or (body.get("detail") or {}).get("existing")
                            or {})
                if existing.get("dataset_id"):
                    return True, {"status": "done", "dedup": True,
                                  "dataset_id": existing["dataset_id"],
                                  "dataset_name": existing.get("dataset_name",
                                                               dataset_name),
                                  "source_file": existing.get("source_file")}
            except Exception:
                pass
        return False, {"error": str(e)}
    except Exception as e:
        return False, {"error": str(e)}

def ask_question(query: str, dataset: str | None = None) -> tuple[bool, dict]:
    """发起问答。dataset 为入库返回的 dataset_id（uuid），指定时系统直连该
    数据集检索（跳过 RAG 跨数据集路由，杜绝串扰）；省略则走自动路由。"""
    body = {"query": query}
    if dataset:
        body["dataset"] = dataset
    last = {}
    for _ in range(config.ASK_RETRIES + 1):
        try:
            tid = _post(f"{config.BASE_URL}/api/ask", json=body)["task_id"]
            last = wait_task(tid, "ask")
            return _ok(last), last
        except (TimeoutError, requests.RequestException) as e:
            last = {"error": str(e)}
    return False, last
