# docker/backend/app/ingest_service.py
import json
import os
import re
import subprocess
import sys

from app.config import settings
from app.llm_client import chat
from app.task_store import TaskStore

STAGES = ["parsing", "analyzing1", "validating1", "analyzing2",
          "validating2", "materializing", "vectorizing"]
_MAX_FIX_ROUNDS = 3


def _strip_markdown_fences(text: str) -> str:
    """移除 LLM 输出中可能包裹 JSON 的 markdown 代码围栏。"""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2:
            return "\n".join(lines[1:-1]).strip()
    return text


def _error_count(out: str) -> int:
    """从校验脚本 stdout 解析 error=N 的错误数。"""
    m = re.search(r"error=(\d+)", out)
    return int(m.group(1)) if m else 0


def _extract_error_lines(out: str) -> str:
    """从校验 stdout 中只提取 error 相关的行，减少注入 prompt 的噪音。"""
    lines = out.splitlines()
    error_lines = [line for line in lines if re.search(r"error", line, re.IGNORECASE)]
    return "\n".join(error_lines) if error_lines else out


def run_script(args: list[str], cwd: str, timeout: int = 600, check: bool = True) -> str:
    """在 skill 根目录运行 python -m scripts.<module>，返回 stdout。
    若 check=True（默认）且 returncode≠0，则抛出 RuntimeError；
    若 check=False，即使失败也返回 stdout（用于校验类脚本，校验错误≠非预期失败）。
    """
    proc = subprocess.run(
        ["python3", "-m", *args],
        cwd=cwd, capture_output=True, text=True, timeout=timeout,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"脚本失败 {args}: {proc.stderr[-800:]}")
    return proc.stdout


def build_analysis_prompt(template: str, structure: dict) -> str:
    """把 {结构描述 JSON} 占位替换为真实结构描述。"""
    return template.replace("{结构描述 JSON}", json.dumps(structure, ensure_ascii=False))


def build_analysis1_field_context(a1_path: str) -> str:
    """从 analysis1.json 提取候选逻辑模型的字段清单，构造注入 prompt 的文本。

    返回格式化的字段清单文本，包含表名、字段名、来源Sheet、来源列、字段类型、字段说明。
    供 _run_analysis2 注入各 part 生成 prompt 时使用，确保 LLM 使用真实中文字段名，
    而非自行设计英文伪字段名（如 date_key/customer_id/sales_amount）。

    若 analysis1 无候选逻辑模型，则返回空字符串（不注入）。
    """
    with open(a1_path, encoding="utf-8") as f:
        a1 = json.load(f)
    models = a1.get("候选逻辑模型", [])
    if not models:
        return ""

    lines = [
        "\n\n# 分析1 候选逻辑模型（字段名必须严格使用以下名称，禁止自行设计或使用英文伪字段名）",
        "",
        "**硬性约束：所有字段名必须与以下清单完全一致，不得编造、翻译或使用英文伪字段名。**",
    ]
    for table in models:
        tname = table.get("表名", "未命名表")
        lines.append("")
        lines.append(f"## 表: {tname}")
        for f in table.get("字段", []):
            fname = f.get("字段名", "")
            src_sheet = f.get("来源Sheet", "")
            src_col = f.get("来源列", "")
            ftype = f.get("字段类型", "")
            fdesc = f.get("字段说明", "")
            pk = "🔑 主键" if f.get("主键") else ""

            meta_parts = []
            if src_sheet or src_col:
                meta_parts.append(f"来源: {src_sheet}.{src_col}")
            if ftype:
                meta_parts.append(f"类型: {ftype}")
            if fdesc:
                meta_parts.append(f"说明: {fdesc}")
            if pk:
                meta_parts.append(pk)

            meta = "、".join(meta_parts)
            line = f"- **{fname}** ({meta})" if meta else f"- **{fname}**"
            lines.append(line)

    return "\n".join(lines)


async def run_ingest(task_id: str, dataset: str, excel_path: str, upload_name: str, store: TaskStore):
    skill = settings.skill_old
    work = os.path.join(settings.work_dir, dataset)
    assets = os.path.join(settings.assets_dir, dataset)
    os.makedirs(work, exist_ok=True)
    structure = os.path.join(work, "结构描述.json")
    a1 = os.path.join(work, "analysis1.json")

    try:
        # ① 解析
        store.update(task_id, stage="parsing")
        run_script(["scripts.parse_excel", "--input", excel_path,
                    "--outdir", settings.work_dir, "--name", dataset], cwd=skill)

        # ② 分析1（LLM）
        store.update(task_id, stage="analyzing1")
        template = open(os.path.join(skill, "prompts", "分析1.prompt.md"), encoding="utf-8").read()
        struct = json.load(open(structure, encoding="utf-8"))
        a1_text = chat("你是企业级数据分析专家", build_analysis_prompt(template, struct))
        open(a1, "w", encoding="utf-8").write(_strip_markdown_fences(a1_text))

        # ③ 校验 + 修正循环
        store.update(task_id, stage="validating1", meta={"fix_rounds": 0})
        await _fix_loop(skill, work, structure, a1, "分析1", store, task_id)

        # ④ 分析2 四步 + merge + render
        store.update(task_id, stage="analyzing2")
        await _run_analysis2(skill, work, structure, a1, store, task_id)

        # ⑤ 一致性校验
        store.update(task_id, stage="validating2")
        run_script(["scripts.validate_assets", "--structure", structure,
                    "--analysis1", a1, "--analysis2", os.path.join(work, "analysis2.json"),
                    "--chunks-dir", os.path.join(assets, "chunks"),
                    "--out", os.path.join(assets, "校验报告.md")], cwd=skill)

        # ⑥ 落地
        store.update(task_id, stage="materializing")
        run_script(["scripts.materialize", "--dataset", dataset, "--excel", excel_path], cwd=skill)

        # ⑦ 向量化
        store.update(task_id, stage="vectorizing")
        run_script(["scripts.vectorize_chunks", "--dataset", dataset], cwd=skill)

        # ⑧ 触发 opencode 审核（异步，失败不阻断）
        await _trigger_audit(dataset)

        store.update(task_id, stage="done", status="success")
    except Exception as exc:
        store.update(task_id, stage="failed", status="error", error=str(exc))


async def _fix_loop(skill, work, structure, target, label, store, task_id):
    """对 target json 运行校验；有 error 则注入修正 prompt 重写，≤3 轮。"""
    for round_no in range(1, _MAX_FIX_ROUNDS + 1):
        if label == "分析1":
            out = run_script(["scripts.validate_logical", "--structure", structure,
                              "--analysis", target, "--round", str(round_no)], cwd=skill, check=False)
        else:
            raise ValueError(f"unknown fix label {label}")
        if _error_count(out) == 0:  # 无错误
            return
        template = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
        current = open(target, encoding="utf-8").read()
        # 实际模板占位符为 {错误清单 JSON}，无 {分析结果}，故追加分析结果到 prompt 末尾
        prompt = template.replace("{错误清单 JSON}", _extract_error_lines(out))
        prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
        fixed = chat("你是数据建模专家", prompt)
        open(target, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
        store.update(task_id, meta={"fix_rounds": round_no})
    raise RuntimeError(f"{label} 修正超限（{_MAX_FIX_ROUNDS} 轮）")


async def _trigger_audit(dataset: str):
    """入库 done 前异步触发 opencode 审核容器，失败不阻断入库流程。"""
    try:
        import subprocess
        subprocess.Popen(
            ["docker", "exec", "qa-opencode", "/app/audit.sh",
             dataset, settings.work_dir, settings.assets_dir],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass  # 审核失败不阻断入库


async def _run_analysis2(skill, work, structure, a1, store, task_id):
    parts = ["structure", "fields", "schema", "chunks"]
    prompts = {
        "structure": "分析2.结构骨架.prompt.md",
        "fields": "分析2.字段细节.prompt.md",
        "schema": "分析2.schema.prompt.md",
        "chunks": "分析2.chunk.prompt.md",
    }
    # 注入 analysis1 候选逻辑模型的字段清单，确保 LLM 使用真实中文字段名
    field_context = build_analysis1_field_context(a1)
    for p in parts:
        part_file = os.path.join(work, f"analysis2-{p}-part.json")
        template = open(os.path.join(skill, "prompts", prompts[p]), encoding="utf-8").read()
        user_prompt = template + field_context
        text = chat("你是数据知识资产生成专家", user_prompt)
        open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(text))
        # 校验 + 修正（复用 _fix_loop 的循环模式，label 按 part 区分）
        for round_no in range(1, _MAX_FIX_ROUNDS + 1):
            out = run_script(["scripts.validate_analysis2_parts", "--part", p,
                              "--data", part_file, "--structure", structure,
                              "--analysis1", a1], cwd=skill, check=False)
            if _error_count(out) == 0:
                break
            fix = open(os.path.join(skill, "prompts", "修正.prompt.md"), encoding="utf-8").read()
            current = open(part_file, encoding="utf-8").read()
            # 实际模板占位符为 {错误清单 JSON}，无 {分析结果}，故追加分析结果到 prompt 末尾
            fix_prompt = fix.replace("{错误清单 JSON}", _extract_error_lines(out))
            fix_prompt += f"\n\n# 当前分析结果（需修正）\n\n```json\n{current}\n```"
            fix_prompt += field_context  # 修正时也注入字段清单防止再次编造
            fixed = chat("你是数据知识资产生成专家", fix_prompt)
            open(part_file, "w", encoding="utf-8").write(_strip_markdown_fences(fixed))
        else:
            raise RuntimeError(f"analysis2 part {p} 修正超限")
    # merge + render
    run_script(["scripts.merge_analysis2", "--structure",
                os.path.join(work, "analysis2-structure-part.json"),
                "--fields", os.path.join(work, "analysis2-fields-part.json"),
                "--schema", os.path.join(work, "analysis2-schema-part.json"),
                "--chunks", os.path.join(work, "analysis2-chunks-part.json"),
                "--name", os.path.basename(work), "--out", os.path.join(work, "analysis2.json")], cwd=skill)
    run_script(["scripts.render_assets", "--structure", structure, "--analysis1", a1,
                "--analysis2", os.path.join(work, "analysis2.json"),
                "--name", os.path.basename(work)], cwd=skill)
