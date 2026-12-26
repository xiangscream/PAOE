"""Shared guidance references for business receipts and Mint reminders."""

import os
import re
from pathlib import Path
from urllib.parse import unquote

from paos_context import guidance_text, guide_is_reference, local_source
from paos_guide_paths import guide_path


PROMPT_BUDGET = 1500
HINT_EXCERPT_BUDGET = 480
GUIDE_ROOT = Path(__file__).resolve().parents[4] / "Guide"
RESUME_GUIDE = "mint-checkpoints.md#会话状态与休眠接续"
DELIVERY_GUIDE = "mint-checkpoints.md#交付和CAT条件"
START_GUIDE = "TODO-AND-MINT.md#开工对齐"
_HINTS = {
    "claim": ("开工对齐", "对齐目标。按需查 Libraries 的 Workflow、Skill 或 Tool，把打算和下一步写进 TODO。",
              START_GUIDE),
    "stage": ("阶段交付", "从业务入口回读成果，保全独有原话，清理本段已办且无依赖的输入。",
              "input-cleanup.md#阶段交付与回信收尾"),
    "result": ("任务收尾", "回读实际结果，接好剩余责任，按长期价值决定是否回流 EXM。",
               "guide-project-work-world.md#日常顺手维护"),
}


def with_guidance_hint(result, node, *, changed=True, guide_ref=None):
    if changed and not result.get("replayed"):
        title, action, locator = _HINTS[node]
        reference = resolve_guide_ref(guide_ref or locator)
        hint = {"title": title, "next_action": action, "guidance_expanded": False}
        if reference:
            path, section = reference
            hint["guide_ref"] = f"{path.as_posix()}#{section}"
            excerpt = whole_sentences(guide_excerpt(reference), HINT_EXCERPT_BUDGET)
            if excerpt:
                hint.update(excerpt=excerpt, guidance_expanded=True)
        result["guidance_hint"] = hint
    return result


def start_guidance(db, home_id, task_ids):
    """Both adoption receipts share a single presented record per Home and Task."""
    started = []
    for task_id in task_ids:
        inserted = db.execute(
            "INSERT OR IGNORE INTO mint_runs VALUES (?, ?, 'presented', '{}')",
            (home_id, "start:" + task_id),
        )
        if inserted.rowcount:
            started.append(task_id)
    if not started:
        return {}
    result = with_guidance_hint({}, "claim")
    result["guidance_hint"]["task_ids"] = started
    return result


def installed_guide() -> Path:
    """Use the invoking installation, including reminders sent without a board."""
    from paos_installation import effective_system_root, load_installation_descriptor
    if key := os.environ.get("PAOS_INSTALLATION_FILE"):
        descriptor = load_installation_descriptor(Path(key))
        if descriptor.get("system_root"):
            return effective_system_root(descriptor) / "Guide"
    return GUIDE_ROOT

def resolve_guide_ref(locator, guide_root=None):
    raw, separator, section = locator.partition("#")
    if not raw or not separator or not section:
        return None
    root = Path(guide_root or installed_guide()).resolve()
    roots = (root, root.with_name("Guide-Experiment").resolve())
    if raw.replace("\\", "/").lower().startswith("guide/"):
        raw = raw[6:]
    # Guide-Experiment is available for explicit pilot references alongside Guide.
    if raw.replace("\\", "/").lower().startswith("guide-experiment/"):
        raw = "../" + raw
    try:
        path = local_source(root, raw)
        if path is not None and path.parent == root:
            path = guide_path(root, path.name)
    except (OSError, ValueError):
        return None
    if (path is None or path.suffix.lower() != ".md" or not any(path.is_relative_to(r) for r in roots)
            or guide_is_reference(path, roots)):
        return None
    return path, unquote(section)


def guide_excerpt(reference):
    path, section = reference
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""
    return guidance_text(text, section)


def byte_count(text):
    return len(text.encode("utf-8"))


def whole_sentences(text, budget):
    """Take a prefix of complete prose sentences, never a partial Markdown link."""
    sentences, used = [], 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        start = 0
        for token in re.finditer(r"\[[^\]]+\]\((?:<[^>]+>|[^)]*)\)|[。！？]|[.!?](?=\s|$)", line):
            if token[0].startswith("["):
                continue
            sentence, start = line[start:token.end()].strip(), token.end()
            used += byte_count(sentence) + bool(sentences)
            if used > budget:
                return " ".join(sentences)
            sentences.append(sentence)
    return " ".join(sentences)
