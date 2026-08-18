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


class _ErrResp(FakeResp):
    """HTTP 错误响应：raise_for_status 抛 requests.HTTPError（response 为自身）。"""
    def __init__(self, status, payload):
        super().__init__(status, payload)
        self.status_code = status

    def raise_for_status(self):
        import requests
        e = requests.HTTPError(f"{self.status_code} error", response=self)
        raise e


def test_ingest_upload_dedup_409(monkeypatch, tmp_path):
    """服务端 409（相同文件已存在）→ 视为已入库，返回既有 dataset_id。"""
    calls = {}
    excel = tmp_path / "各学校假期.xlsx"
    excel.write_bytes(b"xlsx-bytes")

    def fake_post(url, timeout=0, files=None, data=None):
        calls["posted"] = True
        # 与真实服务一致：FastAPI HTTPException 载荷包在 detail 下
        return _ErrResp(409, {"detail": {
            "message": "相同文件已存在（文件名与内容均相同），无需重复上传",
            "existing": {"dataset_name": "各学校假期",
                         "dataset_id": "18bc73c33c9741e2",
                         "source_file": "各学校假期.xlsx"}}})

    monkeypatch.setattr(api_client.requests, "post", fake_post)
    ok, info = api_client.ingest_upload(excel, "各学校假期", timeout=900)
    assert ok
    assert info["dedup"] is True
    assert info["dataset_id"] == "18bc73c33c9741e2"
    assert calls["posted"]


def test_ask_question_pins_dataset(monkeypatch):
    """指定 dataset 时 POST body 携带 dataset（uuid），系统直连该数据集。"""
    sent = {}

    def fake_post(url, timeout=0, json=None):
        sent.update(json or {})
        return FakeResp(200, {"task_id": "t1"})

    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "done",
                              "artifacts": {"answer": "1"}, "meta": {}})

    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ask_question("假期有几天", dataset="18bc73c33c9741e2")
    assert ok
    assert sent == {"query": "假期有几天", "dataset": "18bc73c33c9741e2"}


def test_wait_task_returns_on_success(monkeypatch):
    """status='success'（系统真实终态）→ wait_task 立即返回，不轮询不超时。"""
    calls = {"n": 0}

    def fake_get(url, timeout=0):
        calls["n"] += 1
        return FakeResp(200, {"task_id": "t1", "status": "success",
                              "stage": "done", "meta": {}})

    monkeypatch.setattr(api_client.requests, "get", fake_get)
    info = api_client.wait_task("t1", "ask", timeout=300)
    assert info["status"] == "success"
    assert calls["n"] == 1  # 首查即终态，不轮询


def test_ask_question_success_status(monkeypatch):
    """终态 status='success'（而非 'done'）→ ask 判定 ok=True。"""
    def fake_post(url, timeout=0, json=None):
        return FakeResp(200, {"task_id": "t1"})

    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "success",
                              "stage": "done", "artifacts": {"answer": "300"},
                              "meta": {}})

    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ask_question("总和是多少")
    assert ok and info["artifacts"]["answer"] == "300"
    assert info["status"] == "success"


def test_ingest_upload_success_status(monkeypatch, tmp_path):
    """终态 status='success' → ingest 判定 ok=True。"""
    excel = tmp_path / "各学校假期.xlsx"
    excel.write_bytes(b"xlsx-bytes")

    def fake_post(url, timeout=0, files=None, data=None):
        return FakeResp(200, {"task_id": "t1"})

    def fake_get(url, timeout=0):
        return FakeResp(200, {"task_id": "t1", "status": "success",
                              "stage": "done", "dataset_id": "18bc73c33c9741e2",
                              "meta": {"fix_rounds": 0}})

    monkeypatch.setattr(api_client.requests, "post", fake_post)
    monkeypatch.setattr(api_client.requests, "get", fake_get)
    ok, info = api_client.ingest_upload(excel, "各学校假期", timeout=1800)
    assert ok
    assert info["dataset_id"] == "18bc73c33c9741e2"
