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
    warnings = [
        ui.paint(
            stream,
            ui.color_sgr(ui.TIER_GRADIENT.get(e.tier)),
            f"  {tier_name(e.tier)}: {e.cpv} — {TIER_WARNING.get(e.tier, 'critical subsystem')}",
        )
        for e in warned
    ]
    if not warnings:
        return []
    total = 0
    for entry in plan.entries:
        secs = estimate(entry.cpv) if estimate else None
        if secs:
            total += secs
    levels = ", ".join(tier_name(t) for t in sorted({e.tier for e in warned}))
    header = [
        f"aimerge doctor: {len(warnings)} package(s) at {levels} in queue "
        f"(total estimate ~{format_duration(total)}):"
    ]
    return header + warnings
