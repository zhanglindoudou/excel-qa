# -*- coding: utf-8 -*-
"""上传数据集资产目录到 MinIO，输出对象映射到 minio-objects.json。"""

import argparse
import os
import sys

from minio import Minio

from scripts import common
from scripts.db_utils import minio_params, normalize_dataset_id


def upload(dataset_dir, dataset, bucket, params, client=None):
    """递归上传 dataset_dir 下全部文件到 bucket/<dataset_id>/<相对路径>。返回映射。

    MinIO 对象前缀使用 normalize_dataset_id(dataset)（与 PG schema/向量表/关联
    关系一致），保证检索侧按 dataset_id 定位说明书/Chunk 时可命中同一路径。
    """
    if client is None:
        client = Minio(params["endpoint"], access_key=params["access_key"],
                       secret_key=params["secret_key"], secure=False)
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)

    dataset_id = normalize_dataset_id(dataset)
    mapping = {}
    for root, _dirs, files in os.walk(dataset_dir):
        for fname in sorted(files):
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, dataset_dir).replace(os.sep, "/")
            object_name = f"{dataset_id}/{rel}"
            client.fput_object(bucket, object_name, full)
            mapping[rel] = f"s3://{bucket}/{object_name}"
            print(f"  [上传] {rel}")

    out = {"数据集": dataset, "bucket": bucket, "objects": mapping}
    common.save_json(out, os.path.join(dataset_dir, "minio-objects.json"))
    print(f"上传完成: {len(mapping)} 个对象 → s3://{bucket}/{dataset_id}/")
    return mapping


def main(argv=None):
    ap = argparse.ArgumentParser(description="上传数据集资产到 MinIO")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<数据集名>）")
    ap.add_argument("--bucket", default="excel-assets")
    ap.add_argument("--endpoint")
    ap.add_argument("--access-key")
    ap.add_argument("--secret-key")
    args = ap.parse_args(argv)
    assets_dir = args.assets_dir or os.path.join("data", "knowledge-assets", args.dataset)
    if not os.path.isdir(assets_dir):
        print(f"错误: 资产目录不存在: {assets_dir}", file=sys.stderr)
        return 1
    try:
        upload(assets_dir, args.dataset, args.bucket, minio_params(args))
    except Exception as exc:  # 连接/上传失败 → 非零退出
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
