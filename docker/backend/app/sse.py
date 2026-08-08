# docker/backend/app/sse.py
import asyncio
import json


async def sse_stream(get_state, *, interval: float = 0.5, timeout: float = 600):
    """轮询 get_state()（可调用或 dict），stage 变化时 yield SSE 事件。"""
    last = None
    waited = 0.0
    while waited < timeout:
        state = get_state() if callable(get_state) else get_state
        if state is None:
            yield "event: error\ndata: {\"message\":\"not found\"}\n\n"
            return
        stage = state.get("stage")
        if stage != last:
            last = stage
            payload = json.dumps({"stage": stage,
                                  "error": state.get("error"),
                                  "meta": state.get("meta", {})}, ensure_ascii=False)
            yield f"event: stage\ndata: {payload}\n\n"
        if stage in ("done", "failed"):
            final = json.dumps(state, ensure_ascii=False)
            yield f"event: done\ndata: {final}\n\n"
            return
        await asyncio.sleep(interval)
        waited += interval
