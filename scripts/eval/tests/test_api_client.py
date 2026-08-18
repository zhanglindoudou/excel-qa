from scripts.eval import api_client

class FakeResp:
    def __init__(self, status, payload): self.status_code = status; self._payload = payload
    def json(self): return self._payload
    def raise_for_status(self): pass

def test_wait_task_timeout(monkeypatch):
    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "x", "status": "running"})
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    try:
        api_client.wait_task("x", "ask", timeout=6)   # 3s 间隔 ×2 次后超时
        assert False, "should timeout"
    except TimeoutError:
        pass

def test_ask_question_success(monkeypatch):
    calls = {"n": 0}
    def fake_post(url, timeout=0, json=None):
        calls["n"] += 1
        return FakeResp(200, {"task_id": "t1"})
    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "done",
                              "artifacts": {"answer": "300"}, "meta": {}})
    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ask_question("总和是多少")
    assert ok and info["artifacts"]["answer"] == "300"
