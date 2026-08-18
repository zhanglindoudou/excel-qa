"""Task 2: 下载 DuSQL 中文 NL2SQL 数据集、探查格式、选定库导出 CSV 与题目 JSON。

真实数据源（Step 1 探查确认）：
- 题目 JSON（标准官方包）：`https://dataset-bj.cdn.bcebos.com/dusql/dusql_data_v1.0.0.tar.gz`
  （OpenI 镜像 https://openi.pcl.ac.cn/xiaoxiong/xiaox202302031742568 的文件存储需登录，
  从其 GitHub 镜像 k1412/N2SQL 的 data/download_model_data.sh 找到官方 CDN 直链。）
  解包为 dusql/data_v1.0.0/{train,train.json | dev,dev.json | test,test1.json}，
  每样本含 db_id / question / sql_query（金标 SQL，MySQL 风格）。
- 表数据（DuSQL 官方 DB 构建，sqlite 打包）：`https://github.com/Gyyz/DuSQL_DB_build`，
  仓库主 zip 解包为 dusql/db_build/database/{库名}/{库名}.sqlite，
  183/184 库与题目 JSON 的表集合完全一致（唯一差异 世博会/园博会 → 世博会_园博会）。

注：金标 SQL 为 MySQL 风格（`==` 运算符、别名后仍用原表名限定列、括号集合运算），
sqlite 直接执行会失败；可用本模块 normalize_sql() 转为 sqlite 可执行形态。
"""
import csv
import json
import re
import shutil
import sqlite3
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from scripts.eval import config

# Step 1 确认的官方 CDN 下载地址（HTTP 200，20.5MB）
DUSQL_URL = "https://dataset-bj.cdn.bcebos.com/dusql/dusql_data_v1.0.0.tar.gz"
# 表数据（sqlite 打包）来源仓库主 zip
DB_BUILD_URL = "https://github.com/Gyyz/DuSQL_DB_build/archive/refs/heads/main.zip"

_JSON_LAYOUT = [("train", "data_v1.0.0/train/train.json"),
                ("dev", "data_v1.0.0/dev/dev.json"),
                ("test", "data_v1.0.0/test/test1.json")]


def download(url: str, dest_dir: Path) -> Path:
    """下载 url 到 dest_dir，解包到 dest_dir/dusql，返回 dusql 目录路径。

    - DUSQL_URL（tar.gz）→ dusql/data_v1.0.0/（题目 JSON）
    - DB_BUILD_URL（zip，表数据 sqlite）→ dusql/db_build/database/{库名}/{库名}.sqlite
    已存在则跳过下载/解包（幂等）。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = url.split("/")[-1].split("?")[0]
    dest = dest_dir / name
    if not dest.exists():
        urllib.request.urlretrieve(url, dest)  # type: ignore[attr-defined]
    root = dest_dir / "dusql"
    if str(dest).endswith(".zip"):
        if not (root / "db_build" / "database").exists():
            tmp = dest_dir / "_db_build_tmp"
            with zipfile.ZipFile(dest) as z:
                z.extractall(tmp)
            top = next(p for p in tmp.iterdir() if p.is_dir())  # DuSQL_DB_build-{branch}/
            (root / "db_build").mkdir(parents=True, exist_ok=True)
            for sub in ("database", "db_data"):
                if (top / sub).exists():
                    shutil.move(str(top / sub), str(root / "db_build" / sub))
            shutil.rmtree(str(tmp))
    elif str(dest).endswith(".tar.gz"):
        if not (root / "data_v1.0.0").exists():
            with tarfile.open(dest, "r:gz") as t:
                t.extractall(root)
    return root


def _load_questions(data_dir: Path) -> list[dict]:
    """读官方三卷题目 JSON，返回样本列表（保持 train→dev→test 顺序）。"""
    samples: list[dict] = []
    for _, rel in _JSON_LAYOUT:
        f = data_dir / rel
        if f.exists():
            samples.extend(json.loads(f.read_text(encoding="utf-8")))
    return samples


def _sqlite_columns(sqlite_f: Path, table: str) -> list[str]:
    con = sqlite3.connect(str(sqlite_f))
    try:
        return [c[1] for c in con.execute(f'PRAGMA table_info("{table}")')]
    finally:
        con.close()


def explore_format(data_dir: Path) -> dict:
    """探查数据集布局，返回 {"dbs": {库名: {"tables": {表名: [列名...]}, "questions": 题数}}}。

    data_dir 为 download() 返回的 dusql 目录：题目在 data_v1.0.0/*/*.json，
    表数据（sqlite）在 db_build/database/{库名}/{库名}.sqlite。
    """
    samples = _load_questions(data_dir)
    dbs: dict[str, dict] = {}
    for s in samples:
        db = s["db_id"]
        if db not in dbs:
            dbs[db] = {"tables": [''.join(t) for t in s["table_names"]], "questions": 0}
        dbs[db]["questions"] += 1
    info = {"dbs": {}}
    db_base = data_dir / "db_build" / "database"
    for db, meta in sorted(dbs.items(), key=lambda kv: -kv[1]["questions"]):
        tables: dict[str, list[str]] = {}
        sqlite_f = db_base / db / f"{db}.sqlite"
        if sqlite_f.exists():
            con = sqlite3.connect(str(sqlite_f))
            try:
                for (t,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
                    tables[t] = _sqlite_columns(sqlite_f, t)
            finally:
                con.close()
        for t in meta["tables"]:  # 无 sqlite 时回退题目 JSON 的表名（列名留空）
            tables.setdefault(t, [])
        info["dbs"][db] = {"tables": tables, "questions": meta["questions"]}
    return info


def normalize_sql(q: str) -> str:
    """把 DuSQL 金标 SQL（MySQL 风格）规范化为 sqlite 可执行形态。

    处理三处：`==` → `=`；别名后仍用原表名限定列 → 改为别名限定；
    集合运算操作数外层括号 → 去掉（sqlite 不接受 `(select ...) union (select ...)`）。
    不做完整 SQL 解析，仅针对 DuSQL 生成模板的确定性结构。
    """
    q = re.sub(r"\s*==\s*", " = ", q)
    # 原表名 → 别名映射（from/join X as Y）
    alias_map: dict[str, str] = {}
    for m in re.finditer(r"\b(?:from|join)\s+([^\s,()]+)\s+as\s+([A-Za-z][A-Za-z0-9_]*)\b", q, re.I):
        alias_map[m.group(1)] = m.group(2)
    if alias_map:
        out: list[str] = []
        i, n = 0, len(q)
        while i < n:
            c = q[i]
            if c == "'":  # 跳过字符串字面量
                j = q.find("'", i + 1)
                if j == -1:
                    out.append(q[i:])
                    break
                out.append(q[i:j + 1])
                i = j + 1
                continue
            if c.isalnum() or c == "_":
                j = i
                while j < n and (q[j].isalnum() or q[j] == "_"):
                    j += 1
                tok = q[i:j]
                if j < n and q[j] == "." and tok in alias_map:
                    out.append(alias_map[tok] + ".")
                    i = j + 1
                else:
                    out.append(tok)
                    i = j
            else:
                out.append(c)
                i += 1
        q = "".join(out)
    # 集合运算：按顶层（括号深度 0）union/intersect/except 切分，去掉操作数外层括号
    set_ops = (" union", " intersect", " except")
    parts: list[str] = [""]
    ops: list[str] = []
    depth = 0
    i = 0
    n = len(q)
    while i < n:
        if q[i] == "(":
            depth += 1
            parts[-1] += q[i]
            i += 1
        elif q[i] == ")":
            depth -= 1
            parts[-1] += q[i]
            i += 1
        elif depth == 0:
            hit = None
            for op in set_ops:
                if q[i:i + len(op)].lower() == op:
                    hit = op
                    break
            if hit:
                ops.append(hit.strip())
                parts.append("")
                i += len(hit)
            else:
                parts[-1] += q[i]
                i += 1
        else:
            parts[-1] += q[i]
            i += 1
    if len(parts) > 1:
        stripped = []
        for p in parts:
            p = p.strip()
            if p.startswith("(") and p.endswith(")"):
                p = p[1:-1].strip()
            stripped.append(p)
        q = ""
        for k, op in enumerate(ops):
            q += stripped[k] + " " + op + " "
        q += stripped[-1]
    return q


def _ensure_sqlite(data_dir: Path, db: str) -> Path:
    """返回 {库名}.sqlite 路径；支持 世博会/园博会 → 世博会_园博会 的目录名适配。"""
    db_base = data_dir / "db_build" / "database"
    for cand in (db, db.replace("/", "_")):
        f = db_base / cand / f"{cand}.sqlite"
        if f.exists():
            return f
    raise FileNotFoundError(f"missing sqlite for db {db} under {db_base}")


def export_subset(data_dir: Path, selected: list[str], out_dir: Path) -> dict:
    """导出选定库：out_dir/{库名}/tables/{表名}.csv（utf-8-sig，首行列名）
    与 out_dir/{库名}/questions.json（[{"question": str, "gold_sql": str}]），
    并写 out_dir/stats.json。返回 {库名: 题数}。"""
    samples = _load_questions(data_dir)
    by_db: dict[str, list[dict]] = {}
    for s in samples:
        by_db.setdefault(s["db_id"], []).append(
            {"question": s["question"], "gold_sql": s["sql_query"]})
    stats: dict[str, int] = {}
    for db in selected:
        db_out = out_dir / db
        tables_dir = db_out / "tables"
        tables_dir.mkdir(parents=True, exist_ok=True)
        sqlite_f = _ensure_sqlite(data_dir, db)
        con = sqlite3.connect(str(sqlite_f))
        try:
            tabs = [r[0] for r in con.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
            for t in tabs:
                cols = [c[1] for c in con.execute(f'PRAGMA table_info("{t}")')]
                rows = con.execute(f'select * from "{t}"').fetchall()
                with (tables_dir / f"{t}.csv").open("w", encoding="utf-8-sig",
                                                     newline="") as f:
                    w = csv.writer(f)
                    w.writerow(cols)
                    w.writerows(rows)
        finally:
            con.close()
        qs = by_db.get(db, [])
        (db_out / "questions.json").write_text(
            json.dumps(qs, ensure_ascii=False, indent=1), encoding="utf-8")
        stats[db] = len(qs)
    (out_dir / "stats.json").write_text(
        json.dumps({"total_questions": sum(stats.values()), "dbs": stats},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


if __name__ == "__main__":
    import sys
    root = download(DUSQL_URL, config.EVAL_DIR)
    if len(sys.argv) > 1 and sys.argv[1] == "explore":
        print(json.dumps(explore_format(root), ensure_ascii=False, indent=1)[:3000])
