"""Post-run digest (spec: digest-changelog): built/installed packages plus the
agent's actions, printed when the config option is on."""

from __future__ import annotations

import re

from aimerge import ui

# Status bracket content is anything but `]`: the letters (N/U/R/F/f) plus masking
# flags (`~` `*` `-`) and whatever portage invents next (fix-queued-plan-parsing D1);
# `_clean_cpv`/dedup keep malformed bracket lines out of the queue anyway.
EBUILD_LINE_RE = re.compile(r"^\[ebuild\s+[^\]]+\]\s+(\S+)", re.M)
MERGE_HEAD_RE = re.compile(r"^>>> Emerging \(.*?\) (\S+)", re.M)


def parse_installed(text: str) -> list[str]:
    out: list[str] = []
    plain = ui.strip_ansi(text)
    for rx in (MERGE_HEAD_RE, EBUILD_LINE_RE):
        for m in rx.finditer(plain):
            cpv = m.group(1)
            if cpv not in out:
                out.append(cpv)
    return out


def post_run_digest(run, emerge_output: str) -> str:
    cpvs = parse_installed(emerge_output)
    lines = ["aimerge: run digest:"]
    lines.append("  built/installed: " + (", ".join(cpvs) if cpvs else "nothing (already current?)"))
    actions: list[str] = []
    if getattr(run, "incident", None):
        actions.append(f"incident {run.incident.get('class')} was analysed")
    proposal = getattr(run, "agent_proposal", None)
    if proposal:
        first = next((l for l in proposal.splitlines() if l.strip()), "")
        actions.append(f"agent proposed: {first[:160]}")
    prot = getattr(run, "protection", None) or {}
    if prot.get("snapshot") or prot.get("archive"):
        actions.append("recovery point created and cleaned up after success")
    lines.append("  agent actions: " + ("; ".join(actions) if actions else "none"))
    # where the levels of the researched packages were justified
    # (spec: run-reporting "Level justifications as a run artifact"). Only the path:
    # the digest references the document, it does not recite it, and a run that
    # classified nothing has nothing to name.
    answers = getattr(run, "tier_answers", None)
    if answers:
        lines.append(f"  risk-level justifications: {answers}")
    # what the loop applied and how each of it is undone (spec: run-reporting
    # "Post-run digest"): the moment the operator needs the undo is after the run,
    # when the recovery point may already be deleted with the success
    repairs = [r for r in (getattr(run, "repair", None) or []) if not r.get("rejected")]
    if repairs:
        lines.append("  repairs applied: " + ", ".join(r.get("variant", "?") for r in repairs))
        for wording in dict.fromkeys(r["undo"] for r in repairs if r.get("undo")):
            lines.append(f"  undo: {wording}")
    return "\n".join(lines)
