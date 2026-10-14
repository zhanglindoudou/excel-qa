r"""BIRD 测评判定：复用 judge 的 LLM 三票判定与归因，仅替换金标库查找路径。

为什么不能直接用 judge.run：judge._run 内部调 db_gold.run_gold(db, sql)，该函数固定读
config.EVAL_DIR/"gold"/<db>.db（DuSQL 金标）。BIRD 金标在 data/bird/gold/，且
**不需要 normalize_sql**（官方 SQL 即 SQLite 方言）。本模块以 run_gold_on 注入正确路径，
其余判定/投票/归因逻辑全部复用 judge.py，避免分叉。

用法:
  python3 -m scripts.eval.judge_bird                       # 判 eval_results_bird.json
  python3 -m scripts.eval.judge_bird --out data/judge_bird_stats.json
"""
import json
import sys
from pathlib import Path

from scripts.eval import config, fetch_bird, judge, run_eval_bird

RESULTS = run_eval_bird.RESULTS


def _patch_gold():
    """把 judge.db_gold.run_gold 换成 BIRD 金标版本（进程内生效，不落盘改全局代码）。"""
    judge.db_gold.run_gold = run_eval_bird.run_gold_on


def main(out_path: Path | None = None) -> dict:
    if not RESULTS.exists():
        raise FileNotFoundError(f"缺测评结果: {RESULTS}（先跑 run_eval_bird）")
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    _patch_gold()
    stats = judge.run(results)
    out = out_path or (config.EVAL_DIR / "judge_bird_stats.json")
    out.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[judge_bird] accuracy={stats['accuracy']:.2%} "
          f"correct={stats['correct']}/{stats['denominator']} "
          f"(total={stats['total']} unclear={stats['unclear']} "
          f"gold_errors={stats['gold_errors']}) -> {out}", flush=True)
    print(f"[judge_bird] by_stage={stats['by_stage']}", flush=True)
    return stats


if __name__ == "__main__":
    op = None
    if "--out" in sys.argv:
        i = sys.argv.index("--out") + 1
        op = Path(sys.argv[i])
    main(op)
