"""Auto-doctor for world/system/mass updates (spec: cli-compat / doctor)."""

from __future__ import annotations

import sys

from aimerge import ui
from aimerge.enrich import format_duration, genlop_estimate
from aimerge.tiers import TIER_WARNING, tier_name

MASSIVE_ARGV = ("@world", "@system")
WARNING_TIERS = (1, 2, 3)


def is_mass_update(emerge_args: list[str], plan=None, threshold: int = 50) -> bool:
    if any(a.startswith("@") for a in emerge_args):
        return True
    return plan is not None and len(plan.entries) >= threshold


def doctor_report(plan, estimate=genlop_estimate, stream=None) -> list[str]:
    """Warnings for the plan; silent ([]) when everything is `rest`.
    Warning lines share the plan-digest tier gradient (keyed by the level number)
    but are signed with the tier name (spec: risk-tiers, run-reporting)."""
    stream = sys.stderr if stream is None else stream
    warned = [e for e in plan.entries if e.tier in WARNING_TIERS]
    # a conservative level says that nothing was researched, not that the package is
    # dangerous: on a plan that ran into the classification ceiling that is most of
    # the queue, and naming every one of them would bury the few packages the level
    # was actually about (spec: progress-logging "Estimate distinguishes analysis methods")
    named = [e for e in warned if e.tier_source != "fallback"]
    silent = len(warned) - len(named)
    warnings = [
        ui.paint(
            stream,
            ui.color_sgr(ui.TIER_GRADIENT.get(e.tier)),
            f"  {tier_name(e.tier)}: {e.cpv} — {TIER_WARNING.get(e.tier, 'critical subsystem')}",
        )
        for e in named
    ]
    if silent:
        warnings.append(ui.paint(
            stream, ui.color_sgr(ui.TIER_GRADIENT.get(1)),
            f"  + {silent} package(s) at a conservative level because they were not "
            "researched — the level is fail-closed, not a finding about them"))
    if not warned:
        return []
    total = 0
    for entry in plan.entries:
        secs = estimate(entry.cpv) if estimate else None
        if secs:
            total += secs
    levels = ", ".join(tier_name(t) for t in sorted({e.tier for e in warned}))
    header = [
        f"aimerge doctor: {len(warned)} package(s) at {levels} in queue "
        f"(total estimate ~{format_duration(total)}):"
    ]
    return header + warnings
