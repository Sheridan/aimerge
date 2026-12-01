"""Estimate and progress of the risk-tier loop, and evidence collection in the
plan phase (change tier-classification-evidence, tasks 2.4 and 5.x)."""

import contextlib

import pytest

from aimerge import plan as plan_mod
from aimerge import portage_compat
from aimerge.llm import Response
from aimerge.plan import (
    CLASSIFY_SECONDS_PER_CALL,
    acquire_context,
    classify_queue,
    collect_evidence,
    estimate_line,
)
from aimerge.tiers import EVIDENCE_UNAVAILABLE, TierService


class FakeClient:
    def __init__(self, reply='{"tier": 5, "reason": "ordinary package"}'):
        self.reply = reply
        self.calls = 0
        self.seen = []

    def chat(self, messages, tools=None, temperature=0.2):
        self.calls += 1
        self.seen.append(messages[-1]["content"])
        return Response(content=self.reply)


class FakeContext:
    """portage_compat.PortageContext shaped enough for the plan phase."""

    def __init__(self, members=None, fail=()):
        self.members = members or {}
        self.fail = set(fail)
        self.asked = []

    def package_use_state(self, cpv):
        self.asked.append(cpv)
        if cpv in self.fail:
            raise portage_compat.PortageUnavailable(f"no metadata for {cpv}")
        return {"cpv": cpv, "use": ("dbus", "pam"), "iuse": ("dbus", "test")}

    def depends_on(self, cpv):
        return ("dev-libs/libffi",)

    def reverse_deps(self, cp):
        return ("app-crypt/gcr-3.41.2",) if cp == "dev-libs/glib" else ()

    def set_members(self, name):
        if name not in self.members:
            raise portage_compat.PortageUnavailable(f"no set @{name}")
        return tuple(self.members[name])


class Collector(list):
    """An announce channel that records what it was told (a plain list is not
    callable, and the plan phase calls its announce)."""

    def __call__(self, text):
        self.append(text)


@pytest.fixture
def announce():
    return Collector()


# ---------------------------- collecting the snapshots ------------------------


def test_collect_evidence_reads_the_context_once_per_package():
    context = FakeContext()
    evidences = collect_evidence(["dev-libs/glib-2.84.0", "app-misc/odd-1.0"], context)
    assert context.asked == ["dev-libs/glib-2.84.0", "app-misc/odd-1.0"]
    glib = evidences["dev-libs/glib-2.84.0"]
    assert (glib.source, glib.dependents, glib.dependencies) == (
        "collected", ("app-crypt/gcr-3.41.2",), ("dev-libs/libffi",))
    assert glib.use_state == ("dbus", "pam") and glib.iuse == ("dbus", "test")


def test_collect_evidence_without_a_context_is_not_an_error():
    evidences = collect_evidence(["app-misc/odd-1.0"], None)
    assert evidences["app-misc/odd-1.0"].source == EVIDENCE_UNAVAILABLE


def test_collect_evidence_marks_a_broken_package_and_moves_on():
    """D9: one unreadable package must not cost the operator the whole run."""
    context = FakeContext(fail=["app-misc/odd-1.0"])
    evidences = collect_evidence(["dev-libs/glib-2.84.0", "app-misc/odd-1.0"], context)
    assert evidences["app-misc/odd-1.0"].source == EVIDENCE_UNAVAILABLE
    assert evidences["dev-libs/glib-2.84.0"].source == "collected"


def test_collect_evidence_knows_the_system_membership():
    context = FakeContext()
    evidences = collect_evidence(["app-misc/odd-1.0"], context,
                                 in_system={"app-misc/odd"})
    assert evidences["app-misc/odd-1.0"].in_system is True


def test_acquire_context_warns_instead_of_raising(tmp_path, capsys, monkeypatch):
    def boom():
        raise portage_compat.PortageUnavailable("no portage here")

    monkeypatch.setattr(portage_compat, "portage_context", boom)
    assert acquire_context() is None
    assert "no portage here" in capsys.readouterr().err


# --------------------------------- estimate ----------------------------------


def test_estimate_line_reports_work_already_done():
    line = estimate_line(total=145, pending=127, evidence_seconds=8.0)
    assert "145 package(s)" in line and "127 without a cached risk tier" in line
    # the estimate speaks in the same measured units the loop actually costs
    assert f"~{CLASSIFY_SECONDS_PER_CALL:.0f}s each" in line
    assert "~8s of host evidence already collected" in line


def test_estimate_is_printed_before_the_first_model_call(announce):
    client = FakeClient()
    svc = TierService(client, cache_path=None)
    classify_queue(["dev-libs/glib-2.84.0", "app-misc/odd-1.0"], svc,
                   context=FakeContext(), announce=announce)
    assert announce[0].startswith("plan has 2 package(s), 2 without a cached risk tier")
    assert client.calls == 2


def test_estimate_counts_only_what_the_cache_cannot_answer(announce, tmp_path):
    cache = tmp_path / "tiers.json"
    context = FakeContext()
    TierService(FakeClient(), cache_path=cache).classify(
        "dev-libs/glib-2.84.0", evidence=collect_evidence(["dev-libs/glib-2.84.0"], context)
        ["dev-libs/glib-2.84.0"])
    client = FakeClient()
    svc = TierService(client, cache_path=cache)
    classify_queue(["dev-libs/glib-2.84.0", "app-misc/odd-1.0"], svc,
                   context=context, announce=announce)
    assert "plan has 2 package(s), 1 without a cached risk tier" in announce[0]
    assert client.calls == 1


def test_a_hint_is_not_part_of_the_scan_or_the_estimate(announce):
    """spec: a deterministic hint must not trigger the snapshot scan."""
    context = FakeContext()
    client = FakeClient()
    svc = TierService(client, cache_path=None)
    entries = classify_queue(["sys-libs/glibc-2.42", "app-misc/odd-1.0"], svc,
                             context=context, announce=announce)
    assert context.asked == ["app-misc/odd-1.0"]
    assert "plan has 2 package(s), 1 without a cached risk tier" in announce[0]
    assert [e.tier for e in entries] == [1, 5]
    assert entries[0].tier_source == "hint"
    assert client.calls == 1


# --------------------------------- progress ----------------------------------


def test_one_progress_line_per_model_call(announce):
    client = FakeClient()
    svc = TierService(client, cache_path=None)
    classify_queue(["dev-libs/glib-2.84.0", "app-misc/odd-1.0", "app-misc/other-1.0"], svc,
                   context=FakeContext(), announce=announce)
    progress = [line for line in announce if line.startswith("tiering ")]
    assert progress == ["tiering 1/3 dev-libs/glib-2.84.0",
                        "tiering 2/3 app-misc/odd-1.0",
                        "tiering 3/3 app-misc/other-1.0"]


def test_a_fully_cached_plan_is_silent(announce, tmp_path):
    cache = tmp_path / "tiers.json"
    context = FakeContext()
    cpvs = ["dev-libs/glib-2.84.0", "app-misc/odd-1.0"]
    TierService(FakeClient(), cache_path=cache).classify(
        cpvs[0], evidence=collect_evidence([cpvs[0]], context)[cpvs[0]])
    TierService(FakeClient(), cache_path=cache).classify(
        cpvs[1], evidence=collect_evidence([cpvs[1]], context)[cpvs[1]])

    class NeverCalled:
        def chat(self, *a, **kw):
            raise AssertionError("the cache must have closed this plan")

    entries = classify_queue(cpvs, TierService(NeverCalled(), cache_path=cache),
                             context=context, announce=announce)
    assert announce == []
    assert [e.tier_source for e in entries] == ["cache", "cache"]


def test_no_model_means_no_estimate_and_no_progress(announce, capsys):
    entries = classify_queue(["app-misc/odd-1.0"], TierService(None, cache_path=None),
                             context=FakeContext(), announce=announce)
    assert announce == []
    assert [(e.tier, e.tier_source) for e in entries] == [(1, "fallback")]
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_evidence_state_reaches_the_plan_entry(announce):
    context = FakeContext(fail=["app-misc/odd-1.0"])
    entries = classify_queue(["dev-libs/glib-2.84.0", "app-misc/odd-1.0"],
                             TierService(FakeClient(), cache_path=None),
                             context=context, announce=announce)
    assert [e.tier_evidence for e in entries] == ["collected", "unavailable"]


def test_announce_none_prints_nothing(capsys):
    classify_queue(["app-misc/odd-1.0"], TierService(FakeClient(), cache_path=None),
                   context=FakeContext(), announce=None)
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


# --------------------------- the real announce channel ------------------------


def test_activity_lines_go_to_stderr_only(capsys):
    """Task 5.3: emerge's stdout is untouched — the loop talks on stderr."""
    classify_queue(["app-misc/odd-1.0", "app-misc/other-1.0"],
                   TierService(FakeClient(), cache_path=None),
                   context=FakeContext(), announce=plan_mod._announce)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("aimerge: plan has 2 package(s)")
    assert "aimerge: tiering 2/2 app-misc/other-1.0" in captured.err


def test_stdout_redirected_to_a_file_stays_empty(tmp_path, capsys):
    """The mutation run passes emerge's stdout through; the tiering loop must not
    put a single byte there (spec: progress-logging "Plan risk-tiering progress")."""
    log = tmp_path / "emerge-stdout.txt"
    with log.open("w") as handle, contextlib.redirect_stdout(handle):
        classify_queue(["app-misc/odd-1.0", "app-misc/other-1.0"],
                       TierService(FakeClient(), cache_path=None),
                       context=FakeContext(), announce=plan_mod._announce)
    assert log.read_text() == ""
    assert "tiering 1/2" in capsys.readouterr().err


def test_build_plan_from_output_threads_context_and_announce(announce, tmp_path):
    output = ("These are the packages that would be merged, in order:\n"
              "[ebuild   U    ] [dev-libs/glib-2.84.0:0::gentoo] USE=\"dbus\" 1 KiB\n"
              "[ebuild   N    ] [app-misc/odd-1.0::gentoo] 0 KiB\n")
    context = FakeContext(members={"system": ["app-misc/odd"],
                                   "world": ["app-crypt/gcr"]})
    client = FakeClient()
    plan = plan_mod.build_plan_from_output(output, ["-uDN", "@world"],
                                           TierService(client, cache_path=None),
                                           context=context, announce=announce)
    assert [e.cpv for e in plan.entries] == ["dev-libs/glib-2.84.0", "app-misc/odd-1.0"]
    # @system/@world membership came from the context, so the aggregate could
    # name the intersections instead of counting them
    assert "among them in @world: app-crypt/gcr" in client.seen[0]
    assert "Package is a member of @system." in client.seen[1]
    assert len(announce) == 3


def test_legacy_two_argument_fallback_still_works(tmp_path):
    """Old callables take (argv, service) only; the plan phase must not break them."""
    calls = []

    def fallback(argv, service):
        calls.append(argv)
        return "sentinel"

    result = plan_mod.build_plan_from_output("nothing parseable", ["-p", "x"],
                                             TierService(None, cache_path=None),
                                             fallback=fallback, context=FakeContext(),
                                             announce=lambda text: None)
    assert result == "sentinel" and calls == [["-p", "x"]]
