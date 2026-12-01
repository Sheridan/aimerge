"""The ceiling of one plan, the question on its boundary, and the invariant that
the traversal does not decide levels (change tier-classification-throughput,
tasks 4.1-4.7). Fixtures only: no portage, no live endpoint (design D9)."""

import io
import json
import threading
import time

import pytest
from test_plan_tiering import Collector, FakeClient, FakeContext

from aimerge import gate
from aimerge import plan as plan_mod
from aimerge.enrich import plan_digest
from aimerge.llm import Response
from aimerge.plan import (
    Routes,
    TierBudget,
    breakdown_lines,
    classify_queue,
    interpret_reply,
    preliminary_summary,
)
from aimerge.tiers import PackageEvidence, TierService

# A queue long enough to run into a small ceiling: `app-misc/p<N>-1.0` is neither a
# built-in hint nor a leaf (FakeContext has no `installed_files` seam).
QUEUE = [f"app-misc/p{n}-1.0" for n in range(10)]

_MISSING = object()


class ScriptedClient:
    """Answers with the tier of the package named in the request, so a test can see
    WHICH answer a package got after a batch finished out of order."""

    def __init__(self, tiers=None, seconds_per_call=0.0, clock=None):
        self.tiers = tiers or {}
        self.seconds = seconds_per_call
        self.clock = clock
        self.calls = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.lock = threading.Lock()

    def chat(self, messages, tools=None, temperature=0.2):
        prompt = messages[-1]["content"]
        with self.lock:
            self.calls += 1
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        if self.seconds and self.clock is not None:
            self.clock.advance(self.seconds)
        time.sleep(0.01)  # real blocking, so a batch really overlaps
        tier = next((t for cpv, t in self.tiers.items() if cpv in prompt), 5)
        with self.lock:
            self.in_flight -= 1
        return Response(content=json.dumps({"tier": tier, "reason": "scripted"}))


class Clock:
    """The wall clock of `TierBudget`, turned by the client instead of by waiting."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class Answers(list):
    """An `ask` channel: hands out scripted replies and remembers the questions."""

    def __init__(self, *replies):
        super().__init__(replies)
        self.prompts = []

    def __call__(self, text):
        self.prompts.append(text)
        return self.pop(0) if self else "n"


def service(client=_MISSING, cache=None, declarations=None):
    """A `TierService` over a fake client; `service(client=None)` is a service with
    NO client, which is the shape of a host with no endpoint configured."""
    if client is _MISSING:
        client = FakeClient()
    return TierService(client, cache_path=cache, declarations=declarations)


# ---------------------------------- the budget ---------------------------------


def test_a_budget_is_spent_on_either_axis_and_not_by_default():
    clock = Clock()
    budget = TierBudget(max_calls=3, max_seconds=60, clock=clock)
    assert budget.spent() is None
    budget.calls = 3
    assert budget.spent() == "calls"
    budget.calls = 1
    clock.advance(61)
    assert budget.spent() == "seconds"


def test_zero_on_both_axes_cancels_the_ceiling():
    budget = TierBudget(0, 0)
    assert budget.unlimited and budget.spent() is None and budget.room() is None


def test_continuing_grants_one_more_segment_of_the_same_size():
    budget = TierBudget(max_calls=2, max_seconds=0)
    budget.calls = 2
    assert budget.spent() == "calls" and budget.room() == 0
    budget.extend()
    assert budget.granted_calls == 4 and budget.room() == 2


# --------------------- what the estimate promises (task 4.1) -------------------


def test_the_estimate_says_what_is_closed_without_the_model():
    routes = Routes(declared=["a"], hint=["b", "c"], cache=["d"], heuristic={},
                    model=[f"x-{n}" for n in range(5)])
    lines = breakdown_lines(routes, TierBudget(max_calls=2, max_seconds=0))
    assert lines[0] == "closed before the model: 1 declared, 2 hint, 1 cache"
    # the operator hears how much of the queue the ceiling will NOT research
    assert "the loop stops at 2 call(s) of model work" in lines[1]
    assert "3 package(s) sit past it" in lines[1]


def test_an_estimate_the_clock_cannot_honour_says_so():
    routes = Routes(model=[f"x-{n}" for n in range(20)])
    lines = breakdown_lines(routes, TierBudget(max_calls=0, max_seconds=60), per_call=30.0)
    assert "the clock runs out before the queue does" in lines[0]


def test_a_plan_the_host_already_answers_promises_no_ceiling():
    routes = Routes(cache=[f"x-{n}" for n in range(3)])
    # nothing is left for the model, so the ceiling is not promised to anyone
    assert breakdown_lines(routes, TierBudget(max_calls=1, max_seconds=0)) == \
        ["closed before the model: 3 cache"]


# ------------------- the ceiling stops the loop (task 4.2, 4.3) ----------------


def test_the_ceiling_stops_the_loop_and_the_rest_stays_conservative():
    client = FakeClient()
    entries = classify_queue(QUEUE, service(client, cache=None),
                             budget=TierBudget(max_calls=3, max_seconds=0),
                             announce=Collector())
    assert client.calls == 3
    assert [e.tier_source for e in entries] == \
        ["llm"] * 3 + ["fallback"] * 7
    assert all(e.tier == 1 for e in entries if e.tier_source == "fallback")


def test_the_wall_clock_axis_stops_the_loop_too():
    clock = Clock()
    client = ScriptedClient(seconds_per_call=40.0, clock=clock)
    entries = classify_queue(QUEUE[:5], service(client),
                             budget=TierBudget(max_calls=0, max_seconds=100, clock=clock),
                             announce=Collector())
    # 40 s per call against a 100 s ceiling: the third call started while there was
    # still room, and a request already sent is not thrown away — the boundary is
    # noticed as soon as it has passed
    assert client.calls == 3
    assert [e.tier_source for e in entries] == ["llm"] * 3 + ["fallback"] * 2


def test_the_ceiling_does_not_write_the_unresearched_to_cache(tmp_path):
    cache = tmp_path / "tiers.json"
    classify_queue(QUEUE, service(FakeClient(), cache=cache),
                   budget=TierBudget(max_calls=2, max_seconds=0), announce=Collector())
    records = json.loads(cache.read_text())["entries"]
    assert len(records) == 2
    # the next run resolves the same packages from scratch: no poisoned fallback
    entries = classify_queue(QUEUE[2:], service(FakeClient(), cache=cache),
                             announce=Collector())
    assert [e.tier_source for e in entries] == ["llm"] * 8


def test_no_ceiling_researches_the_whole_queue():
    client = FakeClient()
    entries = classify_queue(QUEUE, service(client), budget=TierBudget(0, 0),
                             announce=Collector())
    assert client.calls == len(QUEUE)
    assert {e.tier_source for e in entries} == {"llm"}


def test_a_plan_without_a_model_is_not_rationed_and_asks_nothing():
    """No client, no ceiling, no question: the conservative fallback is as silent as
    it has always been (spec: progress-logging "Plan risk-tiering progress")."""
    announce = Collector()
    entries = classify_queue(QUEUE[:3], TierService(None, cache_path=None),
                             budget=TierBudget(max_calls=1, max_seconds=0),
                             ask=Answers("y"), announce=announce)
    assert [e.tier_source for e in entries] == ["fallback"] * 3
    assert announce == []


def test_the_unresearched_plan_is_said_out_loud_without_a_question():
    """A `--noninteractive` run has nobody to ask, but it must not look researched."""
    announce = Collector()
    classify_queue(QUEUE, service(FakeClient()), ask=None, announce=announce,
                   budget=TierBudget(max_calls=2, max_seconds=0))
    assert any("classification budget reached" in line for line in announce)
    assert any("8 package(s) still have no level" in line for line in announce)


# ------------------- the summary and the question (task 4.4) -------------------


def test_the_preliminary_summary_names_levels_and_counts_both_halves():
    entries = classify_queue(QUEUE[:4], service(ScriptedClient(
        {"app-misc/p0": 2, "app-misc/p1": 5}), cache=None),
        budget=TierBudget(max_calls=2, max_seconds=0), ask=Answers("n"),
        announce=Collector(), per_call=10.0)
    clock_budget = TierBudget(max_calls=2, max_seconds=0)
    clock_budget.calls = 2
    lines = preliminary_summary(entries, pending=6, budget=clock_budget, per_call=10.0)
    text = "\n".join(lines)
    assert "2 of 8 package(s) have a level" in text
    assert "shell 1" in text and "rest 1" in text
    # levels are named, never numbered (spec: progress-logging)
    assert "tier 2" not in text and "tier 5" not in text
    assert "6 package(s) still have no level" in text
    assert "2 more call(s)" in text


def test_the_boundary_asks_once_per_segment_and_keeps_earlier_levels():
    client = FakeClient()
    ask = Answers("y", "y")
    announce = Collector()
    entries = classify_queue(QUEUE, service(client), budget=TierBudget(max_calls=3,
                                                                       max_seconds=0),
                             ask=ask, announce=announce)
    assert client.calls == 9  # three segments of three
    # the third boundary is the last package: it is still asked, and the answer is
    # "n" — the operator is never quietly left with one package unclassified
    assert len(ask.prompts) == 3
    assert [e.tier_source for e in entries] == ["llm"] * 9 + ["fallback"]
    assert sum(1 for line in announce if "classification budget reached" in line) == 3
    assert ask.prompts[0].startswith("continue classifying?")
    assert "остальное" not in ask.prompts[0]  # English run, English examples


def test_the_question_is_asked_in_the_operator_language():
    ask = Answers("да")
    classify_queue(QUEUE, service(FakeClient()),
                   budget=TierBudget(max_calls=1, max_seconds=0), ask=ask,
                   language="Russian", announce=Collector())
    assert "продолжать разбор?" in ask.prompts[0]
    assert "остальное rest" in ask.prompts[0]


@pytest.mark.parametrize("reply,language,expected", [
    ("y", "English", ("continue", None, [])),
    ("да, продолжай", "Russian", ("continue", None, [])),
    ("n", "English", ("stop", None, [])),
    ("хватит", "Russian", ("stop", None, [])),
    ("", "English", ("stop", None, [])),
    (None, "English", ("stop", None, [])),
    ("остальное rest", "Russian", ("declare", 5, [])),
    ("это boot", "Russian", ("declare", 1, [])),
    ("tier 3", "English", ("declare", 3, [])),
    # a package of the plan is recognized by `cat/pkg` as well as by its CPV
    ("app-misc/p3 это boot", "Russian", ("declare", 1, ["app-misc/p3-1.0"])),
    ("app-misc/p3-1.0 — boot", "Russian", ("declare", 1, ["app-misc/p3-1.0"])),
    # a package outside this plan is not an address: nothing is decided, asked again
    ("dev-libs/glib это boot", "Russian", ("ask", None, [])),
    ("почини пожалуйста", "Russian", ("ask", None, [])),
    ("boot или rest", "English", ("ask", None, [])),
])
def test_a_reply_is_understood_or_asked_about_again(reply, language, expected):
    assert interpret_reply(reply, language=language, pending=QUEUE) == expected


def test_a_level_for_the_rest_closes_the_run_without_further_calls():
    client = FakeClient()
    ask = Answers("остальное rest")
    entries = classify_queue(QUEUE, service(client),
                             budget=TierBudget(max_calls=2, max_seconds=0), ask=ask,
                             announce=Collector())
    assert client.calls == 2
    assert [e.tier_source for e in entries] == ["llm"] * 2 + ["operator"] * 8
    assert all(e.tier == 5 for e in entries if e.tier_source == "operator")
    # the answer is not a measurement: nothing about it enters the cache
    assert all(e.tier_evidence == "none" for e in entries if e.tier_source == "operator")


def test_an_operator_level_never_reaches_the_cache(tmp_path):
    cache = tmp_path / "tiers.json"
    classify_queue(QUEUE, service(FakeClient(), cache=cache),
                   budget=TierBudget(max_calls=1, max_seconds=0),
                   ask=Answers("rest"), announce=Collector())
    records = json.loads(cache.read_text())["entries"]
    assert len(records) == 1
    assert all(record["source"] != "operator" for record in records.values())


def test_a_named_package_is_corrected_and_the_rest_still_waits():
    clock = Clock()
    ask = Answers("sys-apps/portage это boot", "довольно")
    queue = ["sys-apps/portage-2.4.7"] + QUEUE
    entries = classify_queue(queue, service(ScriptedClient(seconds_per_call=5.0,
                                                           clock=clock)),
                             budget=TierBudget(max_calls=0, max_seconds=1, clock=clock),
                             ask=ask, announce=Collector(), language="Russian")
    by_cpv = {e.cpv: e for e in entries}
    portage = by_cpv["sys-apps/portage-2.4.7"]
    # the operator corrected a package the loop had already classified, and the
    # correction wins for this run
    assert (portage.tier, portage.tier_source) == (1, "operator")
    # no other package was touched by that reply
    assert sum(1 for e in entries if e.tier_source == "operator") == 1
    assert sum(1 for e in entries if e.tier_source == "fallback") == len(queue) - 1
    assert len(ask.prompts) == 2


def test_a_level_for_a_package_outside_the_plan_decides_nothing():
    """The operator meant one package; the rest of the run is not theirs to name."""
    ask = Answers("dev-libs/glib это boot", "довольно")
    entries = classify_queue(QUEUE, service(FakeClient()),
                             budget=TierBudget(max_calls=1, max_seconds=0), ask=ask,
                             announce=Collector(), language="Russian")
    assert len(ask.prompts) == 2
    assert "в этом плане нет" in ask.prompts[1]
    assert all(e.tier_source != "operator" for e in entries)


def test_an_unreadable_reply_is_asked_about_and_never_guessed():
    client = FakeClient()
    ask = Answers("мне кажется это слишком рискованно", "n")
    entries = classify_queue(QUEUE, service(client),
                             budget=TierBudget(max_calls=1, max_seconds=0), ask=ask,
                             announce=Collector())
    assert len(ask.prompts) == 2
    assert "named no level" in ask.prompts[1]
    assert all(e.tier_source != "operator" for e in entries)
    assert [e.tier_source for e in entries] == ["llm"] + ["fallback"] * 9


def test_giving_up_on_the_question_costs_nothing_but_the_research():
    announce = Collector()
    entries = classify_queue(QUEUE, service(FakeClient()),
                             budget=TierBudget(max_calls=1, max_seconds=0),
                             ask=Answers(*(["мне кажется рискованно"] * 6)),
                             announce=announce)
    # the loop refuses to wear the operator down, and it refuses to guess
    assert len(announce) and any("no readable answer" in line for line in announce)
    assert [e.tier_source for e in entries] == ["llm"] + ["fallback"] * 9


def test_a_boundary_answer_shows_how_to_keep_it(tmp_path):
    announce = Collector()
    classify_queue(QUEUE, service(FakeClient()),
                   budget=TierBudget(max_calls=1, max_seconds=0),
                   ask=Answers("остальное rest"), announce=announce,
                   tiers_dir=str(tmp_path))
    hint = [line for line in announce if "to keep it" in line]
    assert len(hint) == 1
    assert f"{tmp_path}/rest/" in hint[0]
    assert '"app-misc/p1-1.0" (+8 more)' in hint[0]
    assert "aimerge never writes there" in hint[0]
    assert not (tmp_path / "rest").exists()


# --------------------- the traversal must not decide (task 4.6) ----------------


def test_the_distribution_is_the_same_at_any_concurrency(tmp_path):
    # keyed by category/package: without a portage context the request names the
    # package, and that is the answer the loop must route back to it
    tiers = {cpv.rsplit("-", 1)[0]: (n % 5) + 1 for n, cpv in enumerate(QUEUE)}
    runs = []
    for concurrency, queue in ((1, QUEUE), (4, list(reversed(QUEUE))), (4, QUEUE),
                               (1, list(reversed(QUEUE)))):
        cache = tmp_path / f"cache{concurrency}{len(runs)}.json"
        client = ScriptedClient(tiers)
        entries = classify_queue(queue, service(client, cache=cache),
                                 budget=TierBudget(0, 0), announce=Collector(),
                                 concurrency=concurrency)
        runs.append({e.cpv: (e.tier, e.tier_source) for e in entries})
        records = json.loads(cache.read_text())["entries"]
        assert len(records) == len(QUEUE)
    assert runs[0] == runs[1] == runs[2] == runs[3]


def test_a_batch_really_runs_several_calls_at_once():
    clock = Clock()
    client = ScriptedClient(seconds_per_call=5.0, clock=clock)
    classify_queue(QUEUE, service(client), budget=TierBudget(0, 0),
                   announce=Collector(), concurrency=4)
    assert client.max_in_flight > 1
    assert client.calls == len(QUEUE)


def test_a_batch_never_overspends_the_granted_calls():
    client = ScriptedClient()
    entries = classify_queue(QUEUE, service(client),
                             budget=TierBudget(max_calls=4, max_seconds=0),
                             ask=Answers("n"), announce=Collector(), concurrency=4)
    assert client.calls == 4
    assert sum(1 for e in entries if e.tier_source == "fallback") == 6


# ---------------------------- the digest signs sources -------------------------


def test_a_reply_about_several_packages_becomes_no_level(tmp_path):
    """Regression on the measured batch: an answer that speaks for the whole queue is
    not an answer about this package, and it must not be paid for with a level or a
    cache record (spec: risk-tiers "Package tier is defined by the response about
    that package")."""
    cache = tmp_path / "tiers.json"
    reply = ('{"packages": [{"package": "app-misc/p0-1.0", "tier": 5, "reason": "leaf"}, '
             '{"package": "app-misc/p1-1.0", "tier": 5, "reason": "leaf"}]}')
    entries = classify_queue(["app-misc/p0-1.0"],
                             TierService(FakeClient(reply), cache_path=cache),
                             budget=TierBudget(0, 0), announce=Collector())
    assert (entries[0].tier, entries[0].tier_source) == (1, "fallback")
    assert not cache.exists()


def test_a_buried_answer_is_not_dug_out_either(tmp_path):
    cache = tmp_path / "tiers.json"
    entries = classify_queue(
        ["app-misc/p0-1.0"],
        TierService(FakeClient('{"tier": {"value": 5}, "packages": ["all"]}'),
                    cache_path=cache),
        budget=TierBudget(0, 0), announce=Collector())
    assert entries[0].tier_source == "fallback" and not cache.exists()


def test_a_capped_plan_is_never_read_as_an_autonomous_one():
    """The ceiling may shorten the research, never make an unresearched plan look
    safe: the matrix the CLI asks is the same one, and the fallback level is named in
    its refusal (spec: risk-tiers "Model calls are bounded by a run ceiling")."""
    entries = classify_queue(QUEUE, service(FakeClient()),
                             budget=TierBudget(max_calls=2, max_seconds=0),
                             ask=None, announce=Collector())
    verdict, reason = gate.autonomy_decision(
        {"noninteractive": True},
        gate.Variant(key="merge", title="merge", kind="merge",
                     tiers=tuple(e.tier for e in entries)))
    assert verdict == gate.DENY
    assert "boot" in reason and "tier 1" not in reason


# ---------------------------- the digest signs sources -------------------------


def test_the_digest_says_who_answered_for_each_package():
    entries = [plan_mod.PlanEntry("app-misc/a-1.0", 5, "llm"),
               plan_mod.PlanEntry("app-misc/z-1.0", 3, "llm"),
               plan_mod.PlanEntry("app-misc/b-1.0", 5, "heuristic"),
               plan_mod.PlanEntry("app-misc/y-1.0", 5, "heuristic"),
               plan_mod.PlanEntry("sys-apps/portage-2.4.7", 1, "declared")]
    plan = plan_mod.Plan(entries=entries)
    text = plan_digest(plan, estimate=None, stream=io.StringIO())
    assert "levels by source:" in text
    line = next(line for line in text.splitlines() if "levels by source" in line)
    # the biggest group first: what the operator is being told about
    assert line.index("llm 2") < line.index("declared 1")
    assert "heuristic 2" in line and "llm 2" in line


def test_a_plan_of_one_source_does_not_repeat_itself():
    plan = plan_mod.Plan(entries=[plan_mod.PlanEntry("app-misc/a-1.0", 5, "llm")])
    assert "levels by source" not in plan_digest(plan, estimate=None,
                                                 stream=io.StringIO())


def test_the_result_names_the_unresearched_packages():
    """The consequence, not only the distribution: a plan that ran into the ceiling
    says how many packages sit at the conservative level (spec: progress-logging
    "Estimate distinguishes analysis methods")."""
    plan = plan_mod.Plan(entries=[plan_mod.PlanEntry("app-misc/a-1.0", 3, "llm"),
                                  plan_mod.PlanEntry("app-misc/b-1.0", 1, "fallback"),
                                  plan_mod.PlanEntry("app-misc/c-1.0", 1, "fallback")])
    text = plan_digest(plan, estimate=None, stream=io.StringIO())
    assert "2 pkg(s) were not researched and sit at the conservative level" in text
    researched = plan_mod.Plan(entries=[plan_mod.PlanEntry("app-misc/a-1.0", 3, "llm"),
                                        plan_mod.PlanEntry("app-misc/b-1.0", 5, "cache")])
    assert "were not researched" not in plan_digest(researched, estimate=None,
                                                    stream=io.StringIO())


# ------------------------------- evidence seam --------------------------------


def test_installed_files_are_read_only_for_leaf_candidates():
    class Context(FakeContext):
        def __init__(self):
            super().__init__()
            self.files_read = []

        def reverse_deps(self, cp):
            return ()

        def installed_files(self, cpv):
            self.files_read.append(cpv)
            return ("/usr/bin/tool",)

    context = Context()
    classify_queue(["app-misc/p0-1.0"], service(FakeClient(), cache=None),
                   context=context, announce=Collector(),
                   budget=TierBudget(0, 0))
    assert context.files_read == ["app-misc/p0-1.0"]


def test_a_package_the_cache_closed_is_not_offered_to_the_leaf_rule(tmp_path):
    """A cached level is a measurement of this host and wins over a rule that could
    only relax it; the run that filled the cache is the one that paid for the file
    list."""
    cache = tmp_path / "tiers.json"
    # warmed with the flags the context will report: the cache key is the package
    # plus its USE state, so the second run must match on both
    TierService(FakeClient('{"tier": 2, "reason": "login tool"}'), cache_path=cache)\
        .classify("app-misc/p0-1.0", evidence=PackageEvidence(
            cpv="app-misc/p0-1.0", use_state=("dbus", "pam"), iuse=("dbus", "test")))

    class Context(FakeContext):
        def __init__(self):
            super().__init__()
            self.files_read = []

        def reverse_deps(self, cp):
            return ()

        def installed_files(self, cpv):
            self.files_read.append(cpv)
            return ("/usr/bin/tool",)

    context = Context()
    entries = classify_queue(["app-misc/p0-1.0"], service(FakeClient(), cache=cache),
                             context=context, announce=Collector(),
                             budget=TierBudget(0, 0))
    assert (entries[0].tier, entries[0].tier_source) == (2, "cache")
    assert context.files_read == []  # the cache answered before the rule was asked
