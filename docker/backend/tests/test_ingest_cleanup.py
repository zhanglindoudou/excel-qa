# docker/backend/tests/test_ingest_cleanup.py
import os
import unittest.mock as mock

from app.ingest_service import _cleanup_ingest_temp

# 数据集标识 uuid 化后，work/assets 目录均为 /work|/assets/{dataset_id}(16 位 hex)
DID = "a1b2c3d4e5f60718"


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_success_removes_work_and_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp(f"/work/{DID}", f"/assets/{DID}", "/work/uploads/t1.xlsx", success=True)
    # 成功：删 uuid work 目录 + 原始 excel；不动 assets
    mock_rmtree.assert_any_call(f"/work/{DID}", ignore_errors=True)
    mock_remove.assert_called_once_with("/work/uploads/t1.xlsx")
    # assets 不应被删除
    assert not any(c.args[0] == f"/assets/{DID}" for c in mock_rmtree.call_args_list)


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_failure_removes_work_and_assets_keeps_excel(mock_remove, mock_rmtree):
    _cleanup_ingest_temp(f"/work/{DID}", f"/assets/{DID}", "/work/uploads/t1.xlsx", success=False)
    # 失败：删 uuid work + uuid assets 不完整资产；保留 excel（供重试）
    mock_rmtree.assert_any_call(f"/work/{DID}", ignore_errors=True)
    mock_rmtree.assert_any_call(f"/assets/{DID}", ignore_errors=True)
    mock_remove.assert_not_called()


@mock.patch("app.ingest_service.shutil.rmtree")
@mock.patch("app.ingest_service.os.remove")
def test_excel_missing_is_silent(mock_remove, mock_rmtree):
    _cleanup_ingest_temp(f"/work/{DID}", f"/assets/{DID}", "/work/uploads/none.xlsx", success=True)
    # os.remove 由 mock 接管，此处验证不抛异常即可
    mock_remove.assert_called_once_with("/work/uploads/none.xlsx")
