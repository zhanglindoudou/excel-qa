import os

from scripts.eval import config

def test_constants():
    assert config.BASE_URL.startswith("http://")
    assert config.TASK_TIMEOUT == 300
    assert config.LLM_MODEL == "deepseek-v4-flash"

def test_load_env(tmp_path):
    os.environ.pop("LLM_API_KEY", None)  # 清掉真实 .env 已加载的 key，保证断言确定
    (tmp_path / ".env").write_text("LLM_API_KEY=abc123\n# comment\n\nEMPTY=\n")
    config.load_env(tmp_path / ".env")
    assert os.environ.get("LLM_API_KEY") == "abc123"
