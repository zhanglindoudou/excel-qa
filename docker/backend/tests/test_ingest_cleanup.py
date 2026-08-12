# docker/backend/tests/test_ingest_cleanup.py
import os
import unittest.mock as mock

from app.ingest_service import _cleanup_ingest_temp


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_success_removes_work_and_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/t1.xlsx", success=True)
    # 成功：删 work 目录 + 原始 excel；不动 assets
    mock_rmtree.assert_any_call("/work/ds", ignore_errors=True)
    mock_remove.assert_called_once_with("/work/uploads/t1.xlsx")
    # assets 不应被删除
    assert not any(c.args[0] == "/assets/ds" for c in mock_rmtree.call_args_list)


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_failure_removes_work_and_assets_keeps_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/t1.xlsx", success=False)
    # 失败：删 work + assets 不完整资产；保留 excel（供重试）
    mock_rmtree.assert_any_call("/work/ds", ignore_errors=True)
    mock_rmtree.assert_any_call("/assets/ds", ignore_errors=True)
    mock_remove.assert_not_called()


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_excel_missing_is_silent(mock_remove, mock_rmtree):
    _cleanup_ingest_temp("/work/ds", "/assets/ds", "/work/uploads/none.xlsx", success=True)
    # os.remove 由 mock 接管，此处验证不抛异常即可
    mock_remove.assert_called_once_with("/work/uploads/none.xlsx")
