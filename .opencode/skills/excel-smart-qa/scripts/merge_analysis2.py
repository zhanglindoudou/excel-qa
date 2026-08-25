# -*- coding: utf-8 -*-
"""将 4 个子步骤产物合并为 analysis2.json（结构一致，analysis2-workflow Task 2）。

输入：analysis2-structure-part.json / analysis2-fields-part.json /
      analysis2-schema-part.json / analysis2-chunks-part.json
输出：analysis2.json（四部分结构，与单次生成一致），处理说明自动生成。
"""

import argparse
import json
import os
import sys
from datetime import datetime

import jsonschema

from scripts import common

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")

REQUIRED_STRUCTURE = ["整体说明", "表清单与粒度", "表关系", "字段分类", "统计口径", "特殊数据处理"]
REQUIRED_FIELDS = ["字段说明与用户说法映射", "指标计算规则", "时间字段", "业务词映射", "SQL生成规则"]


def _require_keys(data, keys, name):
    missing = [k for k in keys if k not in data]
    if missing:
        raise ValueError(f"{name} part 缺少章节: {missing}")


def merge(structure_part, fields_part, schema_part, chunks_part, dataset_name, skip_schema=False):
    """拼装 analysis2.json，处理说明自动生成，jsonschema 自检。

    dataset_name 用于「处理说明」的展示（中文名由 --dataset-name 传入，
    缺省回退为 --name 的 uuid）。
    skip_schema=True 进入降级模式（步骤C/schema part 失败跳过）：产物不含
    「数据库schema与入库材料」键、跳过完整 jsonschema 自检（模板顶层 required
    含该键，必然失败），改轻量章节断言 + 处理说明标注降级状态。
    """
    _require_keys(structure_part, REQUIRED_STRUCTURE, "结构骨架")
    _require_keys(fields_part, REQUIRED_FIELDS, "字段细节")
    if skip_schema:
        # 降级模式：缺失 schema 键（render/validate 据此自检出降级），轻量断言替代
        # 完整 jsonschema（正常模式仍由 jsonschema 顶层 required 兜底检索Chunk）
        _require_keys(chunks_part, ["检索Chunk"], "检索Chunk")
        return {
            "数据库说明书": {**structure_part, **fields_part},
            "检索Chunk": chunks_part.get("检索Chunk", []),
            "处理说明": (
                f"四步子工作流合并生成于 {datetime.now().isoformat(timespec='seconds')}"
                f"（{dataset_name}）【降级模式：步骤C（schema/入库材料）未通过校验已跳过，"
                "缺 database_schema.json；修复后重跑 C → 全量合并 → 重渲染可补全】"
            ),
        }
    analysis2 = {
        "数据库说明书": {**structure_part, **fields_part},
        "检索Chunk": chunks_part.get("检索Chunk", []),
        "数据库schema与入库材料": schema_part,
        "处理说明": f"四步子工作流合并生成于 {datetime.now().isoformat(timespec='seconds')}（{dataset_name}）",
    }
    schema_path = os.path.join(TEMPLATE_DIR, "schema_analysis2.json")
    with open(schema_path, encoding="utf-8") as f:
        schema = json.load(f)
    jsonschema.Draft202012Validator(schema).validate(analysis2)
    return analysis2


def main(argv=None):
    ap = argparse.ArgumentParser(description="合并分析2 子步骤产物")
    ap.add_argument("--structure", required=True, help="结构骨架 part 路径")
    ap.add_argument("--fields", required=True, help="字段细节 part 路径")
    ap.add_argument("--schema", help="schema part 路径（--skip-schema 时无需提供）")
    ap.add_argument("--chunks", required=True, help="Chunk part 路径")
    ap.add_argument("--name", required=True, help="数据集内部标识（uuid）")
    ap.add_argument("--dataset-name", help="数据集展示名（中文名，写入处理说明；缺省用 --name）")
    ap.add_argument("--out", required=True, help="analysis2.json 输出路径")
    ap.add_argument("--skip-schema", action="store_true",
                    help="降级模式：跳过步骤C（schema/入库材料），产物不含该键（render/validate 自动识别）")
    args = ap.parse_args(argv)

    if args.skip_schema:
        if args.schema:
            print("warning: 已提供 --schema 但 --skip-schema 生效，schema part 将被忽略")
        schema_part = None
    else:
        if not args.schema:
            ap.error("缺少 --schema（除非指定 --skip-schema 进入降级模式）")
        schema_part = common.load_json(args.schema)

    out = merge(
        common.load_json(args.structure),
        common.load_json(args.fields),
        schema_part,
        common.load_json(args.chunks),
        args.dataset_name or args.name,
        skip_schema=args.skip_schema,
    )
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    common.save_json(out, args.out)
    print(f"analysis2 已合并: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
