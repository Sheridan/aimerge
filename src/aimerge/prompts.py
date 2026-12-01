"""Prompt assembly: static rules + generated system context (spec: config-prompts)."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

GENERATED_DIR = "/var/lib/aimerge/prompts"
ENV_RULES_DIR = "AIMERGE_PROMPTS_DIR"
# where the machine-dependent prompt of a run is saved; the counterpart of
# AIMERGE_PROMPTS_DIR, which relocates the rules that are read (spec:
# config-prompts "Prompt layout")
ENV_GENERATED_DIR = "AIMERGE_GENERATED_PROMPTS_DIR"
FALLBACK_RULES_DIR = "prompts"
INSTALL_RULES_DIR = "/usr/share/aimerge/prompts"

# The risk-level vocabulary belongs to the tier service, not to the rule files
# (spec: risk-tiers, change name-risk-tiers D1): a rule file carries this token and
# prompt assembly fills it in, so what the model is told cannot drift from what the
# console prints. Doubled braces so a literal-looking marker survives plain rule text.
TIER_VOCABULARY_TOKEN = "{{tier_vocabulary}}"


def fill_tier_vocabulary(text: str, language: str | None = None) -> str:
    """Replace the vocabulary token with the tier service's scale (D1). A rule file
    without the token is returned unchanged; the token is never left in a prompt."""
    from aimerge.tiers import tier_vocabulary  # local: prompts stay cheap to import

    return text.replace(TIER_VOCABULARY_TOKEN, tier_vocabulary(language))

PLAIN_TEXT_DIRECTIVE = (
    "Answer in plain text only, as if printed to a terminal: no markdown markup "
    "(no headings, **bold**, *italics*, `code`, links, tables or rules)."
)


def language_directive(language: str, structured: bool = False) -> str:
    """The one language directive (spec: config-prompts, design D2). structured=True
    is for calls whose reply is JSON: human-readable fields follow the target
    language, JSON keys and action codes must not move."""
    base = f"Always respond in {language} unless the user asks otherwise."
    if structured:
        base += (f" Human-readable fields are written in {language};"
                 " JSON keys and action codes stay exactly as specified.")
    return base


def rules_candidates() -> list[Path]:
    env = os.environ.get(ENV_RULES_DIR)
    if env:
        return [Path(env)]
    return [Path(FALLBACK_RULES_DIR), Path(INSTALL_RULES_DIR)]


def rules_dir() -> Path:
    candidates = rules_candidates()
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[-1]


def load_rules(directory: Path | None = None) -> str:
    d = directory or rules_dir()
    parts = []
    for md in sorted(d.rglob("*.md")):
        parts.append(f"## {md.stem}\n{md.read_text().strip()}")
    if not parts:
        if directory is None:
            checked = ", ".join(str(c) for c in rules_candidates())
            raise FileNotFoundError(
                f"aimerge: no prompt rules found; checked: {checked}"
            )
        raise FileNotFoundError(f"aimerge: no prompt rules found in {d}")
    return "\n\n".join(parts)


def _run(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def collect_context(emerge_info: str, language: str) -> dict:
    profile = ""
    m = re.search(r"^Profile:\s*(.+)$", emerge_info, re.MULTILINE)
    if m:
        profile = m.group(1).strip()
    use_match = re.search(r"^USE:\s*(.+)$", emerge_info, re.MULTILINE)
    return {
        "emerge_info": emerge_info,
        "profile": profile,
        "use_flags": use_match.group(1).strip() if use_match else "",
        "root_fs": _run(["findmnt", "-T", "/", "-no", "FSTYPE"]) or "unknown",
        "init": _read("/proc/1/comm") or "unknown",
        "language": language,
    }


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def assemble_system_prompt(rules: str, context: dict) -> str:
    return (
        "You are aimerge, an assistant wrapped around Gentoo's emerge. "
        "Follow these rules strictly.\n\n"
        f"{fill_tier_vocabulary(rules, context.get('language'))}\n\n"
        "# Machine context\n"
        f"init: {context['init']}\n"
        f"root filesystem: {context['root_fs']}\n"
        f"profile: {context['profile']}\n"
        f"USE: {context['use_flags']}\n"
        f"emerge --info follows:\n{context['emerge_info']}\n\n"
        + language_directive(context["language"])
    )


def write_generated(prompt: str, directory: str | Path | None = None,
                    name: str = "system.json") -> Path:
    """Save the machine-dependent prompt a run used (spec: config-prompts
    "Prompt layout"). The location is the one that constant names unless a
    prefix or a test relocates it through ENV_GENERATED_DIR; the fixed file name
    means a run replaces the previous prompt instead of leaving a file behind per
    invocation. OSError is the caller's to report — writing this is never worth
    failing a run."""
    target = directory or os.environ.get(ENV_GENERATED_DIR) or GENERATED_DIR
    d = Path(target)
    d.mkdir(parents=True, exist_ok=True)
    path = d / name
    path.write_text(json.dumps({"system_prompt": prompt}, ensure_ascii=False, indent=1))
    return path
