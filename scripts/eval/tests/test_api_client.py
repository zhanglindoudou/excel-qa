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
    assert calls["n"] == 1  # 成功路径不重试

def test_ask_question_retry(monkeypatch):
    calls = {"post": 0, "wait": 0}
    def fake_post(url, timeout=0, json=None):
        calls["post"] += 1
        return FakeResp(200, {"task_id": f"t{calls['post']}"})
    def fake_wait(task_id, kind, timeout=0):
        calls["wait"] += 1
        if calls["wait"] == 1:
            raise TimeoutError("ask task t1 timeout")
        return {"task_id": task_id, "status": "done",
                "artifacts": {"answer": "ok"}, "meta": {}}
    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client, "wait_task", fake_wait)
    ok, info = api_client.ask_question("再问一次")
    assert ok and info["artifacts"]["answer"] == "ok"
    assert calls["post"] == 2 and calls["wait"] == 2  # 第一次超时后重试提交

def test_ask_question_terminal_error(monkeypatch):
    def fake_post(url, timeout=0, json=None):
        return FakeResp(200, {"task_id": "t1"})
    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "error",
                              "error": "sql 生成失败", "meta": {}})
    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ask_question("会报错的问题")
    assert not ok and info["status"] == "error"  # 终态 error/failed 不算成功
