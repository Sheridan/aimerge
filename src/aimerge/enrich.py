"""Pretend-phase enrichment: genlop estimates + short plan digest (spec: run-reporting)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter

from aimerge import injection, llm, prompts, ui
from aimerge.tiers import tier_name, tier_vocabulary, unknown_tier_reference

ANSI = re.compile(r"\x1b\[[0-9;]*m")
MERGE_TIME = re.compile(
    r"merge time:\s*(?:(\d+)\s*hours?)?\s*(?:(\d+)\s*minutes?)?\s*(?:(\d+)\s*seconds?)?"
)

PLAN_SUMMARY_SYSTEM = (
    "You are the plan briefer of aimerge (Gentoo). From the deterministic plan digest "
    "and the package/tier list below, write 2-5 short plain-text lines on what matters in "
    "this upcoming merge (packages at risky levels, notable USE changes if present). "
    "Risk tiers: {tier_vocabulary}. Name a level by its tier name only: never print tier "
    "numbers, never invent tier names, and never attribute a level a package does not "
    "have in the input. Use ONLY facts in the input: never invent numbers, durations or "
    "flags, and never assert anything absent from the input. "
    # {tier_vocabulary} is substituted by build_plan_summary_messages(): the scale
    # comes from tiers.tier_vocabulary(), so prompts never re-spell the names.
    "If a [severity-slice] block is present, the plan is DEGRADED despite exit code 0: "
    "then the summary must name every skipped or blocked package and the reason quoted "
    "from the slice, instead of just stating that the merge list is empty or normal. "
    "Answer with exactly one JSON object and nothing else: "
    '{"summary": "<2-5 short plain-text lines>", "findings": [{"kind": "<conflict|masked'
    '|world-file|config-updating|empty-update|other>", "cpv": "<package or atom or null>", '
    '"evidence": "<line quoted from the slice>", "line": <line number or null>}]}. '
    "Without a severity-slice, findings must be []. " + prompts.PLAIN_TEXT_DIRECTIVE
)


def parse_genlop(text: str) -> int | None:
    """Seconds of the most recent recorded merge time in genlop output."""
    clean = ANSI.sub("", text)
    matches = MERGE_TIME.findall(clean)
    if not matches:
        return None
    hours, minutes, seconds = matches[-1]
    return int(hours or 0) * 3600 + int(minutes or 0) * 60 + int(seconds or 0)


def genlop_estimate(cpv_or_atom: str) -> int | None:
    try:
        proc = subprocess.run(
            ["genlop", "-t", cpv_or_atom], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return parse_genlop(proc.stdout)


def format_duration(seconds: int) -> str:
    parts = []
    for value, unit in ((seconds // 3600, "h"), (seconds % 3600 // 60, "min"), (seconds % 60, "s")):
        if value:
            parts.append(f"{value}{unit}")
    return " ".join(parts) or "0s"


def build_plan_summary_messages(plan, core_text: str, severity_slice: str = "",
                                language: str = "English") -> list[dict]:
    """Prompt for the LLM plan summary. CPVs come from foreign ebuilds, so the
    core digest and the package list go through wrap_untrusted (spec: prompts).
    The capped severity slice (spec: plan-triage) rides the same call — no
    second round-trip — wrapped the same way. The reply is JSON, so the
    language directive pins keys (spec: config-prompts)."""
    # the model sees tier names, never ordinals (spec: risk-tiers, design D5): what is
    # in the input is what comes back, and the reply is operator-facing text
    entries = [{"cpv": e.cpv, "tier": tier_name(e.tier)} for e in plan.entries]
    user = (
        "DIGEST:\n" + injection.wrap_untrusted(core_text, source="digest")
        + "\n\nPACKAGES:\n" + injection.wrap_untrusted(json.dumps(entries), source="plan")
    )
    if severity_slice:
        user += ("\n\n[severity-slice]\n"
                 + injection.wrap_untrusted(severity_slice, source="severity-slice"))
    system = (PLAN_SUMMARY_SYSTEM.replace("{tier_vocabulary}", tier_vocabulary(language)) + " "
              + prompts.language_directive(language, structured=True))
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def parse_summary_reply(reply: str, language: str = "English") -> tuple[str, list[dict]]:
    """Schema of the digest call (spec: plan-triage, design D3): one JSON
    object {summary, findings[]}. A reply that does not parse is a schema
    failure — the summary is unavailable, the deterministic flow untouched.
    A level the vocabulary does not know (`tier 7`, `critical`) is the same
    kind of failure: the invented name is never shown (spec: risk-tiers)."""
    data = llm.try_structured(reply)
    if not isinstance(data, dict) or not isinstance(data.get("summary"), str):
        return "", []
    summary = data["summary"].strip()
    if unknown_tier_reference(summary, language):
        return "", []
    raw = data.get("findings")
    findings = [f for f in raw if isinstance(f, dict) and f.get("kind")] if isinstance(raw, list) else []
    return summary, findings


def plan_digest(plan, estimate=genlop_estimate, stream=None, summarize=None,
                severity_slice: str = "", language: str = "English",
                answers_path: str | None = None) -> str:
    """Short human digest shown after emerge's own pretend output. Tier lines get
    the fixed risk gradient when the stream is a color TTY (design D2).

    `summarize` (optional) is an LLM seam taking the summary messages and
    returning text: its answer is appended after the deterministic core, which
    stays byte-identical. Any seam failure degrades silently to the core
    (enrichment must never break emerge's own flow). `severity_slice` (spec:
    plan-triage) is the capped degraded-plan evidence block riding the call.
    `answers_path` names the run's level-answers document, and only names it: the
    digest points at the justifications instead of reciting them
    (spec: run-reporting "Level justifications as a run artifact")."""
    stream = sys.stdout if stream is None else stream
    dist = plan.distribution
    lines = ["aimerge plan digest:"]
    for tier in sorted(dist):
        names = ", ".join(e.cpv for e in plan.entries if e.tier == tier)
        # the line is signed with the tier name (spec: risk-tiers); the color stays
        # keyed by the ordinal (spec: console-output, design D2 of name-risk-tiers)
        line = f"  {tier_name(tier)}: {dist[tier]} pkg(s) — {names}"
        lines.append(ui.paint(stream, ui.color_sgr(ui.TIER_GRADIENT.get(tier)), line))
    sources = Counter(e.tier_source for e in plan.entries)
    if len(sources) > 1:
        # (spec: risk-tiers "Risk-tier source is distinguishable"): who said each
        # level: a rule or a declaration must never read like an answer of the model
        lines.append("  levels by source: " + ", ".join(
            f"{source} {sources[source]}"
            for source in sorted(sources, key=lambda name: (-sources[name], name))))
    if answers_path:
        # (spec: run-reporting "Level justifications as a run artifact"): where
        # each level's justification can be read — a path, never the text
        lines.append(f"  level justifications: {answers_path}")
    unresearched = sources.get("fallback", 0)
    if unresearched:
        # (spec: progress-logging "Estimate distinguishes analysis methods"): the
        # consequence named, not just the distribution: these packages sit at the
        # conservative level because nothing researched them — a ceiling, or no model
        lines.append(ui.paint(stream, ui.color_sgr(ui.TIER_GRADIENT.get(1)),
                              f"  {unresearched} pkg(s) were not researched and sit at "
                              "the conservative level"))
    total = 0
    unknown = 0
    for entry in plan.entries:
        secs = estimate(entry.cpv) if estimate else None
        if secs is None:
            unknown += 1
        else:
            total += secs
    est = format_duration(total)
    lines.append(
        f"  build time estimate: {est}"
        + (f" (+{unknown} without genlop data)" if unknown else "")
    )
    if unknown:
        lines.append("  note: packages without data above are unmeasured, treat estimate as lower bound")
    if summarize is not None:
        core = "\n".join(ANSI.sub("", line) for line in lines)
        summary, llm_findings = "", []
        try:
            reply = summarize(build_plan_summary_messages(plan, core, severity_slice,
                                                          language))
            reply = ANSI.sub("", str(getattr(reply, "content", reply) or "")).strip()
            summary, llm_findings = parse_summary_reply(reply, language)
        except Exception:  # design D3: no LLM (or a broken one) -> core only
            summary, llm_findings = "", []
        if summary or llm_findings:
            pal = ui.resolve_palette(None)
            content_sgr = ui.color_sgr(pal["content"])
            if summary:
                lines.append(ui.paint(stream, content_sgr, "  llm summary:"))
                for rl in summary.splitlines():
                    lines.append(ui.paint(stream, content_sgr, f"  {rl}"))
            if llm_findings:
                lines.append(ui.paint(stream, content_sgr, "  llm findings:"))
                for f in llm_findings:
                    what = f.get("cpv") or f.get("atom") or "-"
                    evidence = str(f.get("evidence") or "").strip()[:200]
                    kind = f.get("kind")
                    # the kind token gets the fixed importance scale, the rest
                    # of the line keeps the digest content color (design D4)
                    lines.append("  - "
                                 + ui.paint(stream, ui.kind_sgr(kind), str(kind))
                                 + ui.paint(stream, content_sgr, f" {what}: {evidence}"))
    return "\n".join(lines)
