"""Plan phase: resolver output -> typed, tiered queue (spec: run-reporting)."""

from __future__ import annotations

import inspect
import sys
import time
from dataclasses import dataclass, field

from aimerge import portage_compat, ui
from aimerge import tiers as tiers_mod
from aimerge.digest import EBUILD_LINE_RE
from aimerge.enrich import format_duration
from aimerge.tiers import Classification, deps_summary, distribution, package_of

# Measured on the live host for the loop AFTER the evidence went into the request
# (change tier-classification-evidence, task 6.4): 36 requests, median 5.9 s, mean
# 11.5 s, max 56.5 s — the long tail is what a total estimate must pay for, so the
# estimate uses the mean. Design's pre-change figure was ~5 s for the bare name.
CLASSIFY_SECONDS_PER_CALL = 11.5


@dataclass
class PlanEntry:
    cpv: str
    tier: int
    tier_source: str
    # "collected" | "unavailable" | "none": whether a host snapshot backed the
    # level (spec: risk-tiers, «Снимок недоступен — классификация не блокируется»)
    tier_evidence: str = "none"


@dataclass
class Plan:
    entries: list[PlanEntry] = field(default_factory=list)

    @property
    def distribution(self):
        return distribution([Classification(e.cpv, e.tier, e.tier_source) for e in self.entries])


# ---------------- evidence, estimate and progress (evidence change D3/D8) -----


def estimate_line(total: int, pending: int, evidence_seconds: float,
                  per_call: float = CLASSIFY_SECONDS_PER_CALL) -> str:
    """The estimate printed before the first model call (spec: progress-logging,
    «Прогресс риск-тирования плана»): what is queued, what still needs the model,
    and what that is expected to cost — including the snapshot work already done."""
    return (f"plan has {total} package(s), {pending} without a cached risk tier "
            f"(~{format_duration(round(pending * per_call))} of model calls at "
            f"~{per_call:.0f}s each, ~{format_duration(round(evidence_seconds))} "
            f"of host evidence already collected)")


def _set_members(context, set_name: str) -> set[str]:
    """@system / @world as category/package names, from the run's own context.
    Returns an empty set when portage will not say: the intersections in the
    aggregate are a bonus, not a dependency (D9)."""
    if context is None:
        return set()
    try:
        return {package_of(atom) for atom in context.set_members(set_name)}
    except (portage_compat.PortageUnavailable, AttributeError):
        return set()


def collect_evidence(cpvs, context=None, *, system_cps=None, in_system=None):
    """Host snapshot per package, one portage read for the whole run (D1).

    Packages settled by a deterministic hint are not in `cpvs` at all: the spec
    says a hint must not trigger the scan. A host without portage (or a portage
    API that stopped cooperating) yields `unavailable` evidence for every package
    instead of an exception (D9)."""
    in_system = in_system or set()
    evidences = {}
    for cpv in cpvs:
        if context is None:
            evidences[cpv] = tiers_mod.unavailable_evidence(
                cpv, in_system=package_of(cpv) in in_system)
            continue
        try:
            state = context.package_use_state(cpv)
            evidence = tiers_mod.PackageEvidence(
                cpv=cpv,
                dependencies=context.depends_on(cpv),
                dependents=context.reverse_deps(package_of(cpv)),
                use_state=state["use"],
                iuse=state["iuse"],
                in_system=package_of(cpv) in in_system,
            )
        except portage_compat.PortageUnavailable:
            evidence = tiers_mod.unavailable_evidence(
                cpv, in_system=package_of(cpv) in in_system)
        evidences[cpv] = evidence
    return evidences


def classify_queue(cpvs, tier_service, *, context=None, system_atoms=None,
                   world_atoms=None, announce=None,
                   per_call: float = CLASSIFY_SECONDS_PER_CALL) -> list[PlanEntry]:
    """Tier a queue: snapshot -> estimate -> classification with progress (D8).

    `announce` is the shared activity channel (stderr); `None` keeps the caller's
    stdout untouched and prints nothing, which is how tests and non-plan callers
    use it. No client means no estimate and no progress lines: the conservative
    fallback stays as silent as it always was (spec: «Модель недоступна — смета
    не врёт»)."""
    cpvs = [cpv for cpv in cpvs]
    in_system = _set_members(context, "system") if system_atoms is None \
        else {package_of(atom) for atom in system_atoms}
    world = _set_members(context, "world") if world_atoms is None \
        else {package_of(atom) for atom in world_atoms}
    # a hint settles the level without the host, so it never joins the scan (spec)
    scanned = [cpv for cpv in cpvs if package_of(cpv) not in tier_service.hints]
    started = time.monotonic()
    evidences = collect_evidence(scanned, context, in_system=in_system)
    evidence_seconds = time.monotonic() - started

    todo = {cpv for cpv in cpvs if tier_service.needs_model(cpv, evidences.get(cpv))}
    if announce is not None and tier_service.client is not None and todo:
        announce(estimate_line(len(cpvs), len(todo), evidence_seconds, per_call))

    known = tier_service.known_levels()
    entries = []
    position = 0
    for cpv in cpvs:
        evidence = evidences.get(cpv)
        summary = None
        if evidence is not None and evidence.available:
            summary = deps_summary(evidence, known_levels=known,
                                   system_cps=in_system, world_cps=world)
        if announce is not None and tier_service.client is not None and cpv in todo:
            position += 1
            announce(f"tiering {position}/{len(todo)} {cpv}")
        cls = tier_service.classify(cpv, in_system_set=package_of(cpv) in in_system,
                                    evidence=evidence, summary=summary)
        entries.append(PlanEntry(cpv=cpv, tier=cls.tier, tier_source=cls.source,
                                 tier_evidence=cls.evidence))
    return entries


def _announce(text: str) -> None:
    """Activity line for the classification loop: stderr, plain, identical in a
    pipe (spec: progress-logging). emerge's stdout is never touched."""
    print(ui.activity(text), file=sys.stderr)


def acquire_context():
    """The run's portage context, or None on a host that will not give one.
    ~0.15 s, built once per process and reused (D1). The CLI calls it once and
    hands the result to the plan builders: a plan built without a context
    classifies by name (D9), which is what tests and foreign hosts get."""
    try:
        return portage_compat.portage_context()
    except portage_compat.PortageUnavailable as exc:
        print(ui.warn(f"tier evidence unavailable: {exc}"), file=sys.stderr)
        return None


def _call_fallback(fallback, emerge_args, tier_service, **extra):
    """Call the resolver-based fallback. Older callables accept only
    (argv, tier_service); the plan-phase ones also take the context and the
    announce channel. Decided from the signature, so a TypeError raised inside a
    real fallback still reaches the caller."""
    try:
        params = inspect.signature(fallback).parameters
    except (TypeError, ValueError):  # builtins and other uninspectable callables
        return fallback(emerge_args, tier_service)
    named = {
        name for name, p in params.items()
        if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY, p.VAR_KEYWORD)
    }
    if not named or not ({"context", "announce"} & named):
        return fallback(emerge_args, tier_service)
    return fallback(emerge_args, tier_service,
                    **{key: value for key, value in extra.items() if key in named})


def build_plan(
    emerge_args: list[str],
    tier_service,
    *,
    parse_opts=portage_compat.parse_emerge_opts,
    load_config=portage_compat.load_emerge_config,
    resolve=portage_compat.resolve,
    system_atoms: set[str] | None = None,
    world_atoms: set[str] | None = None,
    context=None,
    announce=None,
) -> Plan:
    """Fallback queue from a resolver run over the user's own argv (spec:
    run-reporting, design D2/D3). The old `--nodeps`/atom-only call was not an
    honest seam: its altlist was the whole set closure (every entry
    'merge'), not what emerge would merge. Parsing the argv through
    `_emerge.main.parse_opts` and forcing --pretend reproduces emerge's own
    resolution; the queue is the altlist minus already-installed entries."""
    action, opts, files = parse_opts(list(emerge_args))
    opts["--pretend"] = True
    opts["--quiet"] = True
    opts.pop("--ask", None)  # a resolver must never ask (cli drops it too)
    cfg = load_config(action=action, args=files, opts=opts)
    success, graph, _fav = resolve(cfg)
    if not success:
        raise RuntimeError("resolver failed while building plan")
    cpvs = portage_compat.queued_cpvs(graph)
    return Plan(entries=classify_queue(
        cpvs, tier_service, context=context, system_atoms=system_atoms,
        world_atoms=world_atoms, announce=_announce if announce is None else announce))


def _clean_cpv(raw: str) -> str | None:
    """`[sys-libs/zlib-1.3.1:0/1::gentoo]` / `dev-libs/foo-1.2.3  USE=...` -> CPV."""
    token = raw.strip().strip("[]")
    if not token:
        return None
    token = token.split("::")[0].split(":")[0]
    if "/" not in token or not any(c.isdigit() for c in token):
        return None
    return token


def build_plan_from_output(
    output: str,
    emerge_args: list[str],
    tier_service,
    *,
    fallback=build_plan,
    system_atoms: set[str] | None = None,
    world_atoms: set[str] | None = None,
    context=None,
    announce=None,
) -> Plan:
    """Build the merge queue from the already-captured `--pretend` output
    (avoid-double-resolve-in-plan): the plan phase runs emerge --pretend for
    its verbatim display, re-parsing that text avoids a second full resolve.
    Unparseable output (quiet formats, unexpected layouts) falls back to the
    resolver-based build_plan — identical behavior, one resolve later."""
    plain = ui.strip_ansi(output)
    cpvs: list[str] = []
    for m in EBUILD_LINE_RE.finditer(plain):
        cpv = _clean_cpv(m.group(1))
        if cpv and cpv not in cpvs:
            cpvs.append(cpv)
    if not cpvs:
        return _call_fallback(fallback, emerge_args, tier_service,
                              system_atoms=system_atoms, world_atoms=world_atoms,
                              context=context, announce=announce)
    return Plan(entries=classify_queue(
        cpvs, tier_service, context=context, system_atoms=system_atoms,
        world_atoms=world_atoms, announce=_announce if announce is None else announce))
