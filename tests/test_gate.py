import io
import json

import pytest

from aimerge import ui
from aimerge.gate import (
    ASK,
    AUTO,
    DENY,
    Variant,
    apply_variant,
    audit,
    autonomy_decision,
    gate,
    render,
)


class TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def scripted(*answers):
    it = iter(answers)

    def fn(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    return fn


def test_audit_entries_carry_names_and_stay_readable_without_them(tmp_path):
    # spec: agent-loop-consent — the audit line keeps the ordinal and adds the
    # name; lines written before the change (no `tier_names`) still parse (D4)
    import json

    ap = tmp_path / "decisions.log"
    audit({"variant": "merge", "kind": "merge", "tiers": [5],
           "tier_names": ["rest"], "decision": "apply"}, ap)
    audit({"variant": "merge", "kind": "merge", "tiers": [5],
           "decision": "apply"}, ap)  # a pre-change line
    lines = [json.loads(l) for l in ap.read_text().splitlines()]
    assert lines[0]["tier_names"] == ["rest"] and lines[0]["tiers"] == [5]
    assert "tier_names" not in lines[1] and lines[1]["tiers"] == [5]


def test_autonomy_reason_names_levels_not_numbers():
    # spec: risk-tiers / agent-loop-consent: verdicts speak in tier names
    v = Variant(key="m", title="merge", kind="merge", tiers=(1,))
    verdict, reason = autonomy_decision({"noninteractive": True}, v)
    assert verdict == DENY
    assert "at levels boot" in reason and "tier" not in reason
    ok, why = autonomy_decision({"noninteractive": True},
                                Variant(key="m", title="m", kind="merge", tiers=(5,)))
    assert ok == AUTO and "`rest`" in why and "tier 5" not in why
    _v, resp = autonomy_decision({"responsibility": True}, v)
    assert "queue levels boot" in resp


def test_autonomy_needs_every_level_to_be_rest():
    # spec: risk-tiers (level of a set) / agent-loop-consent (MATRIX): a queue is
    # not rest because one package in it is — the strictest level decides
    ni = {"noninteractive": True}
    verdicts = {tiers: autonomy_decision(ni, Variant("m", "t", kind="merge", tiers=tiers))[0]
                for tiers in [(5,), (5, 1), (3, 5), (2,), (1, 5), ()]}
    assert verdicts[(5,)] == AUTO
    assert verdicts[(5, 1)] == DENY and verdicts[(1, 5)] == DENY  # input order is not strictness
    assert verdicts[(3, 5)] == DENY and verdicts[(2,)] == DENY
    assert verdicts[()] == DENY  # unknown is not rest


def test_autonomy_denial_of_mixed_queue_names_every_level():
    # spec: agent-loop-consent — refusal says what is in the queue
    verdict, reason = autonomy_decision({"noninteractive": True},
                                        Variant("m", "t", kind="merge", tiers=(1, 5)))
    assert verdict == DENY
    assert "boot" in reason and "rest" in reason and "tier" not in reason


def test_autonomy_of_unknown_levels_says_unknown_not_rest():
    # spec: agent-loop-consent — an unset level must not read as `rest` (D3)
    for mode in ({"noninteractive": True}, {"responsibility": True}):
        verdict, reason = autonomy_decision(mode, Variant("m", "t", kind="merge"))
        assert "rest" not in reason and "unknown" in reason
    verdict, _ = autonomy_decision({"noninteractive": True}, Variant("m", "t", kind="merge"))
    assert verdict == DENY


def test_variant_without_levels_is_not_rest_by_default():
    # design D4: the default is "unknown", so a call site that forgets tiers
    # loses autonomy instead of gaining it
    assert Variant("m", "t", kind="merge").tiers == ()
    assert autonomy_decision({"noninteractive": True}, Variant("m", "t", kind="merge"))[0] == DENY


def test_interactive_mixed_queue_still_asks():
    # spec: agent-loop-consent "Autonomy check before mutations": interactive must
    # not degrade — tightening noninteractive adds no question to the consent flow
    verdict, reason = autonomy_decision({}, Variant("m", "t", kind="merge", tiers=(1, 5)))
    assert verdict == ASK and "human" in reason


def test_responsibility_still_autonomous_on_mixed_queue():
    verdict, reason = autonomy_decision({"responsibility": True},
                                        Variant("m", "t", kind="merge", tiers=(1, 5)))
    assert verdict == AUTO and "boot" in reason and "rest" in reason


def test_render_names_levels_in_risk_lines():
    # risk lines come from callers as prose; the menu itself adds no numbers
    v = Variant(key="m", title="merge queue (levels boot)", kind="merge",
                risks=["boot packages in queue"], tiers=(1,))
    text = render([v])
    assert "boot packages in queue" in text and "tier" not in text


def audit_lines(path):
    return [json.loads(l) for l in path.read_text().splitlines()]


def variants(actions):
    return [
        Variant("retry", "retry merge", pros=["simple"], cons=[], risks=["glibc tier 1"],
                tiers=(1,), action=lambda: actions.append("retry")),
        Variant("skip", "skip package --exclude", pros=["unblocks world"], risks=["pkg tier 5"],
                tiers=(5,), action=lambda: actions.append("skip")),
        Variant("rollback", "rollback to pre-merge state", kind="rollback",
                risks=["tier 1 restore"], tiers=(1,), action=lambda: actions.append("rollback")),
    ]


def test_render_shows_pros_cons_risks_with_tiers():
    text = render(variants([]))
    assert "+ simple" in text and "- " not in text.split("simple")[1].split("\n")[0]
    assert "! risk: glibc tier 1" in text
    assert "[c]" in text and "[q]" in text


# --- decision-block highlighting (spec: console-output, decision highlight) ---


def test_render_decision_block_painted_on_tty(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    tty = TTY()
    text = render(variants([]), stream=tty)
    assert f"\x1b[1;33m{ui.DECISION_BANNER}\x1b[0m" in text
    assert "\x1b[32m[1]\x1b[0m\x1b[33m retry merge  (fix)\x1b[0m" in text
    assert "\x1b[33m      + simple\x1b[0m" in text
    assert "\x1b[33m      ! risk: glibc tier 1\x1b[0m" in text
    assert "\x1b[33m[c] propose your own text   [q] quit (no changes)\x1b[0m" in text
    lines = text.split("\n")
    assert lines[0] == "" and lines[-1] == ""  # blank separation around the block


def test_render_decision_block_plain_in_pipe():
    pipe = io.StringIO()
    text = render(variants([]), stream=pipe)
    assert "\x1b" not in text
    lines = text.split("\n")
    assert lines[0] == "" and lines[1] == ui.DECISION_BANNER
    assert lines[2] == "[1] retry merge  (fix)"
    assert lines[-1] == ""


def test_apply_only_after_explicit_yes(tmp_path):
    actions = []
    ap = tmp_path / "audit.log"
    res = gate(variants(actions), mode={}, confirm_fn=lambda p: False,
               input_fn=scripted("1"), audit_path=ap)
    assert res["status"] == "declined" and actions == []
    res = gate(variants(actions), mode={}, confirm_fn=lambda p: True,
               input_fn=scripted("2"), audit_path=ap)
    assert res["status"] == "applied" and actions == ["skip"]
    dec = audit_lines(ap)
    assert [d["decision"] for d in dec] == ["declined", "apply"]


def test_custom_text_returns_for_second_round(tmp_path):
    actions = []
    res = gate(variants(actions), mode={}, confirm_fn=lambda p: True,
               input_fn=scripted("c", "I would just reboot", "1"),
               effects_fn=lambda t: f"EFFECTS: reboot kills sessions ({t})",
               audit_path=tmp_path / "a.log")
    assert res["status"] == "applied" and actions == ["retry"]
    assert not any("reboot" in json.dumps(a) for a in actions)


def test_invalid_choice_reasks_then_quit_eof(tmp_path):
    actions = []
    res = gate(variants(actions), mode={}, confirm_fn=lambda p: True,
               input_fn=scripted("9", "zzz"), audit_path=tmp_path / "a.log")
    assert res["status"] == "quit" and actions == []


def test_noninteractive_rest_tier_autofix(tmp_path):
    actions = []
    res = gate(variants(actions), mode={"noninteractive": True},
               confirm_fn=lambda p: pytest.fail("must not prompt"),
               input_fn=scripted("2"), audit_path=tmp_path / "a.log")
    assert res["status"] == "applied" and res["autonomy"] == "auto" and actions == ["skip"]


def test_noninteractive_critical_tier_denied_with_nonzero(tmp_path):
    actions = []
    res = gate(variants(actions), mode={"noninteractive": True},
               confirm_fn=lambda p: pytest.fail("must not prompt"),
               input_fn=scripted("1"), audit_path=tmp_path / "a.log")
    assert res["status"] == "denied" and res["exit"] == 6 and actions == []


def test_noninteractive_rollback_denied(tmp_path):
    actions = []
    res = gate(variants(actions), mode={"noninteractive": True},
               confirm_fn=lambda p: pytest.fail("must not prompt"),
               input_fn=scripted("3"), audit_path=tmp_path / "a.log")
    assert res["status"] == "denied" and actions == []


def test_responsibility_autonomous_everything_including_rollback(tmp_path):
    actions = []
    justifications = []
    res = gate(variants(actions), mode={"responsibility": True},
               confirm_fn=lambda p: pytest.fail("must not prompt"),
               input_fn=scripted("3"), audit_path=tmp_path / "a.log",
               echo=justifications.append)
    assert res["status"] == "applied" and actions == ["rollback"]
    assert any("--i-understand-what-i-am-doing" in j for j in justifications)


def test_unaffirmed_variants_have_no_system_effect():
    v = Variant("x", "t", tiers=(1,), action=lambda: pytest.fail("mutation leaked"))
    assert autonomy_decision({}, v)[0] == "ask"
    assert autonomy_decision({"noninteractive": True}, v)[0] == "deny"
    assert autonomy_decision({"responsibility": True}, v)[0] == "auto"


def test_risk_alias_mode_equals_long_flag():
    """wire-risk-flag: the alias is exactly the same matrix input as the long flag."""
    import dataclasses

    from aimerge.flags import parse_own_flags

    long_mode = dataclasses.asdict(
        parse_own_flags(["--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences"])[0]
    )
    alias_mode = dataclasses.asdict(parse_own_flags(["--i-understand-the-risks"])[0])
    v = Variant("fix", "f", tiers=(1,), action=lambda: None)
    assert autonomy_decision(alias_mode, v) == autonomy_decision(long_mode, v)
    assert autonomy_decision(alias_mode, v)[0] == "auto"


# --- the undo line of a variant (spec: repair-actions "Undo wording names a way
#     to undo") ---


def test_render_shows_an_undo_line_only_when_there_is_one():
    text = render([Variant("k", "unmask the candidate", risks=["affects levels rest"],
                           undo="remove the run's lines … remove_by_run('run1')")])
    assert "undo: remove the run's lines" in text
    # the line sits with the option it belongs to and displaces nothing
    assert "! risk: affects levels rest" in text
    assert "undo:" not in render([Variant("k", "retry the merge")])


def test_apply_variant_records_the_wording_the_operator_read(tmp_path):
    """One formulation: the audit line repeats the menu's undo text, so a later
    reader of the log has the same command the menu showed."""
    audit = tmp_path / "decisions.log"
    applied = []
    v = Variant("k", "apply the upstream patch", kind="fix", tiers=(5,),
                undo="remove the patches this run wrote … remove_patches_by_run('run1')",
                action=lambda: applied.append(1))
    res = apply_variant(v, mode={"responsibility": True}, audit_path=str(audit))
    assert res["status"] == "applied" and applied == [1]
    assert audit_lines(audit)[-1]["undo"].endswith("remove_patches_by_run('run1')")
    # an option with nothing to undo records no undo key at all
    res = apply_variant(Variant("r", "retry", tiers=(5,)), mode={"responsibility": True},
                        audit_path=str(audit))
    assert "undo" not in audit_lines(audit)[-1]
