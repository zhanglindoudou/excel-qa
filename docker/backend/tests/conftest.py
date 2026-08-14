# docker/backend/tests/conftest.py
"""测试级 fixture：隔离测试用 Redis，避免污染生产数据。

后端任务（入库/问答）在 daemon 线程中执行，测试进程退出时会杀死在途线程，
留下永远 running 的僵尸任务记录。若测试直接使用生产 Redis（db 1），
僵尸记录会出现在生产 UI 中且无法删除。这里统一改用 db 15 并在会话
开始/结束时清空，保证测试自包含、可重复。
"""
import os

import pytest
import redis

# 支持环境变量覆盖（容器内无 localhost Redis 时指向 my_redis）
TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


@pytest.fixture(scope="session", autouse=True)
def clean_test_redis():
    r = redis.Redis.from_url(TEST_REDIS_URL)
    r.flushdb()
    yield
    r.flushdb()
