r"""BIRD (Mini-Dev) 数据接入：切题 + 金标 sqlite 副本。

与 DuSQL 的差异（决定了这里比 fetch_dusql 简单得多）：
- BIRD 官方直接提供 **sqlite 文件**，金标库无需从 CSV+schema.sql 重建；
- 金标 SQL 本身就是 SQLite 方言（IIF / CAST / STRFTIME …），**不需要 normalize_sql**；
- 题目集中在单个 `mini_dev_sqlite.json`，按 `db_id` 字段切分到各库；
- 每题多一个 `evidence` 字段（专家标注的外部知识），DuSQL 没有——后续可做
  「注入 evidence vs 不注入」的 A/B，对应我们系统的「数据库说明书」能力。

产物目录（对齐 DuSQL 既有约定，便于复用 run_eval 的编排件）：
  data/bird/minidev.zip                     原始包（手动下载，见下）
  data/bird/subset/<db>/questions.json      [{question, gold_sql, evidence, question_id, difficulty}]
  data/bird/gold/<db>.db                    金标 sqlite 副本（db_gold.run_gold 直接可用）

原始包下载（约 801MB，阿里云 OSS，境内快）：
  curl -o data/bird/minidev.zip https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip
  unzip -q data/bird/minidev.zip -d data/bird
"""
import json
import shutil
from pathlib import Path

from scripts.eval import config

BIRD_DIR = config.EVAL_DIR / "bird"
MINIDEV_ROOT = BIRD_DIR / "minidev" / "MINIDEV"
DEV_DB_ROOT = MINIDEV_ROOT / "dev_databases"
QUESTIONS_JSON = MINIDEV_ROOT / "mini_dev_sqlite.json"

SUBSET_DIR = BIRD_DIR / "subset"
GOLD_DIR = BIRD_DIR / "gold"
EXCEL_DIR = BIRD_DIR / "excel"


def load_all_questions(path: Path = QUESTIONS_JSON) -> list[dict]:
    """读官方 mini_dev_sqlite.json → list[dict]（500 条）。"""
    if not path.exists():
        raise FileNotFoundError(
            f"{path} 缺失：请先下载并解压 minidev.zip（见本模块 docstring）")
    return json.loads(path.read_text(encoding="utf-8"))


def questions_for(db_id: str, items: list[dict] | None = None) -> list[dict]:
    """取某库的全部题目，转成 harness 通用字段名。

    映射：question→question, SQL→gold_sql, evidence→evidence,
    question_id/difficulty 原样带上（供分难度统计）。按 question_id 升序，
    保证抽样确定性。
    """
    items = items if items is not None else load_all_questions()
    out = [
        {
            "question": it["question"],
            "gold_sql": it["SQL"],
            "evidence": it.get("evidence", ""),
            "question_id": it.get("question_id"),
            "difficulty": it.get("difficulty", ""),
        }
        for it in items if it.get("db_id") == db_id
    ]
    out.sort(key=lambda d: (d["question_id"] is None, d["question_id"]))
    return out


def copy_gold_sqlite(db_id: str, out_dir: Path = GOLD_DIR) -> Path:
    """把官方 sqlite 复制为金标库（db_gold.GOLD_DIR 约定：<db>.db）。

    只读副本，不修改官方文件；已存在则覆盖，保证与源一致。
    """
    src = DEV_DB_ROOT / db_id / f"{db_id}.sqlite"
    if not src.exists():
        raise FileNotFoundError(f"官方 sqlite 缺失: {src}")
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{db_id}.db"
    shutil.copyfile(src, dst)
    return dst


def setup_dbs(dbs: list[str]) -> dict[str, dict]:
    """为选定库准备 subset/questions.json + gold/<db>.db。

    返回 {db: {"num_questions": N, "gold": "<path>", "by_difficulty": {...}}}。
    """
    all_q = load_all_questions()
    summary: dict[str, dict] = {}
    for db in dbs:
        qs = questions_for(db, all_q)
        if not qs:
            raise KeyError(f"BIRD 中无库 {db}（请核对 db_id）")
        qdir = SUBSET_DIR / db
        qdir.mkdir(parents=True, exist_ok=True)
        (qdir / "questions.json").write_text(
            json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
        gold = copy_gold_sqlite(db)
        by_diff: dict[str, int] = {}
        for q in qs:
            by_diff[q["difficulty"]] = by_diff.get(q["difficulty"], 0) + 1
        summary[db] = {"num_questions": len(qs), "gold": str(gold),
                      "by_difficulty": by_diff}
    return summary


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(prog="python -m scripts.eval.fetch_bird",
                               description="BIRD Mini-Dev 切题 + 金标库准备")
    p.add_argument("--dbs", nargs="*", default=None,
                   help="库 id 清单（缺省 = config.SELECTED_BIRD_DBS）")
    args = p.parse_args()
    dbs = args.dbs or list(config.SELECTED_BIRD_DBS)
    s = setup_dbs(dbs)
    for db, v in s.items():
        print(f"[fetch_bird] {db}: {v['num_questions']} 题 "
              f"{v['by_difficulty']} gold={v['gold']}")


if __name__ == "__main__":
    main()
