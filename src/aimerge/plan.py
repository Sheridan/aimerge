"""Plan phase: resolver output -> typed, tiered queue (spec: run-reporting)."""

from __future__ import annotations

import inspect
import re
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

from aimerge import portage_compat, ui
from aimerge import tiers as tiers_mod
from aimerge.digest import EBUILD_LINE_RE
from aimerge.enrich import format_duration
from aimerge.tiers import (
    DECLARED_DIR,
    SOURCE_DECLARED,
    SOURCE_OPERATOR,
    Classification,
    deps_summary,
    distribution,
    leaf_rest,
    package_of,
    tier_from_text,
    tier_name,
)

# Measured on the live host for the loop AFTER the evidence went into the request
# (change tier-classification-evidence, task 6.4): 36 requests, median 5.9 s, mean
# 11.5 s, max 56.5 s — the long tail is what a total estimate must pay for, so the
# estimate uses the mean. Design's pre-change figure was ~5 s for the bare name.
CLASSIFY_SECONDS_PER_CALL = 11.5

# Change tier-classification-throughput D3: what one plan may spend on the model
# before it asks. Defaults are the measured shape of a `@world` plan — 90 calls is
# ~17 minutes here, and 600 s is the point where an operator stops waiting on a
# machine they did not sit down to babysit.
DEFAULT_TIER_MAX_CALLS = 90
DEFAULT_TIER_MAX_SECONDS = 600
# D5: measured on the live endpoint, parallelism buys nothing (wall 7.6 s against
# 7.3 s, and four heavy requests at once cost 240 s plus a timeout). The setting
# exists for an endpoint that really does give concurrency.
DEFAULT_TIER_CONCURRENCY = 1

# The prompt of the budget question (D7), in the language the operator is being
# spoken to: the same rule that answers in their language asks in it. Both variants
# name the level vocabulary as tokens, because a token is what survives a copy and a
# paste into the answer. The question is about research, not about consent:
# `consent-dialogue` keeps its single question of its own.
BUDGET_PROMPTS = {
    "English": ('continue classifying? [y] continue · [N] stop · or name a level, '
                'e.g. "rest" or "sys-apps/portage boot": '),
    "Russian": ('продолжать разбор? [y] продолжить · [N] довольно · или назовите '
                'уровень, например "остальное rest" или "sys-apps/portage boot": '),
}
BUDGET_PROMPT = BUDGET_PROMPTS["English"]


def budget_prompt(language: str) -> str:
    return BUDGET_PROMPTS.get(language, BUDGET_PROMPTS["English"])

# What "continue" and "enough" sound like. Deliberately short: anything that is
# neither of these and names no level is asked about again rather than guessed at
# (D9), because a wrong reading here decides levels for hundreds of packages.
_CONTINUE_WORDS = frozenset({
    "y", "yes", "continue", "keep", "go", "on", "d", "да", "д", "дальше", "еще",
    "ещё", "продолжай", "продолжить", "продолжаем", "разбирай",
})
_STOP_WORDS = frozenset({
    "n", "no", "stop", "q", "quit", "exit", "end", "нет", "не", "н", "нельзя",
    "довольно", "хватит", "хватает", "останови", "остановись", "заканчивай",
    "закончить", "стоп",
})

# A package named in free text: `sys-apps/portage`, ``dev-libs/glib-2.84.0``.
_NAMED_PACKAGE_RE = re.compile(r"[A-Za-z0-9._+-]+/[A-Za-z0-9._+-]+")

# What "I did not understand you" sounds like, in the language of the question.
_RETRY_NOTES = {
    "English": {"level": "that reply named no level. ",
                "atom": "no package of this plan matches that name. "},
    "Russian": {"level": "этот ответ не назвал уровень. ",
                "atom": "пакета с таким именем в этом плане нет. "},
}

# Replies that are neither continue, nor stop, nor a level. Asking forever would be
# its own kind of pressure, so after a few tries the loop stops researching.
_MAX_QUESTS = 5


@dataclass
class PlanEntry:
    cpv: str
    tier: int
    tier_source: str
    # "collected" | "unavailable" | "none": whether a host snapshot backed the
    # level (spec: risk-tiers — an unavailable snapshot does not block classification)
    tier_evidence: str = "none"


@dataclass
class Plan:
    entries: list[PlanEntry] = field(default_factory=list)

    @property
    def distribution(self):
        return distribution([Classification(e.cpv, e.tier, e.tier_source) for e in self.entries])


# ------------------------- the ceiling of one loop (D3) ------------------------


class TierBudget:
    """How much model work one plan is allowed (spec: risk-tiers "Model calls are
    bounded by a run ceiling"): a number of calls and a wall clock, either axis off
    at zero.

    The ceiling is *granted*, not fixed: `extend()` adds one more segment of the
    same size, which is what the operator's "continue" means (D7). Time is spent
    only while the loop runs, so a plan that spends an hour in the resolver does not
    start with an exhausted budget."""

    def __init__(self, max_calls: int = DEFAULT_TIER_MAX_CALLS,
                 max_seconds: int = DEFAULT_TIER_MAX_SECONDS, *, clock=time.monotonic):
        self.max_calls = max(0, int(max_calls or 0))
        self.max_seconds = max(0, int(max_seconds or 0))
        self._clock = clock
        self.started = self._clock()
        self.calls = 0
        self.granted_calls = self.max_calls
        self.granted_seconds = self.max_seconds

    @property
    def unlimited(self) -> bool:
        return not self.granted_calls and not self.granted_seconds

    def elapsed(self) -> float:
        return self._clock() - self.started

    def spent(self) -> str | None:
        """Which boundary was reached, or None while there is room."""
        if self.unlimited:
            return None
        if self.granted_calls and self.calls >= self.granted_calls:
            return "calls"
        if self.granted_seconds and self.elapsed() >= self.granted_seconds:
            return "seconds"
        return None

    def room(self) -> int | None:
        """Calls still granted; None when the number of calls is not bounded."""
        if not self.granted_calls:
            return None
        return max(0, self.granted_calls - self.calls)

    def extend(self) -> None:
        """One more segment of the same size, on both axes that are bounded."""
        if self.max_calls:
            self.granted_calls += self.max_calls
        if self.max_seconds:
            self.granted_seconds += self.max_seconds

    def segment(self) -> str:
        """What saying `continue` is worth, in the units the operator was quoted:
        the same segment the question offers, on the axes that are bounded."""
        parts = []
        if self.max_calls:
            parts.append(f"{self.max_calls} more call(s)")
        if self.max_seconds:
            parts.append(f"{format_duration(self.max_seconds)} of model work")
        return ", ".join(parts) or "as long as it takes"


# ---------------- evidence, estimate and progress (evidence change D3/D8) -----


def estimate_line(total: int, pending: int, evidence_seconds: float,
                  per_call: float = CLASSIFY_SECONDS_PER_CALL) -> str:
    """The estimate printed before the first model call (spec: progress-logging
    "Plan risk-tiering progress"): what is queued, what still needs the model, and
    what that is expected to cost — including the snapshot work already done."""
    return (f"plan has {total} package(s), {pending} without a cached risk tier "
            f"(~{format_duration(round(pending * per_call))} of model calls at "
            f"~{per_call:.0f}s each, ~{format_duration(round(evidence_seconds))} "
            f"of host evidence already collected)")


def breakdown_lines(routes: Routes, budget: TierBudget | None,
                    per_call: float = CLASSIFY_SECONDS_PER_CALL) -> list[str]:
    """The two lines that say HOW the plan gets its levels (spec: progress-logging
    "Estimate distinguishes analysis methods"): what is already closed without the
    model, and what the ceiling means for the rest. Silence is honest too — a plan
    the host already knows needs neither line."""
    lines = []
    closed = [(SOURCE_DECLARED, len(routes.declared)), ("hint", len(routes.hint)),
              ("cache", len(routes.cache)), ("heuristic", len(routes.heuristic))]
    named = [f"{count} {label}" for label, count in closed if count]
    if named:
        lines.append("closed before the model: " + ", ".join(named))
    if budget is not None and not budget.unlimited and routes.model:
        bounded = budget.room()
        past_calls = max(0, len(routes.model) - bounded) if bounded is not None else 0
        past_time = bool(budget.granted_seconds
                         and len(routes.model) * per_call > budget.granted_seconds)
        if past_calls or past_time:
            ceiling = ", ".join(filter(None, [
                f"{budget.granted_calls} call(s)" if budget.granted_calls else "",
                format_duration(budget.granted_seconds) if budget.granted_seconds else "",
            ]))
            tail = (f"{past_calls} package(s) sit past it" if past_calls
                    else "the clock runs out before the queue does")
            lines.append(f"the loop stops at {ceiling} of model work; {tail}, and what "
                         "is past it stays conservative unless the operator says otherwise")
    return lines


def preliminary_summary(entries: list[PlanEntry], pending: int, budget: TierBudget,
                        per_call: float = CLASSIFY_SECONDS_PER_CALL) -> list[str]:
    """The preliminary result of the research (spec: progress-logging "Preliminary
    analysis summary"), printed on the boundary — where the operator is asked, and
    where nobody is. Levels are named, never numbered, and the number of packages
    left without a level is said out loud: a plan that was not researched must not
    look like a plan that was."""
    # a conservative fallback is not a research result: counting it as decided would
    # make an unresearched plan look researched in exactly the line that exists to
    # tell the operator it is not
    researched = [entry for entry in entries if entry.tier_source != "fallback"]
    levels = Counter(entry.tier for entry in researched)
    decided = sum(levels.values())
    total = decided + pending
    lines = [(f"classification budget reached — {decided} of {total} package(s) have "
              f"a level, in {format_duration(round(budget.elapsed()))}")]
    lines.append("  so far: " + (", ".join(f"{tier_name(tier)} {count}"
                                           for tier, count in sorted(levels.items()))
                                 or "nothing classified"))
    lines.append(f"  {pending} package(s) still have no level; continuing costs up to "
                 f"{budget.segment()}")
    lines.append("  stopping now leaves them at the conservative level (fail-closed)")
    return lines


def source_counts(entries) -> Counter:
    """How the plan's levels were obtained (spec: risk-tiers "Risk-tier source is
    distinguishable") — the digest line and the run report read the same counts."""
    return Counter(entry.tier_source for entry in entries)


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

    Packages settled by a deterministic hint or declared by the operator are not in
    `cpvs` at all: a hint needs no host, and a declaration is the operator's word,
    not a measurement (spec: risk-tiers — a declared package is not explored). A
    host without portage (or a portage API that stopped cooperating) yields
    `unavailable` evidence for every package instead of an exception (D9)."""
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


# ----------------------- how each package gets its level ----------------------


@dataclass
class Routes:
    """Which way each package of the plan reaches its level, computed once before
    the first model call (spec: progress-logging "Estimate distinguishes analysis
    methods").

    The route is decided up front for the whole plan, so the final distribution
    cannot depend on the order of the loop or on how many calls ran at once (spec:
    risk-tiers "Tier distribution is independent of traversal")."""

    declared: list[str] = field(default_factory=list)
    hint: list[str] = field(default_factory=list)
    cache: list[str] = field(default_factory=list)
    heuristic: dict = field(default_factory=dict)  # cpv -> LeafRule
    model: list[str] = field(default_factory=list)


def _leaf_rule(cpv, context, evidence, in_system):
    """The deterministic leaf rule (D1), and more often its silence: no portage, no
    file list, an unreadable seam or any sign of service, and the package keeps its
    model call. The installed file list is read only for the candidates the earlier
    signs left standing."""
    if context is None or evidence is None or not evidence.available:
        return None
    if evidence.dependents or package_of(cpv) in in_system:
        return None
    reader = getattr(context, "installed_files", None)
    if reader is None:
        return None
    try:
        files = reader(cpv)
    except Exception:  # noqa: BLE001 — a seam that throws is silence, never a `rest`
        return None
    return leaf_rest(evidence.dependents, package_of(cpv) in in_system, files)


def _route(cpvs, tier_service, context, evidences, in_system) -> Routes:
    routes = Routes()
    for cpv in cpvs:
        if tier_service.declared(cpv) is not None:
            routes.declared.append(cpv)
        elif package_of(cpv) in tier_service.hints:
            routes.hint.append(cpv)
        elif tier_service.lookup(cpv, evidences.get(cpv)) is not None:
            routes.cache.append(cpv)
        else:
            rule = _leaf_rule(cpv, context, evidences.get(cpv), in_system)
            if rule is not None:
                routes.heuristic[cpv] = rule
            else:
                routes.model.append(cpv)
    return routes


# -------------------------- the question on the boundary ----------------------


def _named_packages(reply: str, cpvs: list[str]) -> list[str]:
    """The packages of the plan a reply names (`sys-apps/portage`, a full CPV, a
    backtick-quoted atom) — the queue, not only the part still waiting: an operator
    who reads the digest corrects the package they see, whether or not the loop has
    reached it. Empty list: the reply named none, or named something that is not in
    this plan — the caller asks again either way."""
    known = set(cpvs)
    by_cp: dict[str, list[str]] = {}
    for cpv in cpvs:
        by_cp.setdefault(package_of(cpv), []).append(cpv)
    found = []
    for token in _NAMED_PACKAGE_RE.findall(reply or ""):
        token = token.strip("`\"'()[]!.,;:?" + "—")
        if token in known:
            found.append(token)
            continue
        found.extend(by_cp.get(package_of(token), ()))
    seen, ordered = set(), []
    for cpv in found:
        if cpv not in seen:
            seen.add(cpv)
            ordered.append(cpv)
    return ordered


def names_unresolved_package(reply: str, cpvs: list[str]) -> bool:
    """True when the reply names something atom-shaped that no package of this plan
    matches. Such a reply was meant for one package: handing its level to the whole
    remainder would do the opposite of what was asked, so the question is asked
    again instead."""
    if not _NAMED_PACKAGE_RE.search(reply or ""):
        return False
    return not _named_packages(reply, cpvs)


def interpret_reply(reply: str | None, *, language: str, pending: list[str],
                    known: list[str] | None = None) -> tuple[str, int | None, list[str]]:
    """One answer on the boundary (D7/D9) -> `(action, level, packages)`.

    A named level wins over "continue": the operator who says a level has answered
    the question in a stronger sense. `stop` on EOF, ctrl-c, an empty line or a
    refusal; `ask` when nothing was understood, or when the reply addressed a
    package this plan does not contain — aimerge never guesses a level out of a
    reply it cannot read, and never widens an answer about one package to a run."""
    if reply is None:
        return "stop", None, []
    text = reply.strip()
    if not text:
        return "stop", None, []
    level = tier_from_text(text, language)
    if level is not None:
        targets = known if known is not None else pending
        named = _named_packages(text, targets)
        if not named and names_unresolved_package(text, targets):
            return "ask", None, []
        return "declare", level, named
    word = re.split(r"[\s,;.!?]+", text.lower())[0]
    if word in _CONTINUE_WORDS:
        return "continue", None, []
    if word in _STOP_WORDS or text.lower() in _STOP_WORDS:
        return "stop", None, []
    return "ask", None, []


def _declaration_hint(announce, level: int, cpvs: list[str], tiers_dir: str) -> None:
    """D9: an in-run answer dies with the run. The operator gets the exact line and
    the exact file, so keeping it is one edit, not a search through the docs — and
    aimerge never writes there, the line is for the operator to paste."""
    if announce is None or not cpvs:
        return
    path = f"{tiers_dir.rstrip('/')}/{tier_name(level)}/"
    shown = cpvs[0]
    more = f" (+{len(cpvs) - 1} more)" if len(cpvs) > 1 else ""
    announce(f'to keep it, declare it in {path}: "{shown}"{more} — one package per line; '
             "aimerge never writes there")


def _consult_operator(ask, announce, *, language, entries, pending, budget, per_call,
                      tiers_dir, known: list[str] | None = None,
                      tries: int = 0,
                      why: str = "level") -> tuple[str, int | None, list[str]]:
    """The boundary question (D7): preliminary result first, then the question,
    again and again until the answer is readable. `ask is None` (a
    `--noninteractive` run, a pipe) prints the result and stops: the silent path
    stays predictable."""
    for line in preliminary_summary(entries, len(pending), budget, per_call):
        if announce is not None:
            announce(line)
    if ask is None:
        return "stop", None, []
    if tries >= _MAX_QUESTS:
        if announce is not None:
            announce("no readable answer — leaving the rest at the conservative level")
        return "stop", None, []
    note = ""
    if tries:
        # the operator was not understood: say which part was lost, in the language
        # of the question
        notes = _RETRY_NOTES.get(language, _RETRY_NOTES["English"])
        note = notes.get(why, notes["level"])
    reply = ask(note + budget_prompt(language))
    action, level, named = interpret_reply(reply, language=language, pending=pending,
                                           known=known)
    if action == "ask":
        return _consult_operator(
            ask, announce, language=language, entries=entries, pending=pending,
            budget=budget, per_call=per_call, tiers_dir=tiers_dir, known=known,
            tries=tries + 1,
            why="atom" if names_unresolved_package(reply or "", known or pending)
            else "level")
    if action == "declare":
        targets = named or list(pending)
        _declaration_hint(announce, level, targets, tiers_dir)
        closing = not named or len(named) == len(pending)
        return ("declare", level, targets) if closing else ("declare-open", level, targets)
    return action, level, named


def classify_queue(cpvs, tier_service, *, context=None, system_atoms=None,
                   world_atoms=None, announce=None,
                   per_call: float = CLASSIFY_SECONDS_PER_CALL,
                   budget: TierBudget | None = None, ask=None,
                   language: str = "English",
                   concurrency: int = DEFAULT_TIER_CONCURRENCY,
                   tiers_dir: str = DECLARED_DIR) -> list[PlanEntry]:
    """Tier a queue: snapshot -> routes -> estimate -> classification with progress.

    `announce` is the shared activity channel (stderr); `None` keeps the caller's
    stdout untouched and prints nothing, which is how tests and non-plan callers
    use it. No client means no estimate, no progress lines and no ceiling: the
    conservative fallback stays as silent as it always was (spec: progress-logging —
    a model that is unavailable does not make the estimate lie).

    `ask` (D7) is the channel of the boundary question — the same shape as
    `announce`: `None` where nobody can answer, a collector in tests."""
    cpvs = [cpv for cpv in cpvs]
    in_system = _set_members(context, "system") if system_atoms is None \
        else {package_of(atom) for atom in system_atoms}
    world = _set_members(context, "world") if world_atoms is None \
        else {package_of(atom) for atom in world_atoms}
    # a hint and a declaration settle the level without the host, so neither joins
    # the scan (spec: risk-tiers — a declared package is not explored)
    scanned = [cpv for cpv in cpvs
               if package_of(cpv) not in tier_service.hints
               and tier_service.declared(cpv) is None]
    started = time.monotonic()
    evidences = collect_evidence(scanned, context, in_system=in_system)
    evidence_seconds = time.monotonic() - started

    routes = _route(cpvs, tier_service, context, evidences, in_system)
    known = tier_service.known_levels()
    budget = budget if budget is not None else TierBudget()
    # without a client there is nothing to ration: the conservative fallback stays
    # as silent as it has always been
    rationed = tier_service.client is not None
    if announce is not None and rationed and routes.model:
        announce(estimate_line(len(cpvs), len(routes.model), evidence_seconds, per_call))
        for line in breakdown_lines(routes, budget, per_call):
            announce(line)

    decided: dict[str, PlanEntry] = {}

    def classify_one(cpv):
        """One package through the service, with the aggregate its request wants."""
        evidence = evidences.get(cpv)
        summary = None
        if evidence is not None and evidence.available:
            summary = deps_summary(evidence, known_levels=known,
                                   system_cps=in_system, world_cps=world)
        return tier_service.classify(cpv, in_system_set=package_of(cpv) in in_system,
                                     evidence=evidence, summary=summary,
                                     leaf=routes.heuristic.get(cpv))

    def remember(cpv, cls) -> None:
        decided[cpv] = PlanEntry(cpv=cpv, tier=cls.tier, tier_source=cls.source,
                                 tier_evidence=cls.evidence)

    # Everything the host already answers is settled here, in plan order, before the
    # first model call: a deterministic level needs neither a progress line nor a
    # slot of the budget (spec: progress-logging — a full cache hit adds no progress
    # line).
    for cpv in routes.declared + routes.hint + routes.cache + list(routes.heuristic):
        remember(cpv, classify_one(cpv))

    progress = threading.Lock()
    state = {"position": 0}

    def run_model(cpv) -> None:
        with progress:
            state["position"] += 1
            index = state["position"]
            if rationed:
                budget.calls += 1
        if announce is not None and rationed:
            announce(f"tiering {index}/{len(routes.model)} {cpv}")
        remember(cpv, classify_one(cpv))

    pending = [cpv for cpv in routes.model if cpv not in decided]
    while True:
        boundary = budget.spent() if rationed else None
        if boundary is not None:
            batch = []
        elif rationed and concurrency > 1:
            room = budget.room()
            batch = pending if room is None else pending[:room]
            _run_concurrently(batch, run_model, concurrency)
        else:
            # sequential: stop exactly where the boundary falls, including the wall
            # clock running out in the middle of the slice
            batch = []
            for cpv in pending:
                if rationed and budget.spent() is not None:
                    break
                run_model(cpv)
                batch.append(cpv)
        done = set(batch)
        pending = [cpv for cpv in pending if cpv not in done]
        if not pending or not rationed:
            break
        action, level, targets = _consult_operator(
            ask, announce, language=language, entries=list(decided.values()),
            pending=pending, budget=budget, per_call=per_call, tiers_dir=tiers_dir,
            known=cpvs)
        if action == "continue":
            budget.extend()
            continue
        if action in ("declare", "declare-open"):
            # the operator's word for a package they named, even one the loop had
            # already asked the model about: the correction wins for this run, and
            # neither the correction nor a cached level is written from it
            chosen = set(targets)
            for cpv in targets:
                # the ledger wants this row too: a level the operator named is part
                # of the run's answers, signed as theirs (spec: risk-tiers — the
                # operator's word is separated from the model's word)
                tier_service.note(cpv, Classification(
                    package_of(cpv), level, SOURCE_OPERATOR,
                    "named by the operator in this run, not researched", "none"))
                decided[cpv] = PlanEntry(cpv=cpv, tier=level,
                                         tier_source=SOURCE_OPERATOR,
                                         tier_evidence="none")
            pending = [cpv for cpv in pending if cpv not in chosen]
            if action == "declare":
                break
            # one package corrected: the rest of the queue still waits for an answer
            continue
        break

    entries = []
    for cpv in cpvs:
        if cpv in decided:
            entries.append(decided[cpv])
            continue
        cls = tier_service.conservative(cpv, "classification budget reached",
                                        evidences.get(cpv))
        entries.append(PlanEntry(cpv=cpv, tier=cls.tier, tier_source=cls.source,
                                 tier_evidence=cls.evidence))
    return entries


def _run_concurrently(cpvs, run_one, concurrency: int) -> None:
    """The model calls of one batch at once (D5), results identical to one at a time:
    the cache write stays serialized inside `TierService`, and the route of every
    package was decided before the batch, so the outcome cannot depend on the order
    of completion (spec: risk-tiers "Tier distribution is independent of traversal")."""
    if not cpvs:
        return
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        list(pool.map(run_one, cpvs))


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
    (argv, tier_service); the plan-phase ones also take the context, the announce
    channel and the classification options. Decided from the signature, so a
    TypeError raised inside a real fallback still reaches the caller."""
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
    budget: TierBudget | None = None,
    ask=None,
    language: str = "English",
    concurrency: int = DEFAULT_TIER_CONCURRENCY,
    tiers_dir: str = DECLARED_DIR,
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
        world_atoms=world_atoms, announce=_announce if announce is None else announce,
        budget=budget, ask=ask, language=language, concurrency=concurrency,
        tiers_dir=tiers_dir))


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
    budget: TierBudget | None = None,
    ask=None,
    language: str = "English",
    concurrency: int = DEFAULT_TIER_CONCURRENCY,
    tiers_dir: str = DECLARED_DIR,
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
    options = {"system_atoms": system_atoms, "world_atoms": world_atoms,
               "context": context,
               "announce": _announce if announce is None else announce,
               "budget": budget, "ask": ask, "language": language,
               "concurrency": concurrency, "tiers_dir": tiers_dir}
    if not cpvs:
        return _call_fallback(fallback, emerge_args, tier_service, **options)
    return Plan(entries=classify_queue(cpvs, tier_service, **options))
