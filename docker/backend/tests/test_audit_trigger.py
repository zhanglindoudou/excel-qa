# docker/backend/tests/test_audit_trigger.py
from unittest import mock
from app.ingest_service import _trigger_audit


def test_trigger_audit_swallows_errors():
    with mock.patch("subprocess.Popen", side_effect=Exception("no docker")):
        _trigger_audit("demo")  # 不应抛异常
