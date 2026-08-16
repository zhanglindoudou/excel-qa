# -*- coding: utf-8 -*-
"""落地入口：串行执行 入库→上传→关联关系保存，任一失败非零退出。

用法：
  python -m scripts.materialize --dataset <uuid> --excel <xlsx> [--dataset-name <中文名>]
      [--only load|upload|relations] [连接参数...]

--dataset 为数据集内部标识（uuid），schema/MinIO 前缀/asset 记录全部直接用它
（不 normalize）；--dataset-name 为中文展示名，仅用于展示字段。
"""

import argparse
import os
import sys

from scripts import common, db_utils, load_to_db, save_relationships, upload_assets


def materialize(dataset, excel, assets_dir, bucket, pg_params, minio_params, only,
                dataset_name=None):
    """串行执行所选步骤。only=None 表示全部。返回进程退出码。

    dataset: 数据集内部标识（uuid），原样透传给 load/upload/relations（不 normalize）。
    dataset_name: 中文展示名，透传给 load（load-stats 展示）与 relations（asset_datasets）。
    """
    steps = ["load", "upload", "relations"] if only is None else only
    schema_path = os.path.join(assets_dir, "database_schema.json")
    try:
        if "load" in steps:
            print("=== 步骤 1/3：PostgreSQL 入库 ===")
            load_to_db.load_postgres(schema_path, excel, dataset, pg_params,
                                     dataset_name=dataset_name)
        if "upload" in steps:
            print("=== 步骤 2/3：MinIO 上传 ===")
            upload_assets.upload(assets_dir, dataset, bucket, minio_params)
        if "relations" in steps:
            print("=== 步骤 3/3：关联关系保存 ===")
            save_relationships.save(
                schema_path,
                os.path.join(assets_dir, "load-stats.json"),
                os.path.join(assets_dir, "assets-index.json"),
                os.path.join(assets_dir, "minio-objects.json"),
                dataset, pg_params, dataset_name=dataset_name,
                excel_path=excel)
    except Exception as exc:
        print(f"落地失败: {exc}", file=sys.stderr)
        return 1
    print("落地完成。")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="excel-smart-qa 数据资产落地（入库/上传/关联）")
    ap.add_argument("--dataset", required=True, help="数据集内部标识（uuid，16 位小写 hex）")
    ap.add_argument("--dataset-name", help="数据集展示名（中文名，仅展示；缺省用 --dataset）")
    ap.add_argument("--excel", required=True)
    ap.add_argument("--assets-dir", help="资产目录（默认 data/knowledge-assets/<uuid>）")
    ap.add_argument("--bucket", default="excel-assets")
    ap.add_argument("--only", action="append", choices=["load", "upload", "relations"],
                    help="只运行指定步骤（可重复指定，默认全部）")
    ap.add_argument("--database", help="PostgreSQL 目标库（默认 excel_qa）")
    ap.add_argument("--maintenance-db")
    ap.add_argument("--host")
    ap.add_argument("--port")
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--endpoint")
    ap.add_argument("--access-key")
    ap.add_argument("--secret-key")
    args = ap.parse_args(argv)
    # 数据集标识 uuid 化：--dataset 传 uuid（16 位小写 hex），直接作为程序标识，
    # 不再 normalize——normalize_dataset_id 对 uuid 不恒等（uuid 首字符为数字时
    # 会被加 ds_ 前缀），normalize 后 schema/MinIO 前缀与删除方的 uuid 不一致，
    # 级联删除会删不到。uuid 已是合法 PG 标识符，无需任何变换。
    dataset_id = args.dataset
    if args.assets_dir:
        assets_dir = args.assets_dir
    else:
        # 与 render_assets 输出基准一致：仓库根下 data/knowledge-assets/<uuid>
        _skill_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(_skill_root)))
        assets_dir = os.path.join(repo_root, "data", "knowledge-assets", args.dataset)
    only = args.only if args.only else None
    return materialize(args.dataset, args.excel, assets_dir, args.bucket,
                       db_utils.postgres_params(args), db_utils.minio_params(args), only,
                       dataset_name=args.dataset_name)


if __name__ == "__main__":
    sys.exit(main())
