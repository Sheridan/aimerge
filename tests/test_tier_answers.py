"""The aggregate of one run's risk-level answers (change tier-answer-aggregate).

Two things are pinned here. The document: one file per run, every package with its
level, the way the level was obtained and the text that justified it, cut from the
`rest` end when the context is short. And the isolation invariant: whatever the
classifier exchanged with the model — the request, the reasoning, the raw answer —
stays out of the aggregate, out of the consent dialogue and out of the agent's tool
history, whatever `-v` prints to stderr.
"""

import io
import json
from pathlib import Path

import pytest

from aimerge import state, tiers
from aimerge.agent import IncidentAgent
from aimerge.config import Config
from aimerge.consent import (
    TIER_ANSWERS_MARKER,
    ConsentDialogue,
    MenuSpec,
    build_analysis_messages,
    touches_levels,
)
from aimerge.digest import post_run_digest
from aimerge.enrich import plan_digest
from aimerge.flags import Mode
from aimerge.incident import with_tier_answers
from aimerge.llm import LLMClient, Response
from aimerge.plan import Plan, PlanEntry
from aimerge.sandbox import Sandbox
from aimerge.tiers import (
    DETERMINISTIC_SOURCES,
    PackageEvidence,
    TierService,
    answer_document,
    answers_block,
    cap_answers,
    strict_slice,
    unavailable_evidence,
)

JUNK = "LET_ME_THINK_OUT_LOUD"
REASONING = "HMM_I_SHOULD_REASON_ABOUT_THIS_IN_PUBLIC"


class ScriptedClient:
    """One canned answer per call, with the request kept for the isolation checks."""

    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.requests = []

    def chat(self, messages, tools=None, temperature=0.2):
        self.requests.append(list(messages))
        if self.error:
            raise self.error
        return self.answer


def _leaky_answer():
    """A model that wrapped its JSON in prose and thought out loud on the way."""
    return Response(
        content=f"{JUNK} here is my analysis\n{{\"tier\": 4, \"reason\": \"a plain tool\"}}\n"
                f"that is all, {JUNK}",
        reasoning=REASONING,
    )


def _row(cpv, cp, tier, source, reason="because", **extra):
    row = {"cpv": cpv, "cp": cp, "tier": tier, "tier_name": tiers.tier_name(tier),
           "source": source, "evidence": "collected", "reason": reason, "why": {}}
    row.update(extra)
    return row


# ------------------------------- the document ---------------------------------


def test_document_orders_levels_from_strict_to_rest():
    doc = answer_document([
        _row("app-editors/vim-9.1", "app-editors/vim", 5, "llm"),
        _row("sys-apps/portage-3.0.60", "sys-apps/portage", 2, "cache"),
        _row("sys-libs/glibc-2.42", "sys-libs/glibc", 1, "hint"),
        _row("dev-libs/glib-2.84.0", "dev-libs/glib", 3, "llm"),
    ], run_id="r1", generated="2026-11-30T00:00:00+0000")
    assert [p["tier"] for p in doc["packages"]] == [1, 2, 3, 5]
    assert doc["version"] == tiers.ANSWER_DOC_VERSION and doc["run_id"] == "r1"
    assert doc["truncated"] is False and doc["dropped"] == 0


def test_document_row_carries_level_source_reason_and_evidence(tmp_path):
    svc = TierService(ScriptedClient(_leaky_answer()), cache_path=tmp_path / "tiers.json")
    evidence = PackageEvidence(
        cpv="dev-libs/glib-2.84.0", dependencies=("dev-libs/libffi-3.4",),
        dependents=("x11-libs/cairo-1.18", "gnome-base/gvfs-1.54"),
        iuse=("dbus", "fam", "test"), use_state=("dbus",), in_system=False)
    svc.classify("dev-libs/glib-2.84.0", evidence=evidence,
                 summary=tiers.deps_summary(evidence))
    row = svc.ledger()[0]
    assert (row["cp"], row["cpv"], row["tier"], row["tier_name"]) == (
        "dev-libs/glib", "dev-libs/glib-2.84.0", 4, "display")
    assert row["source"] == "llm" and row["evidence"] == "collected"
    assert row["reason"] == "a plain tool"
    assert row["answer"] == {"tier": 4, "reason": "a plain tool"}
    # the compressed proof, not the whole graph: counts plus what touches the sets
    assert row["why"]["dependents"] == 2 and row["why"]["dependencies"] == 1
    assert row["why"]["enabled_flags"] == 1 and row["why"]["in_system_set"] is False


def test_cached_answer_of_an_earlier_run_is_not_nameless(tmp_path):
    """(spec: risk-tiers "Classification response forms a run aggregate") — a level
    read from the cache answers a "why" even though no model spoke in this run."""
    cache = tmp_path / "tiers.json"
    TierService(ScriptedClient(_leaky_answer()),
                cache_path=cache).classify("dev-libs/glib-2.84.0")
    later = TierService(None, cache_path=cache)  # no client at all
    cls = later.classify("dev-libs/glib-2.84.0")
    assert cls.source == "cache"
    row = later.ledger()[0]
    assert row["reason"] == "a plain tool"
    assert row["answer"] == {"tier": 4, "reason": "a plain tool"}
    assert row["obtained"] == "llm" and row["deterministic"] is False


def test_rule_written_cache_entry_is_not_quoted_as_a_model_opinion(tmp_path):
    cache = tmp_path / "tiers.json"
    evidence = unavailable_evidence("app-misc/thing-1.0")
    TierService(None, cache_path=cache)._store(
        "app-misc/thing", 5, "leaf package with no dependents",
        evidence=evidence, source=tiers.SOURCE_HEURISTIC)
    later = TierService(None, cache_path=cache)
    later.classify("app-misc/thing-1.0", evidence=evidence)
    row = later.ledger()[0]
    assert row["source"] == "cache" and row["obtained"] == "heuristic"
    assert row["deterministic"] is True and "answer" not in row


@pytest.mark.parametrize("source", sorted(DETERMINISTIC_SOURCES))
def test_deterministic_levels_are_marked_and_carry_no_answer(source, tmp_path):
    """(spec: risk-tiers "Classification response forms a run aggregate")."""
    svc = TierService(None, cache_path=tmp_path / "tiers.json")
    if source == tiers.SOURCE_HINT:
        cls = svc.classify("sys-libs/glibc-2.42")
    elif source == tiers.SOURCE_HEURISTIC:
        cls = svc.classify("app-misc/small-1.0",
                           leaf=tiers.LeafRule(5, "no dependents, no service traces"))
    elif source == tiers.SOURCE_OPERATOR:
        cls = svc.note("app-misc/small-1.0", tiers.Classification(
            "app-misc/small", 5, source, "named by the operator", "none"))
    elif source == tiers.SOURCE_DECLARED:
        declarations = tmp_path / "tiers" / "rest"
        declarations.mkdir(parents=True)
        (declarations / "manual").write_text("app-misc/small\n")
        svc = TierService(None, cache_path=tmp_path / "other.json",
                          declarations=tiers.read_declarations(tmp_path / "tiers"))
        cls = svc.classify("app-misc/small-1.0")
    else:
        cls = svc.conservative("app-misc/small-1.0", "classification budget reached")
    assert cls.source == source
    row = svc.ledger()[-1]
    assert row["deterministic"] is True and "answer" not in row
    assert row["source"] == source and row["reason"]


def test_conservative_row_says_why_it_was_not_researched(tmp_path):
    svc = TierService(None, cache_path=tmp_path / "tiers.json")
    svc.conservative("app-misc/small-1.0", "classification budget reached")
    row = svc.ledger()[0]
    assert row["tier"] == 1 and row["tier_name"] == "boot"
    assert "classification budget reached" in row["reason"]


def test_ledger_keeps_one_row_per_package_and_survives_a_repeat(tmp_path):
    svc = TierService(ScriptedClient(_leaky_answer()), cache_path=tmp_path / "tiers.json")
    svc.classify("dev-libs/glib-2.84.0")
    svc.classify("dev-libs/glib-2.84.0")  # now a cache hit
    rows = svc.ledger()
    assert len(rows) == 1 and rows[0]["source"] == "cache"


def test_document_of_an_unclassified_run_is_empty_and_legal():
    """A run that classified nothing leaves an empty document, and reading such a
    run is not damage (spec: run-reporting "Level justifications as a run artifact")."""
    doc = answer_document([], run_id="r0", generated="2026-11-30T00:00:00+0000")
    assert doc["packages"] == [] and doc["dropped"] == 0
    assert cap_answers(doc, 10)["truncated"] is False


# --------------------------------- capping ------------------------------------


def _big_doc(n=6):
    rows = [_row(f"app-misc/pkg{i}-1.0", f"app-misc/pkg{i}", 5 if i else 1, "llm",
                 reason="x" * 200) for i in range(n)]
    # level 1 first, then `rest`: what the document's own sort produces
    return answer_document(sorted(rows, key=lambda r: r["tier"]), run_id="r1",
                           generated="2026-11-30T00:00:00+0000")


def test_capping_drops_whole_packages_from_the_rest_end():
    doc = _big_doc()
    budget = len(json.dumps(doc, ensure_ascii=False).encode()) - 100
    capped = cap_answers(doc, budget)
    assert capped["truncated"] is True and capped["dropped"] >= 1
    assert len(json.dumps(capped, ensure_ascii=False).encode()) <= budget
    # whole rows only, and the strict end stayed
    assert {p["cp"] for p in capped["packages"]} <= {p["cp"] for p in doc["packages"]}
    assert capped["packages"][0]["tier"] == 1
    assert "x" * 50 in json.dumps(capped["packages"][-1])  # never a cut-off row


def test_capping_keeps_every_strict_row_and_cuts_the_safe_tail():
    doc = answer_document([
        _row("sys-libs/glibc-2.42", "sys-libs/glibc", 1, "hint", reason="a" * 60),
        _row("sys-apps/portage-3.0.60", "sys-apps/portage", 2, "cache", reason="b" * 60),
    ] + [_row(f"app-editors/vim{i}-9.1", f"app-editors/vim{i}", 5, "llm", reason="c" * 200)
         for i in range(8)], run_id="r1", generated="2026-11-30T00:00:00+0000")
    capped = cap_answers(doc, 700)
    kept = [(p["cp"], p["tier"]) for p in capped["packages"]]
    assert ("sys-libs/glibc", 1) in kept and ("sys-apps/portage", 2) in kept
    assert all(tier == 5 for _, tier in kept if tier != 1 and tier != 2)
    assert capped["dropped"] == 8 - sum(1 for _, tier in kept if tier == 5)


def test_answers_block_points_at_the_full_document_when_capped():
    path = "/var/lib/aimerge/runs/r1/tier-answers.json"
    block = answers_block(_big_doc(), 400, path)
    assert block.endswith(f"[capped; full text: {path}]")
    body = json.loads(block.split("\n[capped")[0])
    assert body["truncated"] is True and body["dropped"] >= 1


def test_answers_block_is_plain_json_within_budget():
    block = answers_block(_big_doc(), 100_000, "/x/tier-answers.json")
    assert "[capped" not in block
    assert json.loads(block)["truncated"] is False


def test_no_budget_left_still_says_what_is_missing():
    path = "/var/lib/aimerge/runs/r1/tier-answers.json"
    block = answers_block(_big_doc(), 0, path)
    body = json.loads(block.split("\n[capped")[0])
    assert body["packages"] == [] and body["truncated"] is True
    assert path in block


# ----------------------------- the strict slice --------------------------------


def test_strict_slice_names_only_levels_above_rest_and_caps_the_listing():
    doc = answer_document(
        [_row(f"sys-libs/keep{i}-1", f"sys-libs/keep{i}", 1, "llm", reason="needed")
         for i in range(14)]
        + [_row("app-editors/vim-9.1", "app-editors/vim", 5, "llm", reason="a tool")],
        run_id="r1", generated="2026-11-30T00:00:00+0000")
    excerpt = strict_slice(doc, cap_rows=3, path="/x/tier-answers.json")
    lines = excerpt.splitlines()
    assert len(lines) == 4  # three rows plus the fold
    assert "sys-libs/keep0" in lines[0] and "(llm)" in lines[0]
    assert "app-editors/vim" not in excerpt
    assert "11 more package(s)" in lines[-1] and "/x/tier-answers.json" in lines[-1]


def test_strict_slice_is_empty_when_nothing_was_interesting():
    doc = answer_document([_row("app-editors/vim-9.1", "app-editors/vim", 5, "llm")],
                          run_id="r1", generated="2026-11-30T00:00:00+0000")
    assert strict_slice(doc, path="/x") == ""


def test_incident_carries_the_path_and_a_slice_never_the_document():
    doc = answer_document([_row("sys-libs/glibc-2.42", "sys-libs/glibc", 1, "hint",
                                reason="deterministic nomenclature"),
                           _row("app-editors/vim-9.1", "app-editors/vim", 5, "llm")],
                          run_id="r1", generated="2026-11-30T00:00:00+0000")
    inc = with_tier_answers({"class": "compile"}, doc, "/x/tier-answers.json")
    assert inc["tier_answers_path"] == "/x/tier-answers.json"
    assert "sys-libs/glibc" in inc["tier_answers"]
    assert "app-editors/vim" not in inc["tier_answers"]
    assert json.dumps(inc, ensure_ascii=False).count("deterministic nomenclature") == 1


@pytest.mark.parametrize("doc", [None, answer_document([], generated="t")])
def test_incident_of_a_run_without_answers_is_untouched(doc):
    """A run with nothing to say about levels keeps the incident it always had —
    no empty field, no changed prompt, no error."""
    inc = {"class": "compile", "returncode": 1}
    assert with_tier_answers(dict(inc), doc, None) == inc


# ------------------------------ the isolation ---------------------------------


def test_reasoning_and_prose_never_reach_the_document(tmp_path):
    """(spec: risk-tiers "Classification is isolated from the shared context") — the
    row carries the parsed answer, nothing of what the model wrapped around it."""
    svc = TierService(ScriptedClient(_leaky_answer()), cache_path=tmp_path / "tiers.json")
    svc.classify("dev-libs/glib-2.84.0")
    text = json.dumps(answer_document(svc.ledger(), run_id="r1"), ensure_ascii=False)
    assert JUNK not in text and REASONING not in text
    assert "here is my analysis" not in text
    assert json.loads(text)["packages"][0]["answer"] == {"tier": 4, "reason": "a plain tool"}


def test_classification_request_stays_out_of_the_aggregate(tmp_path):
    svc = TierService(ScriptedClient(_leaky_answer()), cache_path=tmp_path / "tiers.json")
    svc.classify("dev-libs/glib-2.84.0")
    request = svc.client.requests[0][-1]["content"]
    assert request.startswith("Classify package: dev-libs/glib")
    text = json.dumps(answer_document(svc.ledger()), ensure_ascii=False)
    assert request not in text and "Classify package:" not in text


def test_the_incident_agent_sees_the_slice_and_no_classifier_chatter(tmp_path):
    """The invariant, not a side effect of a call shape (D5): the only tier text in
    the agent's tool cycle is the document's strict end."""
    classifier = ScriptedClient(_leaky_answer())
    svc = TierService(classifier, cache_path=tmp_path / "tiers.json")
    svc.classify("dev-libs/glib-2.84.0")
    svc.classify("sys-apps/portage-3.0.60")
    doc = answer_document(svc.ledger(), run_id="r1", generated="2026-11-30T00:00:00+0000")
    answers_path = "/var/lib/aimerge/runs/r1/tier-answers.json"

    class Seeing(ScriptedClient):
        def chat(self, messages, tools=None, temperature=0.2):
            self.requests.append(list(messages))
            return Response(content="PROPOSAL: retry the merge")

    agent_client = Seeing([])
    incident = {
        "class": "compile", "returncode": 1, "argv": ["emerge", "dev-libs/glib"],
        "stderr_tail": "cc: error: something broke",
        "tier_answers_path": answers_path,
        "tier_answers": strict_slice(doc, path=answers_path),
    }
    IncidentAgent(agent_client, Sandbox(roots=()), rules="R", max_rounds=1).propose(incident)
    sent = json.dumps(agent_client.requests, ensure_ascii=False)
    assert answers_path in sent and "dev-libs/glib" in sent
    for marker in (JUNK, REASONING, "Classify package:", tiers.CLASSIFY_SYSTEM):
        assert marker not in sent


def test_verbose_dump_is_noisy_and_the_document_is_identical(monkeypatch, tmp_path):
    """(spec: risk-tiers "Classification is isolated from the shared context") — `-v`
    prints the request; the document and what the model is shown afterwards do not
    change."""
    reply = {"choices": [{"message": {
        "content": f"{JUNK}\n{{\"tier\": 3, \"reason\": \"network daemon\"}}",
        "reasoning_content": REASONING}, "finish_reason": "stop"}]}

    class StubHTTP(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def stub_urlopen(req, timeout=None):
        return StubHTTP(json.dumps(reply).encode())

    from aimerge import llm as llm_mod
    monkeypatch.setattr(llm_mod.urllib.request, "urlopen", stub_urlopen)
    cfg = Config(endpoint="http://x/v1", model="m")

    def run(verbose):
        buf = io.StringIO()
        client = LLMClient(cfg, verbose=verbose, stream=buf)
        svc = TierService(client, cache_path=tmp_path / f"tiers-{verbose}.json")
        svc.classify("net-misc/dhcpcd-10.1.0")
        return buf.getvalue(), answer_document(svc.ledger(), generated="fixed")

    loud, loud_doc = run(True)
    _quiet, quiet_doc = run(False)
    assert "Classify package: net-misc/dhcpcd" in loud
    assert REASONING not in json.dumps(loud_doc, ensure_ascii=False)
    assert loud_doc == quiet_doc  # byte for byte: -v changes stdout, never the document
    block = answers_block(loud_doc, 8_000, "/x/tier-answers.json")
    assert JUNK not in block and REASONING not in block


# ------------------------------ consent dialogue -------------------------------

DOC = answer_document([
    _row("app-editors/vim-9.1", "app-editors/vim", 5, "llm", reason="a plain editor",
         answer={"tier": 5, "reason": "a plain editor"}),
    _row("sys-libs/glibc-2.42", "sys-libs/glibc", 1, "hint", reason="deterministic nomenclature"),
], run_id="r1", generated="2026-11-30T00:00:00+0000")
BLOCK = json.dumps(DOC, ensure_ascii=False)

MERGE_SPEC = MenuSpec(key="merge", title="merge the queue", kind="merge")


class DialogueClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, messages, tools=None, **kw):
        self.requests.append((list(messages), tools))
        reply = self.replies.pop(0)
        return Response(json.dumps({"comment": reply, "order": []}))


def test_analysis_messages_wrap_the_document_as_untrusted():
    msgs = build_analysis_messages([MERGE_SPEC], "почему vim rest?", language="Russian",
                                   tier_answers=BLOCK)
    user = msgs[1]["content"]
    assert "TIER ANSWERS:" in user
    assert "source=tier-answers" in user
    assert "a plain editor" in user and "deterministic nomenclature" in user
    assert "TIER ANSWERS" in msgs[0]["content"]  # the model is told what to do with it


def test_analysis_messages_without_a_document_read_as_before():
    msgs = build_analysis_messages([MERGE_SPEC], "merge it")
    assert "TIER ANSWERS" not in msgs[1]["content"]


@pytest.mark.parametrize(("text", "expected"), [
    ("почему у app-editors/vim такой уровень", True),
    ("what is the reason for glibc being boot", True),
    ("обоснуй уровень для sys-libs/glibc", True),
    ("app-editors/vim", True),
    ("1", False),
    ("merge the queue", False),
])
def test_touches_levels(text, expected):
    language = "Russian" if any("а" <= ch <= "я" for ch in text) else "English"
    assert touches_levels(text, language) is expected


def test_dialogue_answers_a_level_question_from_the_document():
    client = DialogueClient(["vim is rest: a plain editor, from the model"])
    dlg = ConsentDialogue(client, tier_answers=BLOCK)
    comment, _ = dlg.analyze("почему у app-editors/vim такой уровень?", [MERGE_SPEC])
    assert comment.startswith("vim is rest")
    user = client.requests[0][0][1]["content"]
    assert TIER_ANSWERS_MARKER in user and "a plain editor" in user
    # one document per round: the block appears once, not once per package
    assert user.count(TIER_ANSWERS_MARKER) == 1


def test_dialogue_leaves_an_unrelated_round_undocumented():
    client = DialogueClient(["ok"])
    dlg = ConsentDialogue(client, tier_answers=BLOCK)
    dlg.analyze("merge the queue", [MERGE_SPEC])
    assert TIER_ANSWERS_MARKER not in client.requests[0][0][1]["content"]


def test_dialogue_sends_the_document_once_not_once_per_round():
    client = DialogueClient(["vim is rest", "glibc is boot because nomenclature"])
    dlg = ConsentDialogue(client, tier_answers=BLOCK)
    dlg.analyze("почему vim rest?", [MERGE_SPEC])
    dlg.analyze("а glibc?", [MERGE_SPEC])
    # the second request still carries it — in the history of the first round, once
    assert sum(TIER_ANSWERS_MARKER in str(m.get("content") or "")
               for m in client.requests[1][0]) == 1


def test_dialogue_resends_once_the_history_compressed_the_round_away():
    client = DialogueClient(["vim is rest", "noted", "noted",
                             "glibc is boot: deterministic nomenclature"])
    dlg = ConsentDialogue(client, tier_answers=BLOCK)
    dlg.HISTORY_BUDGET = 400  # three rounds of history is already a digest
    dlg.analyze("почему vim rest?", [MERGE_SPEC])           # carried the document
    dlg.analyze("padding question that fills the history", [MERGE_SPEC])
    dlg.analyze("one more padding question for good measure", [MERGE_SPEC])
    dlg.analyze("а glibc почему boot?", [MERGE_SPEC])       # the round in question
    digest = client.requests[3][0][1]
    assert digest["role"] == "system" and "EARLIER CONSENT ROUNDS" in digest["content"]
    # the digest condensed the level question without the document it carried
    assert TIER_ANSWERS_MARKER not in digest["content"]
    assert "vim is rest" in digest["content"]
    # and the compressed round is where the document stopped counting: it rides again
    current = client.requests[3][0][-1]
    assert current["role"] == "user" and TIER_ANSWERS_MARKER in current["content"]
    assert "a plain editor" in current["content"]
    assert "deterministic nomenclature" in current["content"]


def test_dialogue_without_a_document_is_unchanged():
    client = DialogueClient(["fine"])
    dlg = ConsentDialogue(client)
    comment, order = dlg.analyze("merge it", [MERGE_SPEC])
    assert (comment, order) == ("fine", [])
    assert TIER_ANSWERS_MARKER not in json.dumps(client.requests, ensure_ascii=False)


# --------------------------------- reporting ----------------------------------


def _run(**kw):
    run = state.new_run(["emerge", "-uDN", "@world"], Mode())
    run.run_id = "r1"
    for key, value in kw.items():
        setattr(run, key, value)
    return run


def test_run_artifacts_share_one_helper_and_one_directory(tmp_path):
    run = _run()
    plan_path = state.write_run_artifact(run, str(tmp_path), state.PLAN_ARTIFACT, "plan text")
    answers = state.write_run_artifact(run, str(tmp_path), state.ANSWERS_ARTIFACT, BLOCK)
    assert plan_path == str(tmp_path / "r1" / "plan-output.txt")
    assert answers == state.tier_answers_artifact_path(run, str(tmp_path))
    assert Path(answers).read_text() == BLOCK
    doc = json.loads(Path(answers).read_text())
    assert doc["packages"][0]["cp"] == "sys-libs/glibc"


def test_answers_path_round_trips_through_the_run_file(tmp_path):
    run = _run(tier_answers="/var/lib/aimerge/runs/r1/tier-answers.json")
    state.save_run(run, str(tmp_path))
    loaded = state.load_run(run.run_id, str(tmp_path))
    assert loaded.tier_answers.endswith("tier-answers.json")


def test_run_from_before_the_field_reads_with_no_answers(tmp_path):
    """An older run file carries no `tier_answers` key; reading it is not an error."""
    run = _run()
    state.save_run(run, str(tmp_path))
    path = tmp_path / f"{run.run_id}.json"
    raw = json.loads(path.read_text())
    raw.pop("tier_answers")
    path.write_text(json.dumps(raw))
    assert state.load_run(run.run_id, str(tmp_path)).tier_answers is None


def test_digest_names_the_file_and_stays_quiet_without_it():
    answers = _run(tier_answers="/var/lib/aimerge/runs/r1/tier-answers.json")
    text = post_run_digest(answers, ">>> Emerging (1 of 1) app-editors/vim-9.1\n")
    assert "risk-level justifications: /var/lib/aimerge/runs/r1/tier-answers.json" in text
    assert "risk-level justifications" not in post_run_digest(_run(), "")


def test_plan_digest_points_at_the_file_instead_of_reciting_it():
    """(spec: run-reporting "Level justifications as a run artifact")."""
    plan = Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint"),
                         PlanEntry("app-editors/vim-9.1", 5, "llm")])
    text = plan_digest(plan, estimate=None, answers_path="/x/tier-answers.json")
    assert "level justifications: /x/tier-answers.json" in text
    assert "a plain editor" not in text  # a pointer, never a copy of the document
    assert "level justifications" not in plan_digest(plan, estimate=None)
