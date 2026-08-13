# docker/backend/tests/test_ingest_events_api.py
"""SSE 端点 /api/ingest/events 回归测试（task 事件 + task_id/stage 正确）。

结构说明（为什么不用标准 TestClient / httpx ASGITransport）：

1. 原实现（fastapi TestClient + 独立线程读无限流）会挂起：
   TestClient 退出时 anyio portal 等待 SSE 生成器任务，而生成器阻塞在
   pubsub 读取上，pytest 永不退出。
2. httpx 0.27 的 ASGITransport 也不可行：它把整个响应体缓冲进内存后才返回
   （handle_async_request 里 await app(...) 直到响应结束），对无限 SSE 流
   client.stream() 永不返回，wait_for 只会超时失败。
3. 因此改为「真实 uvicorn 子进程 + daemon 线程 + 真实网络 httpx 流」：
   - daemon 线程不阻塞进程退出，流关闭/断开即干净退出；
   - 事件未到走超时失败而非挂起；
   - 子进程 teardown 用 SIGTERM + --timeout-graceful-shutdown 2 兜底
     （uvicorn 对已断开 SSE 连接不会主动取消生成器任务，靠 graceful 超时强制退出）。
"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time

import httpx

from app.task_store import TaskStore

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYLIB = os.path.join(PROJECT_ROOT, ".pylib")
REDIS_URL = "redis://localhost:6379/15"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [PYLIB, PROJECT_ROOT] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    # 显式固定测试用 Redis（DB 1），防止宿主环境变量干扰连错库
    env["REDIS_URL"] = REDIS_URL
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning",
         "--timeout-graceful-shutdown", "2"],
        cwd=PROJECT_ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _wait_health(port: int, timeout: float = 20) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"uvicorn 子进程 (port={port}) 未在 {timeout}s 内就绪")


def _wait_until(pred, timeout: float, step: float = 0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(step)
    return None


def _summarize(got: dict) -> str:
    parts = {k: v for k, v in got.items() if k != "events"}
    parts["events"] = [e.get("stage") for e in got.get("events", [])]
    return json.dumps(parts, ensure_ascii=False)


def test_events_stream_pushes_task_event():
    port = _free_port()
    proc = _start_server(port)
    store = TaskStore(REDIS_URL)
    got: dict = {}
    try:
        _wait_health(port)

        # daemon 线程读无限 SSE 流：线程退出不阻塞 pytest，流关闭即干净退出
        def reader():
            async def _read():
                async with httpx.AsyncClient(timeout=None) as client:
                    async with client.stream(
                        "GET", f"http://127.0.0.1:{port}/api/ingest/events"
                    ) as resp:
                        got["status"] = resp.status_code
                        buf = b""

                        async def consume():
                            nonlocal buf
                            async for chunk in resp.aiter_bytes():
                                got["bytes"] = True  # 首个 body 字节 => 服务端已完成 pubsub 订阅
                                buf += chunk
                                while b"\n\n" in buf:
                                    evt, buf = buf.split(b"\n\n", 1)
                                    lines = evt.split(b"\n")
                                    for i, line in enumerate(lines):
                                        if line.startswith(b"event: task"):
                                            data = next(
                                                (l2[6:] for l2 in lines[i + 1:]
                                                 if l2.startswith(b"data: ")),
                                                None,
                                            )
                                            if data:
                                                got.setdefault("events", []).append(
                                                    json.loads(data)
                                                )

                        try:
                            await asyncio.wait_for(consume(), timeout=30)
                        except asyncio.TimeoutError:
                            got["reader_timeout"] = True

            try:
                asyncio.run(_read())
            except Exception as exc:
                got["reader_error"] = f"{type(exc).__name__}: {exc}"

        threading.Thread(target=reader, daemon=True, name="sse-reader").start()

        # 等流建立 + 服务端 pubsub 订阅完成，再发布任务事件（避免无订阅者丢消息的竞态）
        assert _wait_until(
            lambda: got.get("bytes") or got.get("reader_error"), timeout=15
        ), f"SSE 流未建立: {_summarize(got)}"

        tid = store.create("ingest", dataset="sse-demo")
        store.update(tid, stage="parsing")

        rec = _wait_until(
            lambda: next(
                (e for e in got.get("events", [])
                 if e.get("task_id") == tid and e.get("stage") == "parsing"),
                None,
            ),
            timeout=15,
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    assert got.get("status") == 200, f"SSE 状态码异常: {_summarize(got)}"
    assert rec, f"未收到匹配的 task 事件 (tid={tid}): {_summarize(got)}"
    assert rec["task_id"] == tid
    assert rec["stage"] == "parsing"
