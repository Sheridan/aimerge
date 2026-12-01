import builtins
import io
import json
import os
import pathlib
import sys

import pytest

from aimerge import cli, llm, state
from aimerge.flags import Mode
from aimerge.plan import Plan, PlanEntry
from aimerge.rollback import Protection


@pytest.fixture(autouse=True)
def _captured_output_is_always_plain(capsys):
    yield
    out, err = capsys.readouterr()
    assert "\x1b" not in out and "\x1b" not in err, "capsys output must never carry ANSI codes"


@pytest.fixture
def ok_compat(monkeypatch):
    monkeypatch.setattr(cli.portage_compat, "portage_version", lambda: "3.0.82.2")


def test_ask_shows_digest_and_runs_merge(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    plan = Plan(
        entries=[
            PlanEntry("app-editors/vim-9.1", 5, "hint"),
            PlanEntry("sys-libs/glibc-2.42", 1, "hint"),
        ]
    )
    rc = cli.main(
        ["-a", "app-editors/vim"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: plan,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
    )
    assert rc == 0
    runs = list(tmp_path.glob("*.json"))
    assert len(runs) == 1
    saved = json.loads(runs[0].read_text())
    assert saved["state"] == "DONE"
    assert len(saved["plan"]) == 2


def test_world_mass_doctor_warns(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setattr(builtins, "input", lambda prompt="": "n")
    plan = Plan(entries=[PlanEntry("sys-kernel/gentoo-sources-6.6", 1, "hint")])
    rc = cli.main(
        ["-a", "@world"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: plan,
    )
    assert rc == 0
    err = capsys.readouterr().err
    assert "doctor" in err and "sys-kernel/gentoo-sources-6.6" in err


def test_resume_without_run_passes_flag_to_emerge(emerge_stub, ok_compat, tmp_path, capsys):
    binary, calls = emerge_stub
    rc = cli.main(
        ["--resume"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: None,
    )
    assert rc == 0
    # plan-before-plain-merge: pretend resolve first, then the real emerge run
    assert calls() == [["--resume", "--pretend"], ["--resume"]]
    assert len(list(tmp_path.glob("*.json"))) == 1  # a fresh run is recorded
    assert "passing --resume to emerge" in capsys.readouterr().err


def test_capture_adds_color_flag_on_tty_stdout(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    monkeypatch.delenv("NO_COLOR", raising=False)

    class TTY(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(sys, "stdout", TTY())
    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: None,
    )
    assert rc == 0
    assert calls()[0][0] == "--color=y"  # captured emerge never sees a TTY; color is explicit


def test_resume_reuses_incomplete_run_context(emerge_stub, ok_compat, tmp_path, capsys):
    binary, calls = emerge_stub
    run = state.new_run(["--resume"], Mode(noninteractive=True))
    run.state = state.INCIDENT
    run.incident = {"class": "block"}
    state.save_run(run, runs_dir=tmp_path)

    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "--resume"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: None,
    )
    assert rc == 0
    assert len(list(tmp_path.glob("*.json"))) == 1
    after = json.loads((tmp_path / f"{run.run_id}.json").read_text())
    assert after["state"] == "DONE"
    assert after["incident"] == {"class": "block"}
    assert "resuming run" in capsys.readouterr().err
    assert calls() == [["--pretend"], []]  # plan phase first, then the resumed merge


def _iter_input(*answers):
    it = iter(answers)
    return lambda prompt="": next(it)


def test_protection_created_cleaned_on_success(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    monkeypatch.setattr(builtins, "input", _iter_input("y"))
    events = []
    prot = Protection(run_id="x", snapshot="/snap/r")
    rc = cli.main(
        ["-a", "sys-libs/glibc"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint")]),
        protect_fn=lambda run, plan: prot,
        cleanup_fn=lambda p: events.append(p) or ["cleaned"],
    )
    assert rc == 0
    assert events == [prot]
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["protection"]["snapshot"] == "/snap/r"
    assert saved["state"] == "DONE"


def test_protection_failure_denied_aborts_before_merge(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    # order (design D2): protect runs before "Proceed?", so the first answer
    # belongs to the recovery-point gate
    monkeypatch.setattr(builtins, "input", _iter_input("n"))
    failed = Protection(run_id="x", failed=True)
    rc = cli.main(
        ["-a", "sys-libs/glibc"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint")]),
        protect_fn=lambda run, plan: failed,
    )
    assert rc == 5
    assert calls() == [["sys-libs/glibc", "--pretend"]]


def test_protection_precedes_confirmation(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """system-rollback "Protection trigger before installation": the restore point
    is created before the merge is even considered, and a run that cannot be
    answered is declined without a read of stdin (spec: agent-loop-consent
    "Question-free modes request no input")."""
    binary, calls = emerge_stub
    order = []

    def _boom(prompt=""):
        raise AssertionError("a question-free run must not read stdin")

    monkeypatch.setattr(builtins, "input", _boom)
    rc = cli.main(
        ["-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/foo-1.0", 3, "hint")]),
        protect_fn=lambda run, plan: (order.append("protect"),
                                      Protection(run_id=run.run_id, archive_dir="/tmp/x"))[1],
        cleanup_fn=lambda prot: (order.append("cleanup"), ["cleaned"])[1],
    )
    assert rc == 0  # consent could not be given: declined, as an "n" always was
    assert order == ["protect", "cleanup"]  # point existed, nothing merged, nothing left behind
    assert "no terminal for the consent dialogue" in capsys.readouterr().err
    assert calls() == [["app-misc/foo", "--pretend"]]  # merge never started


def test_protection_failure_noninteractive_refuses(emerge_stub, ok_compat, tmp_path):
    binary, calls = emerge_stub
    failed = Protection(run_id="x", failed=True)
    rc = cli.main(
        ["--noninteractive", "-a", "sys-libs/glibc"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint")]),
        protect_fn=lambda run, plan: failed,
    )
    assert rc == 5
    assert calls() == [["sys-libs/glibc", "--pretend"]]


def test_resume_reuses_existing_recovery_point(emerge_stub, ok_compat, monkeypatch, tmp_path,
                                                     capsys):
    binary, calls = emerge_stub

    def input_y(prompt=""):
        return "y"

    import builtins as b
    b_input = b.input
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    try:
        b.input = input_y
        run = state.new_run(["--resume", "-a", "sys-apps/x"], Mode())
        run.state = state.INCIDENT
        run.protection = {"snapshot": "/snap/keep", "archive": None, "failed": False}
        state.save_run(run, runs_dir=tmp_path)

        def boom(run, plan):
            raise AssertionError("protect must not re-run when recovery point exists")

        rc = cli.main(
            ["--resume", "-a", "sys-apps/x"],
            emerge_binary=binary,
            runs_dir=str(tmp_path),
            plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-editors/vim-9.1", 5, "hint")]),
            protect_fn=boom,
            cleanup_fn=lambda p: [],
        )
    finally:
        b.input = b_input
    assert rc == 0
    assert "reusing recovery point" in capsys.readouterr().err
    assert calls() == [["sys-apps/x", "--pretend"], ["sys-apps/x"]]


def test_merge_failure_records_incident_context(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    monkeypatch.setenv(
        "EMERGE_STUB_ERR",
        " * ERROR: app-misc/foo-1.2.3::gentoo failed (compile phase):\n"
        " *   emake failed\n",
    )
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    rc = cli.main(
        ["-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.2.3", 5, "hint")]),
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
    )
    assert rc == 1
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["state"] == "INCIDENT"
    inc = saved["incident"]
    assert inc["class"] == "compile"
    assert inc["cpv"] == "app-misc/foo-1.2.3"
    assert inc["phase"] == "compile"
    assert inc["build_log"] == "/var/tmp/portage/app-misc/foo-1.2.3/temp/build.log"
    assert "emake failed" in inc["stderr_tail"]


def test_incident_consults_agent_and_prints_proposal(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", "sandbox: write access denied: /usr/share/x")
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"endpoint": "http://localhost:1/v1", "model": "m"}')
    seen = []

    def fake_agent(inc):
        seen.append(inc)
        return "PROPOSAL: add sandbox manifest"

    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        config_path=str(cfg),
        plan_fn=lambda a, s: None,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
        agent_fn=fake_agent,
    )
    assert rc == 1
    assert seen and seen[0]["class"] == "sandbox"
    err = capsys.readouterr().err
    assert "consulting agent" in err and "PROPOSAL: add sandbox manifest" in err
    assert "\x1b" not in err


def test_agent_limit_exhaustion_is_not_unavailable(emerge_stub, ok_compat, monkeypatch,
                                                   tmp_path, capsys):
    """M13: limit exhaustion is not an endpoint failure: no "agent unavailable",
    no change to emerge's original exit code."""
    from aimerge.llm import LimitExhausted

    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", "sandbox: write access denied: /usr/share/x")
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"endpoint": "http://localhost:1/v1", "model": "m"}')

    def limit_agent(inc):
        raise LimitExhausted("tokens", messages=[])

    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        config_path=str(cfg),
        plan_fn=lambda a, s: None,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
        agent_fn=limit_agent,
    )
    assert rc == 1  # emerge's original exit code untouched
    err = capsys.readouterr().err
    assert "agent limit exhausted" in err
    assert "agent unavailable" not in err


def test_agent_limit_noninteractive_cli_audits_and_never_asks(emerge_stub, ok_compat,
                                                              monkeypatch, tmp_path, capsys):
    """Scenario (spec: agent-loop-consent "Limit exhaustion in noninteractive mode")
    end-to-end through the CLI: no question, a decisions.log entry, same exit code."""
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", "sandbox: write access denied: /usr/share/x")
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "core.md").write_text("Be terse.")
    monkeypatch.setenv("AIMERGE_PROMPTS_DIR", str(rules))
    monkeypatch.setattr(cli.portage_compat, "emerge_info", lambda: "")
    audit_file = tmp_path / "decisions.log"
    monkeypatch.setattr("aimerge.agent.gate_mod.AUDIT_PATH", str(audit_file))
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("must not ask"))
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"endpoint": "http://127.0.0.1:9/v1", "model": "m"}')

    class TruncatingClient:
        def __init__(self, cfg, verbose=False):
            pass

        def chat(self, messages, tools=None, temperature=0.2):
            from aimerge.llm import Response
            return Response(content="half an idea", finish_reason="length")

        def render(self, resp, stream=None):
            pass

    scripted = TruncatingClient(None)
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: scripted)

    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        config_path=str(cfg),
        plan_fn=lambda a, s: None,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "agent limit exhausted (tokens)" in err and "agent unavailable" not in err
    entries = [json.loads(line) for line in audit_file.read_text().splitlines()]
    entry = next(e for e in entries if e.get("kind") == "agent-limit")
    assert entry["decision"] == "finish"
    assert entry["run_id"]  # run identity from the CLI (task 2.3)


def test_agent_proposal_tty_gets_two_colors(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, _ = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", "sandbox: write access denied: /usr/share/x")
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"endpoint": "http://localhost:1/v1", "model": "m"}')

    class TTY(io.StringIO):
        def isatty(self):
            return True

    tty = TTY()
    monkeypatch.setattr(cli.sys, "stderr", tty)
    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        config_path=str(cfg),
        plan_fn=lambda a, s: None,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
        agent_fn=lambda inc: "PROPOSAL: relink\nQUESTION: which slot?",
    )
    assert rc == 1
    err = tty.getvalue()
    assert "\x1b[36mPROPOSAL: relink\x1b[0m" in err
    assert "\x1b[33mQUESTION: which slot?\x1b[0m" in err


def test_post_run_digest_on_success(emerge_stub, ok_compat, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"show_digest": true}')
    rc = cli.main(["app-misc/foo"], str(binary), config_path=str(cfg),
                  runs_dir=str(tmp_path), plan_fn=lambda a, s: None)
    assert rc == 0
    err = capsys.readouterr().err
    assert "run digest:" in err
    assert "STUB-OK" in err or "built/installed" in err


def test_post_run_digest_off(emerge_stub, ok_compat, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"show_digest": false}')
    rc = cli.main(["app-misc/foo"], str(binary), config_path=str(cfg),
                  runs_dir=str(tmp_path), plan_fn=lambda a, s: None)
    assert rc == 0
    assert "run digest:" not in capsys.readouterr().err


def test_changelog_mode_local_news_only(tmp_path, capsys):
    news = tmp_path / "news"
    news.mkdir()
    (news / "2026-01-01-openssl.news").write_text("Title: OpenSSL upgrade needed\nDo things.\n")
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"news_dir": str(news), "gh_repos": [], "git_urls": []}))
    rc = cli.main(["--changelog"], "emerge", config_path=str(cfg), runs_dir=str(tmp_path))
    out = capsys.readouterr().out
    assert rc == 0
    assert "OpenSSL upgrade needed" in out


def test_changelog_mode_unreachable_endpoint_fails_soft(tmp_path, monkeypatch, capsys):
    """spec: run-reporting "Manual changelog invocation fails soft" — an endpoint
    that does not answer is one error line and exit 1, not a traceback."""
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"endpoint": "http://127.0.0.1:1/v1", "gh_repos": [], "git_urls": []}))

    def boom(cfg, verbose=False):
        return None

    monkeypatch.setattr(cli, "LLMClient", boom)
    monkeypatch.setattr(cli.changelog, "collect_digest",
                        lambda **kw: (_ for _ in ()).throw(cli.LLMError("HTTP 404: no such model")))
    rc = cli.main(["--changelog"], "emerge", config_path=str(cfg), runs_dir=str(tmp_path))
    captured = capsys.readouterr()
    assert rc == 1
    assert "changelog failed: HTTP 404" in captured.err
    assert "Traceback" not in captured.err + captured.out


def test_changelog_mode_unreadable_source_fails_soft(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"gh_repos": [], "git_urls": []}))
    monkeypatch.setattr(cli.changelog, "collect_digest",
                        lambda **kw: (_ for _ in ()).throw(PermissionError("news dir is 0700")))
    assert cli.main(["--changelog"], "emerge", config_path=str(cfg),
                    runs_dir=str(tmp_path)) == 1
    assert "news dir is 0700" in capsys.readouterr().err


def test_changelog_mode_success_still_exits_zero(tmp_path, capsys):
    news = tmp_path / "news"
    news.mkdir()
    (news / "2026-02-02-kernel.news").write_text("Title: Kernel bump\nRead it.\n")
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"news_dir": str(news), "gh_repos": [], "git_urls": []}))
    assert cli.main(["--changelog"], "emerge", config_path=str(cfg),
                    runs_dir=str(tmp_path)) == 0
    assert "Kernel bump" in capsys.readouterr().out


def test_post_run_digest_failure_still_only_warns(emerge_stub, ok_compat, monkeypatch, tmp_path,
                                                  capsys):
    """The asymmetry the requirement states: after a run a failed digest is a
    warning and the merge's own exit code (spec: run-reporting)."""
    binary, calls = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True)
    monkeypatch.setattr(cli.changelog, "collect_digest",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError("endpoint down")))
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "app-misc/foo"],
                  emerge_binary=binary, config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]))
    assert rc == 0  # the merge succeeded; the digest is beside the point
    assert "changelog digest skipped" in capsys.readouterr().err


def test_status_messages_plain_under_capturing(emerge_stub, ok_compat, tmp_path, capsys):
    binary, _ = emerge_stub
    rc = cli.main(
        ["--resume"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: None,
    )
    assert rc == 0
    err = capsys.readouterr().err
    assert "no incomplete aimerge run" in err and "\x1b" not in err


def test_agent_error_red_on_tty_stderr(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, _ = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", "sandbox: write access denied: /usr/share/x")
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}")

    class TTY(io.StringIO):
        def isatty(self):
            return True

    tty = TTY()
    monkeypatch.setattr(cli.sys, "stderr", tty)
    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        config_path=str(cfg),
        plan_fn=lambda a, s: None,
        protect_fn=lambda run, plan: Protection(run_id=run.run_id),
    )
    assert rc == 1
    err = tty.getvalue()
    assert "\x1b[31maimerge: no LLM endpoint configured" in err
    assert "\x1b[0m" in err


# --- e2e: interactive operator question on a failing plan (spec: agent-loop-consent) ---

ASK_QUESTION = {
    "question": "Which init do you run?",
    "options": [
        {"label": "systemd", "consequences": "rebuilds 40 packages"},
        {"label": "openrc", "consequences": "keeps the queue"},
    ],
}


class AskWhenOfferedClient:
    """Scripted model for the agent path: it asks the operator only when the
    ask_operator tool was handed to it, otherwise it concludes with assumptions."""

    def __init__(self, cfg=None, **kwargs):
        self.system = ""
        self.tools: list[str] = []
        self.chats = 0

    def chat(self, messages, tools=None, temperature=0.2):
        from aimerge.llm import Response, ToolCall

        self.tools = [t["function"]["name"] for t in (tools or [])]
        if not self.chats:
            self.system = messages[0]["content"]
        self.chats += 1
        answers = [m for m in messages if m.get("role") == "tool"]
        if answers:
            payload = json.loads(answers[-1]["content"])
            chosen = payload.get("choice") or payload.get("free_text") or "nothing"
            return Response(content=f"PROPOSAL: go ahead, {chosen}")
        if "ask_operator" in self.tools:
            return Response(content="", tool_calls=[
                ToolCall(id="q1", name="ask_operator", arguments=ASK_QUESTION)
            ])
        return Response(content="PROPOSAL: pin the slot\nASSUMPTIONS: openrc, no rebuild")

    def render(self, resp, stream=None):
        if resp.content:
            print(resp.content, file=stream)


@pytest.fixture
def agent_path(monkeypatch, tmp_path):
    """Real IncidentAgent on a scripted client, no portage/rules lookup, failing plan."""
    from aimerge import prompts

    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "core.md").write_text("Be terse.")
    monkeypatch.setenv("AIMERGE_PROMPTS_DIR", str(rules))
    monkeypatch.setattr(cli.portage_compat, "emerge_info", lambda: "")
    scripted = AskWhenOfferedClient()
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: scripted)
    (tmp_path / "aimerge.json").write_text('{"endpoint": "http://127.0.0.1:9/v1"}')
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_ERR", "slot conflict: dev-util/glslang")
    return scripted


class _TTYStdin:
    def isatty(self) -> bool:
        return True


def test_e2e_interactive_question_answers_flow_into_proposal(emerge_stub, ok_compat, monkeypatch, tmp_path, agent_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setattr(cli.sys, "stdin", _TTYStdin())
    prompts: list = []

    def _input(prompt=""):
        prompts.append(prompt)
        return "2"

    monkeypatch.setattr(builtins, "input", _input)
    rc = cli.main(
        ["-a", "sys-apps/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: None,
    )
    assert rc == 1  # the plan failure code is not masked by the dialogue
    assert calls() == [["sys-apps/foo", "--pretend"]]  # nothing was merged
    err = capsys.readouterr().err
    assert "Which init do you run?" in err
    assert "  2. openrc — keeps the queue" in err
    assert "> openrc — keeps the queue" in err  # the answer is echoed
    assert "PROPOSAL: go ahead, openrc — keeps the queue" in err  # answer reached the model
    assert "ask_operator" in agent_path.tools


def test_e2e_interactive_free_text_and_quit_stay_in_stderr(emerge_stub, ok_compat, monkeypatch, tmp_path, agent_path, capsys):
    binary, _ = emerge_stub
    monkeypatch.setattr(cli.sys, "stdin", _TTYStdin())
    monkeypatch.setattr(builtins, "input", lambda prompt="": "keep the old slot")
    rc = cli.main(["-a", "sys-apps/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: None)
    assert rc == 1
    err = capsys.readouterr().err
    assert "PROPOSAL: go ahead, keep the old slot" in err
    out = capsys.readouterr().out
    assert "Which init" not in out  # the dialogue never leaks to stdout


def test_e2e_pretend_neither_asks_nor_reads_stdin(emerge_stub, ok_compat, monkeypatch, tmp_path, agent_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_RC", "1")  # -p never spells --pretend, so fail the plain rc
    monkeypatch.setattr(cli.sys, "stdin", _TTYStdin())  # a TTY must not enable questions under -p

    def _boom(prompt=""):
        raise AssertionError("stdin must stay untouched in --pretend")

    monkeypatch.setattr(builtins, "input", _boom)
    rc = cli.main(["-p", "sys-apps/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: None)
    assert rc == 1
    assert "ask_operator" not in agent_path.tools
    assert "Do not ask the operator" in agent_path.system
    assert "QUESTION:" not in agent_path.system
    err = capsys.readouterr().err
    assert "ASSUMPTIONS: openrc, no rebuild" in err
    assert "choose, [c] own text" not in err


def test_plan_phase_llm_summary_with_endpoint(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text('{"endpoint": "http://localhost:1/v1", "model": "m"}')
    seen = []

    class FakeClient:
        def __init__(self, cfg, verbose=False):
            pass

        def chat(self, messages):
            seen.append(messages)
            return type("R", (), {"content": '{"summary": "watch the tier-1 rebuild",'
                                             ' "findings": []}'})()

    monkeypatch.setattr(cli, "LLMClient", FakeClient)
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "hint")])
    rc = cli.main(["-p", "app-misc/foo"], str(binary), config_path=str(cfg),
                  runs_dir=str(tmp_path), plan_fn=lambda a, s: plan)
    assert rc == 0
    # the digest is aimerge's own text: stderr, whatever the mode (design D5)
    err = capsys.readouterr().err
    assert "llm summary:" in err and "watch the tier-1 rebuild" in err
    assert len(seen) == 1 and "plan briefer" in seen[0][0]["content"]


def test_plan_digest_llm_plain_text_reply_is_dropped(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """The digest contract is strict JSON: a plain-text reply is a schema failure,
    the LLM block disappears while the deterministic core stays intact."""
    binary, _ = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"endpoint": "http://localhost:1/v1"}))
    monkeypatch.setenv("AIMERGE_CONFIG", str(cfg))
    monkeypatch.setattr(cli.LLMClient, "chat",
                        lambda self, messages, **kw: llm.Response("The plan looks fine."),
                        raising=True)
    rc = cli.main(["app-misc/foo", "--pretend", "--no-color"],
                  emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[]),
                  agent_fn=lambda *a, **k: "should not be used", config_path=str(cfg))
    assert rc == 0
    err = capsys.readouterr().err
    assert "plan digest" in err
    assert "llm summary" not in err


def test_pretend_degraded_without_endpoint_deterministic_only(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """No endpoint: the degraded report, candidates and the artifact are still
    there, zero questions, rc 0, and no LLM client or agent is built (5.4)."""
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", (
        "!!! Problems have been detected with your world file\n"
        "!!! Please run emaint --fix world\n"
        "WARNING: One or more updates/rebuilds have been skipped due to a "
        "dependency conflict:\n"
        "app-container/edk2-bin:0\n"
        "Total: 0 packages\n"))
    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}")
    monkeypatch.setenv("AIMERGE_CONFIG", str(cfg))

    def no_client(cfg, verbose=False):
        raise AssertionError("LLMClient must not be built without endpoint")

    monkeypatch.setattr(cli, "LLMClient", no_client)
    seen_argv = []

    def input_guard(prompt=""):
        seen_argv.append(prompt)
        raise AssertionError("must not ask in --pretend")

    monkeypatch.setattr("builtins.input", input_guard)
    rc = cli.main(["-uDN", "@world", "--pretend", "--no-color"],
                  emerge_binary=binary, runs_dir=str(tmp_path),
                  agent_fn=lambda *a, **k: "must not run", config_path=str(cfg))
    assert rc == 0
    err = capsys.readouterr().err
    assert "plan DEGRADED despite exit code 0" in err
    assert "emaint --fix world" in err
    assert not seen_argv

    runs = list(tmp_path.glob("*.json"))
    run = state.load_run(runs[0].stem, str(tmp_path))
    assert run.triage["status"] == "degraded"
    with open(state.plan_artifact_path(run, str(tmp_path))) as fh:
        artifact = fh.read()
    assert "STUB-OUT" in artifact and "world file" in artifact


DEGRADED_STUB_ERR = (
    "!!! Problems have been detected with your world file\n"
    "!!! Please run emaint --fix world\n"
    "WARNING: One or more updates/rebuilds have been skipped due to a "
    "dependency conflict:\n"
    "app-container/edk2-bin:0\n"
    "Total: 0 packages\n")


class _JsonDigestClient:
    """Minimal endpoint double: answers the digest call with valid JSON."""

    n = 0

    def __init__(self, cfg, verbose=False):
        pass

    def chat(self, messages, **kw):
        _JsonDigestClient.n += 1
        return llm.Response('{"summary": "nothing merges here", "findings": []}')


def test_ask_degraded_plan_reports_before_merge(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """Mutation mode keeps asking: the degraded report is an extra advisory
    block, "y" still merges (spec: plan-triage "Report in mutating modes before
    questions"); the question is the consent dialogue, not the legacy one-shot."""
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", DEGRADED_STUB_ERR)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    asked = []

    def _input(prompt=""):
        asked.append(prompt)
        return "y"

    monkeypatch.setattr(builtins, "input", _input)
    rc = cli.main(["-a", "app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id))
    assert rc == 0
    captured = capsys.readouterr()
    assert "STUB-OUT line1" in captured.out  # stdout stays emerge's own
    err = captured.err  # the degraded report is aimerge's own text (design D5)
    assert "plan DEGRADED despite exit code 0" in err
    assert "not executable by aimerge yet" in err
    assert any("Your choice" in p for p in asked)  # the consent dialogue asked
    # the merge really ran: one call without any pretend flag
    assert any(not any(a in ("--pretend", "-p") for a in c) for c in calls())


def test_pretend_clean_plan_single_llm_call_and_no_agent(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """A clean plan costs exactly one LLM call (the digest) and never reaches
    the IncidentAgent, endpoint present (spec: plan-triage)."""
    binary, _ = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"endpoint": "http://localhost:1/v1", "model": "m"}))
    monkeypatch.setattr(cli, "LLMClient", _JsonDigestClient)
    _JsonDigestClient.n = 0
    from aimerge import agent as agent_mod
    monkeypatch.setattr(agent_mod, "IncidentAgent",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no agent for a clean plan")))
    rc = cli.main(["-p", "app-misc/foo", "--no-color"], emerge_binary=binary,
                  runs_dir=str(tmp_path), plan_fn=lambda a, s: Plan(
                      entries=[PlanEntry("app-misc/foo-1.0", 3, "hint")]),
                  agent_fn=lambda *a, **k: "no agent for a clean plan",
                  config_path=str(cfg))
    assert rc == 0
    err = capsys.readouterr().err
    assert "plan digest" in err and "llm summary:" in err
    assert "DEGRADED" not in err
    assert _JsonDigestClient.n == 1


def test_pretend_degraded_with_endpoint_runs_readonly_agent(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """Deep analysis on degradation only: the agent gets the plan-degraded
    incident with log_path, physically without questions; rc stays 0."""
    binary, _ = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_ERR", DEGRADED_STUB_ERR)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"endpoint": "http://localhost:1/v1", "model": "m"}))
    monkeypatch.setattr(cli, "LLMClient", _JsonDigestClient)
    seen = {}

    def agent_fn(incident, interactive=False):
        seen["incident"] = incident
        seen["interactive"] = interactive
        return "jemalloc needs ~amd64"

    monkeypatch.setattr(builtins, "input",
                        lambda prompt="": (_ for _ in ()).throw(AssertionError("-p must not ask")))
    rc = cli.main(["-p", "-uDN", "@world", "--no-color"], emerge_binary=binary,
                  runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[]),
                  agent_fn=agent_fn, config_path=str(cfg))
    assert rc == 0
    assert seen["interactive"] is False
    inc = seen["incident"]
    assert inc["class"] == "plan-degraded"
    assert inc["returncode"] == 0
    assert inc["log_path"].endswith("plan-output.txt")
    assert any(f["kind"] == "world-file" for f in inc["findings"])
    assert "plan DEGRADED despite exit code 0" in capsys.readouterr().err


def test_plan_phase_no_llm_summary_without_endpoint(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = tmp_path / "cfg.json"
    cfg.write_text("{}")

    def no_client(cfg, verbose=False):
        raise AssertionError("LLMClient must not be built without endpoint")

    monkeypatch.setattr(cli, "LLMClient", no_client)
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "hint")])
    rc = cli.main(["-p", "app-misc/foo"], str(binary), config_path=str(cfg),
                  runs_dir=str(tmp_path), plan_fn=lambda a, s: plan)
    assert rc == 0
    err = capsys.readouterr().err
    assert "plan digest:" in err and "llm summary:" not in err


def _changelog_cfg(tmp_path, **extra):
    news = tmp_path / "news"
    news.mkdir(exist_ok=True)
    (news / "2026-01-01-openssl.news").write_text("Title: OpenSSL upgrade needed\nDo things.\n")
    cfg = tmp_path / "cfg.json"
    data = {"show_digest": False, "news_dir": str(news), "gh_repos": [], "git_urls": []}
    data.update(extra)
    cfg.write_text(json.dumps(data))
    return cfg


def test_post_run_changelog_off_by_default(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = _changelog_cfg(tmp_path)

    def no_call(*a, **k):
        raise AssertionError("collect_digest must not run when changelog_digest is off")

    monkeypatch.setattr(cli.changelog, "collect_digest", no_call)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"], str(binary), config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    assert "changelog digest" not in capsys.readouterr().err


def test_post_run_changelog_on_saves_report(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True, endpoint="http://localhost:1/v1")
    runs = tmp_path / "runs"
    runs.mkdir()

    class FakeClient:
        def __init__(self, cfg, verbose=False):
            pass

        def chat(self, messages):
            assert "Merged in this run: app-misc/foo-1.0" in messages[1]["content"]
            return type("R", (), {"content": "- OpenSSL upgrade needed"})()

    monkeypatch.setattr(cli, "LLMClient", FakeClient)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"], str(binary), config_path=str(cfg), runs_dir=str(runs),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err = capsys.readouterr().err
    assert "aimerge changelog digest:" in err and "OpenSSL upgrade needed" in err
    assert state.latest_incomplete(runs_dir=runs) is None  # run completed; report saved anyway
    saved = [state.load_run(p.stem, runs_dir=runs) for p in runs.glob("*.json")]
    assert any(r.changelog and "OpenSSL" in r.changelog for r in saved)


def test_verbose_reaches_post_run_changelog_client(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """-v must reach the post-run changelog client (spec: progress-logging):
    the verbose payload dump shows up with -av and is absent with -a."""
    import sys

    binary, _ = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True, endpoint="http://localhost:1/v1")

    class DumpingClient:
        def __init__(self, cfg, verbose=False):
            self.verbose = verbose

        def chat(self, messages, **kw):
            if self.verbose:
                print("aimerge: request: model=m temperature=0.2 messages=1 "
                      "tools=0 body=2 chars", file=sys.stderr)
            return type("R", (), {"content": "- OpenSSL upgrade needed"})()

    monkeypatch.setattr(cli, "LLMClient", DumpingClient)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-av", "app-misc/foo"],
                  str(binary), config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err = capsys.readouterr().err
    assert "request: model=m" in err and "changelog digest" in err

    capsys.readouterr()
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
                  str(binary), config_path=str(cfg), runs_dir=str(tmp_path / "runs2"),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err2 = capsys.readouterr().err
    assert "request: model=m" not in err2 and "changelog digest" in err2


def test_post_run_changelog_without_endpoint_is_raw(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True)

    def no_client(cfg, verbose=False):
        raise AssertionError("no LLMClient without endpoint")

    monkeypatch.setattr(cli, "LLMClient", no_client)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"], str(binary), config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err = capsys.readouterr().err
    assert "changelog digest (raw):" in err and "OpenSSL upgrade needed" in err


def test_post_run_changelog_failure_keeps_rc(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True)

    def boom(*a, **k):
        raise RuntimeError("source exploded")

    monkeypatch.setattr(cli.changelog, "collect_digest", boom)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"], str(binary), config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    assert "changelog digest skipped: source exploded" in capsys.readouterr().err


def test_post_run_changelog_not_called_on_failure(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")
    cfg = _changelog_cfg(tmp_path, changelog_digest=True)

    def no_call(*a, **k):
        raise AssertionError("no changelog digest for a failed run")

    monkeypatch.setattr(cli.changelog, "collect_digest", no_call)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"], str(binary), config_path=str(cfg), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 1


def test_ask_pretend_records_plan_and_never_merges(emerge_stub, ok_compat, monkeypatch, tmp_path, capsys):
    """cli-compat "--pretend dominance over --ask": the plan is saved, no merge."""
    import builtins

    from aimerge.plan import Plan, PlanEntry

    binary, calls = emerge_stub
    monkeypatch.setattr(builtins, "input", lambda prompt="": pytest.fail("stdin read"))
    runs = tmp_path / "runs"
    runs.mkdir()
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")])
    rc = cli.main(["-a", "-p", "app-misc/foo"], str(binary), config_path=str(_changelog_cfg(tmp_path)),
                  runs_dir=str(runs), plan_fn=lambda a, s: plan)
    assert rc == 0
    assert calls() == [["-p", "app-misc/foo"]]  # single resolve, no merge run
    out = capsys.readouterr()
    assert "Proceed?" not in out.err
    assert "STUB-OUT line1" in out.out  # emerge's own output still on stdout
    assert "aimerge plan digest:" in out.err  # aimerge's block is stderr-only
    saved = [state.load_run(p.stem, runs_dir=runs) for p in runs.glob("*.json")]
    assert any(r.plan and r.plan[0]["cpv"] == "app-misc/foo-1.0" for r in saved)


def test_ask_pretend_plan_failure_persists_incident(emerge_stub, ok_compat, monkeypatch, tmp_path):
    """cli-compat "--pretend dominance over --ask": plan fails, incident plan-failed, rc passed."""
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "7")
    runs = tmp_path / "runs"
    runs.mkdir()
    rc = cli.main(["-ap", "app-misc/foo"], str(binary), config_path=str(_changelog_cfg(tmp_path)),
                  runs_dir=str(runs), plan_fn=lambda a, s: None)
    assert rc == 7
    assert calls() == [["-p", "app-misc/foo"]]  # no second (merge) run
    saved = [state.load_run(p.stem, runs_dir=runs) for p in runs.glob("*.json")]
    assert any(r.incident and r.incident["class"] == "plan-failed" for r in saved)


def test_plain_protect_before_merge_tier1(emerge_stub, ok_compat, monkeypatch, tmp_path):
    """system-rollback: a plain run protects tier<=4 before merge, no questions."""
    binary, calls = emerge_stub
    import builtins

    monkeypatch.setattr(builtins, "input", lambda prompt="": pytest.fail("stdin read"))
    order = []
    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "sys-libs/glibc"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint")]),
        protect_fn=lambda run, plan: (order.append("protect"),
                                      Protection(run_id=run.run_id, archive_dir="/tmp/a"))[1],
        cleanup_fn=lambda prot: ["dropped"],
    )
    assert rc == 0
    assert order == ["protect"]  # point created, merge went ahead, cleanup after success
    assert calls() == [["sys-libs/glibc", "--pretend"], ["sys-libs/glibc"]]


def test_noninteractive_tier1_blocked_before_mutations(emerge_stub, ok_compat, tmp_path):
    """wire-autonomy-gate: plain noninteractive tier 1 — stopped before mutations,
    rc 7, the protection point dropped, the decision in the audit."""
    binary, calls = emerge_stub
    audit = tmp_path / "decisions.log"
    order = []
    rc = cli.main(
        ["--noninteractive", "sys-libs/glibc"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        audit_path=str(audit),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-libs/glibc-2.42", 1, "hint")]),
        protect_fn=lambda run, plan: (order.append("protect"),
                                      Protection(run_id=run.run_id, archive_dir="/tmp/a"))[1],
        cleanup_fn=lambda prot: (order.append("cleanup"), ["dropped"])[1],
    )
    assert rc == 7  # not emerge's code — a separate gate-refusal exit code
    assert calls() == [["sys-libs/glibc", "--pretend"]]  # merge never started
    assert order == ["protect", "cleanup"]  # created point dropped on refusal
    import json

    line = json.loads(audit.read_text().splitlines()[-1])
    assert line["decision"] == "denied" and line["tiers"] == [1]


def test_plain_rest_tier_skips_protect(emerge_stub, ok_compat, tmp_path):
    binary, calls = emerge_stub
    called = []
    rc = cli.main(
        ["--noninteractive", "app-editors/vim"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-editors/vim-9.1", 5, "hint")]),
        protect_fn=lambda run, plan: called.append(1),
    )
    assert rc == 0
    assert called == []  # rest-tier-only queue: no recovery point at all
    assert len(calls()) == 2


def test_plain_plan_fn_crash_protects_unconditionally(emerge_stub, ok_compat, tmp_path, capsys):
    """D4: tiers unavailable -> point requested unconditionally;
    point failure -> rc 5 (noninteractive)."""
    binary, calls = emerge_stub

    def crash(args, tiers):
        raise RuntimeError("resolver exploded")

    called = []
    failed = Protection(run_id="x", failed=True)
    rc = cli.main(
        ["--noninteractive", "sys-apps/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=crash,
        protect_fn=lambda run, plan: (called.append(plan), failed)[1],
    )
    assert rc == 5
    assert called == [None]  # protect demanded despite the missing plan
    assert calls() == [["sys-apps/foo", "--pretend"]]  # merge blocked
    err = capsys.readouterr().err
    assert "plan enrichment skipped" in err
    assert "unresolvable queue" in err


def test_resume_rerun_plan_failure_keeps_incident_state(emerge_stub, ok_compat, monkeypatch, tmp_path):
    """Another plan failure on an already-INCIDENT run: no IllegalTransition crash."""
    binary, calls = emerge_stub
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "3")
    run = state.new_run(["sys-apps/foo"], Mode(noninteractive=True))
    run.state = state.INCIDENT
    run.incident = {"class": "block"}
    state.save_run(run, runs_dir=tmp_path)

    rc = cli.main(
        ["--noninteractive", "--resume"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: pytest.fail("plan_fn must not run after plan resolve failed"),
    )
    assert rc == 3
    assert calls() == [["--pretend"]]  # plan resolve failed; merge never ran
    after = json.loads((tmp_path / f"{run.run_id}.json").read_text())
    assert after["state"] == "INCIDENT"
    assert after["incident"]["class"] == "plan-failed"


def test_alias_risk_flag_full_auto_merge(emerge_stub, ok_compat, tmp_path):
    """e2e: --noninteractive --i-understand-the-risks -a is autonomous; emerge never saw it."""
    binary, calls = emerge_stub
    rc = cli.main(
        ["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "hint")]),
    )
    assert rc == 0
    assert calls() == [["app-misc/foo", "--pretend"], ["app-misc/foo"]]
    assert all("--i-understand" not in arg for call in calls() for arg in call)


def _failing_stub_env(monkeypatch):
    monkeypatch.setenv("EMERGE_STUB_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "0")


def test_merge_failure_tier1_tty_offer_restores(emerge_stub, ok_compat, monkeypatch, tmp_path):
    """system-rollback: tier<=4 failure with a point + TTY consent -> rollback
    executed and documented."""
    binary, calls = emerge_stub
    _failing_stub_env(monkeypatch)
    monkeypatch.setattr(builtins, "input", lambda p="": "y")
    prot = Protection(run_id="x", archive_dir="/tmp/point")
    seen = []
    rc = cli.main(
        ["sys-apps/critical"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-apps/critical-1.0", 1, "hint")]),
        protect_fn=lambda run, plan: prot,
        rollback_executor=lambda p: seen.append(p.archive_dir),
    )
    assert rc == 1  # emerge's exit code is preserved
    assert seen == ["/tmp/point"]
    run = next(tmp_path.glob("*.json"))
    assert json.loads(run.read_text())["rollback"] == "restored"


def test_merge_failure_offer_declined_keeps_artifacts(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    _failing_stub_env(monkeypatch)
    monkeypatch.setattr(builtins, "input", lambda p="": "n")
    cleaned = []
    restored = []
    rc = cli.main(
        ["sys-apps/critical"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("sys-apps/critical-1.0", 1, "hint")]),
        protect_fn=lambda run, plan: Protection(run_id="x", archive_dir="/tmp/point"),
        cleanup_fn=lambda p: cleaned.append(1) or [],
        rollback_executor=lambda p: restored.append(1),
    )
    assert rc == 1
    assert restored == [] and cleaned == []  # refusal: nothing restored, artifacts intact


def test_merge_failure_noninteractive_hints_without_restoring():
    """Seam test: noninteractive without the flag — a hint only, artifacts intact.
    (Unreachable through main: the autonomy gate will not let a tier<=4 merge run.)"""
    from aimerge.cli import _offer_rollback
    from aimerge.flags import Mode
    from aimerge.state import RunState

    restored = []
    run = RunState(run_id="r")
    _offer_rollback(
        Mode(noninteractive=True),
        Protection(run_id="x", archive_dir="/tmp/point"),
        run,
        executor=lambda p: restored.append(1),
    )
    assert restored == [] and run.rollback == "offered-skipped"


def test_merge_failure_rest_tier_has_no_offer(emerge_stub, ok_compat, monkeypatch, tmp_path):
    binary, calls = emerge_stub
    _failing_stub_env(monkeypatch)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("must not ask"))
    called = []
    rc = cli.main(
        ["sys-apps/relax"],
        emerge_binary=binary,
        runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
        rollback_fn=lambda *a, **k: called.append(1),
    )
    assert rc == 1 and called == []  # rest-tier: no point — no offer


# --- wire-agent-apply-loop: repair ladder (H5) ---

def _repair_agent(monkeypatch, tmp_path):
    """Endpoint + scripted client + rules: _maybe_agent yields a proposal."""
    (tmp_path / "aimerge.json").write_text(
        '{"endpoint": "http://127.0.0.1:9/v1", "model": "m"}')
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "core.md").write_text("Be terse.")
    monkeypatch.setenv("AIMERGE_PROMPTS_DIR", str(rules))
    monkeypatch.setattr(cli.portage_compat, "emerge_info", lambda: "")

    class ProposalClient:
        def __init__(self, cfg, verbose=False):
            pass

        def chat(self, messages, tools=None, temperature=0.2):
            from aimerge.llm import Response
            return Response(content="PROPOSAL: a plain retry should clear it")

        def render(self, resp, stream=None):
            if resp.content:
                print(resp.content, file=stream or sys.stdout)

    scripted = ProposalClient(None)
    monkeypatch.setattr(cli, "LLMClient", lambda cfg, **kw: scripted)


def _run_states(tmp_path) -> list[dict]:
    return [json.loads(f.read_text())
            for f in tmp_path.glob("*.json") if f.name != "cfg.json"]


def test_repair_matrix_responsibility_applies_retry(repair_stub, ok_compat, monkeypatch,
                                                    tmp_path, capsys):
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging app-misc/foo-1.0")
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
    )
    out, err = capsys.readouterr()
    assert rc == 0  # the retry fixed it: the run finished successfully
    assert "applied repair variant [retry]" in err and "autonomy matrix:" in err
    assert _run_states(tmp_path)[0]["repair"] == [
        # the report carries the undo of what the loop applied (spec: run-reporting
        # "Post-run digest"); a retry changes nothing, and the wording says so
        {"attempt": 1, "variant": "retry", "undo": "no file is changed", "retry_rc": 0}]
    assert len(calls()) == 3  # pretend + failed merge + retry


def test_repair_noninteractive_rest_tier_auto_applies(repair_stub, ok_compat, monkeypatch,
                                                      tmp_path, capsys):
    """Spec scenario: --noninteractive + rest-tier -> applied without a question."""
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging app-misc/foo-1.0")
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("must not ask"))
    rc = cli.main(
        ["sys-apps/thing", "--noninteractive"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
    )
    out, err = capsys.readouterr()
    assert rc == 0
    assert "applied repair variant [retry]" in err  # the matrix rationale always prints
    assert "auto-repair at `rest` allowed" in err  # the tier is named by name (name-risk-tiers)
    assert len(calls()) == 3


def test_repair_matrix_no_consent_stays_advisory(emerge_stub, ok_compat, monkeypatch,
                                                 tmp_path, capsys):
    """The matrix gives no AUTO without the flag (plan-failed -> tier 1): refusal, failure rc."""
    binary, calls = emerge_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_PRETEND_RC", "1")
    monkeypatch.setenv("EMERGE_STUB_ERR", "!!! Unable to resolve --or slot conflict")
    rc = cli.main(["sys-apps/thing"], emerge_binary=binary, runs_dir=str(tmp_path))
    out, err = capsys.readouterr()
    assert rc == 1  # refusal = the old advisory behaviour
    assert "auto-repair refused" in err
    assert "PROPOSAL" in err  # the proposal is still in the output
    assert _run_states(tmp_path)[0]["repair"] == []
    assert len(calls()) == 1  # system untouched: a single resolve


def test_repair_audit_unwritable_fail_closed(repair_stub, ok_compat, monkeypatch,
                                             tmp_path, capsys):
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging")
    monkeypatch.setattr(cli.gate_mod, "audit", lambda *a, **k: False)
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
    )
    out, err = capsys.readouterr()
    assert rc == 1
    assert "decision audit unwritable — fail-closed" in err
    assert _run_states(tmp_path)[0]["repair"] == []
    assert len(calls()) == 2  # without the audit: neither an apply nor a retry


def test_repair_interactive_gate_applies_choice(repair_stub, ok_compat, monkeypatch,
                                                tmp_path, capsys):
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging")
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
        input_fn=lambda prompt="": "1", confirm_fn=lambda prompt="": True,
    )
    out, err = capsys.readouterr()
    assert rc == 0
    assert "applied repair variant [retry]" in err
    assert _run_states(tmp_path)[0]["repair"] == [
        # the report carries the undo of what the loop applied (spec: run-reporting
        # "Post-run digest"); a retry changes nothing, and the wording says so
        {"attempt": 1, "variant": "retry", "undo": "no file is changed", "retry_rc": 0}]


def test_repair_interactive_refusal_keeps_exit_code(repair_stub, ok_compat, monkeypatch,
                                                    tmp_path, capsys):
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging")
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    answers = iter(["y", "q"])  # consent to merge first, refuse the repair variant
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
        input_fn=lambda prompt="": next(answers), confirm_fn=lambda prompt="": pytest.fail("no ask"),
    )
    out, err = capsys.readouterr()
    assert rc == 1  # emerge's last failure exit code
    assert "consent gate: quit — system untouched" in err
    assert _run_states(tmp_path)[0]["repair"] == []
    assert len(calls()) == 2


def test_repair_limit_two_cycles_then_report(emerge_stub, ok_compat, monkeypatch,
                                             tmp_path, capsys):
    binary, calls = emerge_stub
    _repair_agent(monkeypatch, tmp_path)
    _failing_stub_env(monkeypatch)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging")
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
    )
    out, err = capsys.readouterr()
    assert rc == 1
    assert "repair limit (2 apply->retry cycles) reached" in err
    repair = _run_states(tmp_path)[0]["repair"]
    assert [r["variant"] for r in repair] == ["retry", "retry"]
    assert all(r["retry_rc"] == 1 for r in repair)
    assert len(calls()) == 4  # pretend + merge + 2 retries, the third cycle not started


def test_repair_without_agent_no_gate_offer(emerge_stub, ok_compat, monkeypatch,
                                            tmp_path, capsys):
    """No endpoint — repair cycles never engage at all (advisory floor)."""
    binary, calls = emerge_stub
    _failing_stub_env(monkeypatch)
    monkeypatch.setenv("EMERGE_STUB_ERR", "io-error while merging")
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("must not ask"))
    rc = cli.main(["sys-apps/thing", "--noninteractive"],
                  emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    out, err = capsys.readouterr()
    assert rc == 1
    assert "consulting agent" not in err and "consent gate" not in err


def test_repair_env_retry_variant_passes_environment(repair_stub, ok_compat, monkeypatch,
                                                     tmp_path, capsys):
    binary, calls = repair_stub
    _repair_agent(monkeypatch, tmp_path)
    monkeypatch.setenv("EMERGE_STUB_ERR", "These packages are not keyworded: app-misc/foo-1.0")
    rc = cli.main(
        ["sys-apps/thing", "--i-understand-the-risks"],
        emerge_binary=binary, runs_dir=str(tmp_path),
        plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]),
    )
    out, err = capsys.readouterr()
    assert rc == 0
    assert "applied repair variant [env-accept-keywords]" in err  # most specific AUTO
    log_lines = [l for l in (c[-1] for c in calls()) if l.startswith("|ACCEPT_KEYWORDS=")]
    # pretend, merge (no env), merge with env — only the retry carries ACCEPT_KEYWORDS
    assert log_lines == ["|ACCEPT_KEYWORDS=", "|ACCEPT_KEYWORDS=", "|ACCEPT_KEYWORDS=~amd64"]


def test_apply_action_package_edit_idempotent(tmp_path, capsys):
    etc = tmp_path / "etc"
    etc.mkdir()
    run = state.RunState(run_id="r1", argv=[])
    action = {"type": "package-edit", "kind": "unmask",
              "lines": ["app-misc/foo"], "reason": "repair"}
    cli._apply_action(action, run=run, etc_dir=str(etc))
    cli._apply_action(action, run=run, etc_dir=str(etc))
    out, err = capsys.readouterr()
    assert "already present — skipped" in err
    lines = (etc / "package.unmask").read_text().splitlines()
    assert sum(1 for ln in lines if ln.split()[:1] == ["app-misc/foo"]) == 1


def test_apply_action_skips_a_duplicate_in_the_license_file(tmp_path, capsys):
    """Design D5: the skip line names the channel file — the license kind reads
    `package.license`, so that is the file the operator is told about."""
    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "package.license").write_text("app-misc/foo *NEEDED-licence\n")
    run = state.RunState(run_id="r1", argv=[])
    action = {"type": "package-edit", "kind": "accept_license",
              "lines": ["app-misc/foo *NEEDED-licence"], "reason": "licence"}
    assert cli._apply_action(action, run=run, etc_dir=str(etc))["status"] == "applied"
    err = capsys.readouterr().err
    assert "package.license: 'app-misc/foo *NEEDED-licence' already present — skipped" in err
    assert not (etc / "package.accept_license").exists()
    assert (etc / "package.license").read_text() == "app-misc/foo *NEEDED-licence\n"


def test_apply_action_package_edit_refusal_names_the_destination(tmp_path, capsys):
    """Design D4: an unwritable destination is a printed refusal naming the
    file — never the `IsADirectoryError` traceback the append used to raise."""
    etc = tmp_path / "etc"
    (etc / "package.accept_keywords" / "app-container").mkdir(parents=True)
    run = state.RunState(run_id="r1", argv=[])
    res = cli._apply_action(
        {"type": "package-edit", "kind": "accept_keywords",
         "lines": ["=app-container/edk2-bin-2024 ~amd64"], "reason": "repair"},
        run=run, etc_dir=str(etc))
    assert res["status"] == "rejected" and res["retry_cycle"]
    assert res["path"].endswith("package.accept_keywords/app-container")
    err = capsys.readouterr().err
    assert "package-edit refused" in err and "app-container" in err
    # nothing was created, nothing of the user's tree was touched
    assert [p.name for p in (etc / "package.accept_keywords").iterdir()] == ["app-container"]


def test_incident_flow_counts_a_channel_refusal_as_a_repair_cycle(tmp_path, capsys):
    """Design D5: a channel refusal does not heal itself between rounds, so it
    counts against REPAIR_LIMIT — the failure loop cannot spin on it."""
    etc = tmp_path / "etc"
    (etc / "package.unmask" / "app-misc").mkdir(parents=True)  # the file is a directory
    run = state.RunState(run_id="r1", argv=["app-misc/foo"])
    run.incident = {"class": "mask", "argv": ["app-misc/foo"]}
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")])
    applied = None
    for _ in range(3):
        applied = cli._incident_flow(run, Mode(responsibility=True), plan,
                                     audit_path=str(tmp_path / "decisions.log"),
                                     etc_dir=str(etc), interactive=False, world=[])
    assert applied is None  # the third pass never started: the limit stopped it
    assert [r["variant"] for r in run.repair] == ["package-unmask", "package-unmask"]
    assert all(r.get("rejected") for r in run.repair)
    err = capsys.readouterr().err
    assert err.count("package-edit refused") == 2
    assert "repair limit (2 apply->retry cycles) reached" in err
    assert [p.name for p in (etc / "package.unmask").iterdir()] == ["app-misc"]


def test_apply_action_unknown_type_fail_closed(tmp_path):
    run = state.RunState(run_id="r1", argv=[])
    with pytest.raises(ValueError, match="unknown repair action"):
        cli._apply_action({"type": "curl-pipe-bash"}, run=run, etc_dir=str(tmp_path))


def test_typed_variants_whitelist_by_class():
    from aimerge.agent import typed_variants

    plain = typed_variants({"class": "unknown", "argv": ["=sys-apps/x-1"]}, arch="amd64")
    assert [v["key"] for v in plain] == ["retry"]
    masked = typed_variants({"class": "mask", "argv": ["app-misc/foo"]}, arch="amd64")
    assert [v["key"] for v in masked] == ["retry", "package-unmask"]
    assert masked[1]["action"]["kind"] == "unmask"
    kw = typed_variants({"class": "keywords", "argv": []}, arch="amd64")
    assert [v["key"] for v in kw] == ["retry", "env-accept-keywords"]
    assert kw[1]["action"]["env"] == {"ACCEPT_KEYWORDS": "~amd64"}


# --- consent dialog (spec: consent-dialogue, tasks 4.2) ---

MASKED_STUB_ERR = ("!!! app-container/edk2-bin-2024:0 is masked by: "
                   "package.accept_keywords, ~amd64 keyword required\n"
                   "Total: 1 packages")


def _consent_protect(sink):
    def protect(run, plan):
        sink.append("protect")
        return Protection(run_id=run.run_id)

    return protect


def test_plain_interactive_consent_before_protect(emerge_stub, ok_compat, monkeypatch,
                                                  tmp_path, capsys):
    """BREAKING (task 2.2/2.3): the plain run asks now — and asks BEFORE the
    recovery point exists."""
    binary, calls = emerge_stub
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    events = []

    def _input(prompt=""):
        events.append(("answer", prompt))
        return "y"

    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "h")]),
                  protect_fn=_consent_protect(events), input_fn=_input)
    assert rc == 0
    assert events[0][0] == "answer" and "Your choice" in events[0][1]
    assert events[1] == "protect"
    assert any(not any(a in ("--pretend", "-p") for a in c) for c in calls())
    err = capsys.readouterr().err
    assert "recovery point contract" in err  # contract shown in the question


def test_plain_interactive_abort_changes_nothing(emerge_stub, ok_compat, monkeypatch,
                                                 tmp_path, capsys):
    binary, calls = emerge_stub
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    protected = []
    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "h")]),
                  protect_fn=_consent_protect(protected),
                  input_fn=lambda prompt="": "q")
    assert rc == 130  # deliberate nonzero abort, no merge ran
    assert protected == []
    assert calls() and all(any(a in ("--pretend", "-p") for a in c) for c in calls())
    err = capsys.readouterr().err
    assert "operator aborted; nothing changed" in err
    assert "aimerge --resume" in err  # survive-the-session hint (task 2.4)
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["state"] != "DONE"  # resumable, not finished


def test_consent_degraded_repair_reresolve_then_merge(ok_compat, monkeypatch,
                                                      tmp_path, capsys):
    """degraded -> typed fix from the menu -> re-resolve -> rebuilt menu ->
    merge (task 1.4/4.2). The stub flips to clean once the accept_keywords
    file the whitelist interpreter writes exists."""
    stub = tmp_path / "emerge"
    stub.write_text("""#!/usr/bin/env python3
import os, sys
log = os.environ.get("EMERGE_STUB_LOG")
if log:
    with open(log, "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\\n")
print("[ebuild  N    ] app-misc/foo-1.0")
print("Total: 1 packages")
if not os.path.exists(os.environ.get("EMERGE_STUB_FIXFILE", "")):
    print(os.environ["EMERGE_STUB_ERR"], file=sys.stderr)
sys.exit(0)
""")
    stub.chmod(stub.stat().st_mode | 0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("EMERGE_STUB_LOG", str(log))
    monkeypatch.setenv("EMERGE_STUB_ERR", MASKED_STUB_ERR)
    etc = tmp_path / "etc"
    monkeypatch.setenv("EMERGE_STUB_FIXFILE", str(etc / "package.accept_keywords"))
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    answers = iter(["1", "y"])  # menu item 1 = the typed accept_keywords fix
    rc = cli.main(["app-misc/foo"], emerge_binary=str(stub), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers), etc_dir=str(etc))
    assert rc == 0
    written = (etc / "package.accept_keywords").read_text()
    assert "=app-container/edk2-bin-2024 ~amd64" in written
    calls = [line.split() for line in log.read_text().splitlines()]
    assert len(calls) == 3  # plan, re-plan after repair, merge
    assert not any(a in ("--pretend", "-p") for a in calls[-1])
    err = capsys.readouterr().err
    assert "re-resolved after repair: plan is clean now" in err
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["state"] == "DONE"
    assert saved["consent_repairs"][0]["variant"] == "ak-app-container/edk2-bin-2024"


def _fixfile_stub(tmp_path, monkeypatch, err_text):
    """Stub emerge that turns clean once EMERGE_STUB_FIXFILE exists (the file
    the channel writes), logging every argv."""
    stub = tmp_path / "emerge"
    stub.write_text("""#!/usr/bin/env python3
import os, sys
log = os.environ.get("EMERGE_STUB_LOG")
if log:
    with open(log, "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\\n")
print("[ebuild  N    ] app-misc/foo-1.0")
print("Total: 1 packages")
if not os.path.exists(os.environ.get("EMERGE_STUB_FIXFILE", "")):
    print(os.environ["EMERGE_STUB_ERR"], file=sys.stderr)
sys.exit(0)
""")
    stub.chmod(stub.stat().st_mode | 0o755)
    monkeypatch.setenv("EMERGE_STUB_LOG", str(tmp_path / "calls.log"))
    monkeypatch.setenv("EMERGE_STUB_ERR", err_text)
    return stub


def test_consent_repair_writes_the_category_file(ok_compat, monkeypatch, tmp_path, capsys):
    """End-to-end on the category layout (spec: repair-actions): the consented
    line lands in package.accept_keywords/<category>, the re-resolve is clean,
    the merge runs — and the dialog named that file before writing it."""
    etc = tmp_path / "etc"
    ak = etc / "package.accept_keywords"
    ak.mkdir(parents=True)
    (ak / "sys-apps").write_text("sys-apps/user ** # theirs\n")
    monkeypatch.setenv("EMERGE_STUB_FIXFILE", str(ak / "app-container"))
    stub = _fixfile_stub(tmp_path, monkeypatch, MASKED_STUB_ERR)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    answers = iter(["1", "y"])
    rc = cli.main(["app-misc/foo"], emerge_binary=str(stub), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers), etc_dir=str(etc))
    assert rc == 0
    assert ak.is_dir()  # the directory was never replaced by a file
    written = (ak / "app-container").read_text()
    assert written.startswith("=app-container/edk2-bin-2024 ~amd64 # aimerge: ")
    assert len(written.splitlines()) == 1
    assert (ak / "sys-apps").read_text() == "sys-apps/user ** # theirs\n"  # neighbour intact
    err = capsys.readouterr().err
    assert "edit: package.accept_keywords/app-container: =app-container/edk2-bin-2024 ~amd64" in err
    assert f"editing {ak}/app-container: + =app-container/edk2-bin-2024 ~amd64" in err
    assert "re-resolved after repair: plan is clean now" in err
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["consent_repairs"][0]["variant"] == "ak-app-container/edk2-bin-2024"


def test_consent_shows_the_menu_again_after_a_refused_write(ok_compat, monkeypatch,
                                                            tmp_path, capsys):
    """Design D5: a channel refusal is not an exit — the menu comes back with
    the reason already printed, and `q` leaves the system untouched."""
    etc = tmp_path / "etc"
    ak = etc / "package.accept_keywords"
    (ak / "app-container").mkdir(parents=True)  # the destination is a directory
    monkeypatch.setenv("EMERGE_STUB_FIXFILE", str(etc / "never-appears"))
    stub = _fixfile_stub(tmp_path, monkeypatch, MASKED_STUB_ERR)
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    answers = iter(["1", "q"])  # the fix, it is refused, then the way out
    rc = cli.main(["app-misc/foo"], emerge_binary=str(stub), runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers), etc_dir=str(etc))
    assert rc == 130  # aborted, nothing merged
    err = capsys.readouterr().err
    # the menu is rendered once per round: the refused one, then the same menu again
    assert err.count("[q] quit (no changes)") == 2
    assert "package-edit refused" in err
    assert "operator aborted; nothing changed" in err
    assert [p.name for p in ak.iterdir()] == ["app-container"]  # nothing written
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["consent_repairs"] == []  # a refusal is not a fix


def test_ask_interactive_consent_y_is_the_legacy_yes(emerge_stub, ok_compat,
                                                     monkeypatch, tmp_path, capsys):
    """-a equivalence (task 2.1): the dialog replaces Proceed?, 'y' still merges."""
    binary, calls = emerge_stub
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    rc = cli.main(["-a", "app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": "y")
    assert rc == 0
    assert any(not any(a in ("--pretend", "-p") for a in c) for c in calls())
    captured = capsys.readouterr()
    assert "STUB-OUT line1" in captured.out  # only emerge's own bytes on stdout
    err = captured.err  # the dialogue is aimerge's own text (design D5)
    assert "recovery point contract" in err
    assert "merge the queue as shown" in err
    # decision block separation survives in the pipe without any color codes
    assert "── decisions" in err and "\x1b" not in err


def test_ask_interactive_consent_n_keeps_zero_code(emerge_stub, ok_compat,
                                                   monkeypatch, tmp_path, capsys):
    """-a equivalence (task 2.1): abort exits 0 like the old 'n' — and creates
    nothing (D3), so there is not even a point to clean up."""
    binary, calls = emerge_stub
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)
    protected = []
    rc = cli.main(["-a", "app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=_consent_protect(protected),
                  input_fn=lambda prompt="": "n")
    assert rc == 0
    assert protected == []
    assert all(any(a in ("--pretend", "-p") for a in c) for c in calls())
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["state"] == "DONE"
    assert "operator aborted" in capsys.readouterr().err


def test_noninteractive_never_sees_the_consent_dialog(emerge_stub, ok_compat,
                                                      monkeypatch, tmp_path):
    binary, calls = emerge_stub

    def no_input(prompt=""):
        raise AssertionError("question-free runs must not be asked")

    monkeypatch.setattr(builtins, "input", no_input)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "app-misc/foo"],
                  emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id))
    assert rc == 0


# --- whitelisted commands via the consent menu (spec: repair-actions) ---------

WORLD_STUB_ERR = ("!!! Problems have been detected with your world file\n"
                  "!!! Please run emaint --fix world\n")

FLIP_STUB = """#!/usr/bin/env python3
import os, sys
log = os.environ.get("EMERGE_STUB_LOG")
if log:
    with open(log, "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\\n")
print("[ebuild  N    ] app-misc/foo-1.0")
print("Total: 1 packages")
if not os.path.exists(os.environ.get("EMERGE_STUB_FIXFILE", "")):
    print(os.environ["EMERGE_STUB_ERR"], file=sys.stderr)
sys.exit(0)
"""


def _flip_stub(tmp_path, monkeypatch, err):
    stub = tmp_path / "emerge"
    stub.write_text(FLIP_STUB)
    stub.chmod(stub.stat().st_mode | 0o755)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("EMERGE_STUB_LOG", str(log))
    monkeypatch.setenv("EMERGE_STUB_ERR", err)
    fixfile = tmp_path / "fixed-marker"
    monkeypatch.setenv("EMERGE_STUB_FIXFILE", str(fixfile))
    return str(stub), log, fixfile


def test_consent_degraded_emaint_world_fix_executes(ok_compat, monkeypatch,
                                                    tmp_path, capsys):
    """emaint --fix world as a consent menu command (tasks 5.x): world backup
    first, fixed argv, pre-execution audit line, repair journaled, clean
    re-plan follows."""
    from aimerge import gate as gate_mod, whitelist

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    emaint = bin_dir / "emaint"
    emaint.write_text("#!/usr/bin/env python3\n"
                      "import os, sys\n"
                      "with open(os.environ['EMAINT_STUB_LOG'], 'a') as f:\n"
                      "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
                      "open(os.environ['EMERGE_STUB_FIXFILE'], 'a').close()\n"
                      "print('>> Regenerating world file dependencies... done!')\n")
    emaint.chmod(emaint.stat().st_mode | 0o755)
    elog = tmp_path / "emaint.log"
    monkeypatch.setenv("EMAINT_STUB_LOG", str(elog))
    monkeypatch.setenv("PATH", str(bin_dir) + ":" + os.environ["PATH"])

    binary, _, _ = _flip_stub(tmp_path, monkeypatch, WORLD_STUB_ERR)
    world = tmp_path / "world"
    world.write_text("app-misc/foo\n")
    monkeypatch.setattr(whitelist, "WORLD_FILE", str(world))
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)

    answers = iter(["1", "y"])  # 1 = emaint fix, then yes to the clean merge
    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers))
    assert rc == 0
    assert elog.read_text().strip() == "--fix world"  # fixed argv, nothing else
    backups = list(tmp_path.glob("world.aimerge.*.bak"))
    assert backups and "app-misc/foo" in backups[0].read_text()

    audit = [json.loads(ln) for ln in
             open(gate_mod.AUDIT_PATH).read().splitlines() if ln.strip()]
    cmd = next(e for e in audit if e.get("decision") == "command-execute")
    assert cmd["argv"] == ["emaint", "--fix", "world"]
    assert cmd["backup"] == str(backups[0]) and "restore" in cmd["undo"]

    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved["consent_repairs"][0]["variant"] == "emaint-world"
    assert saved["state"] == "DONE"
    err = capsys.readouterr().err
    assert "re-resolved after repair: plan is clean now" in err
    assert "Regenerating world file dependencies" in err  # command output surfaced


def test_noninteractive_never_executes_world_fix_command(ok_compat, monkeypatch,
                                                         tmp_path, capsys):
    """The new actions obey the autonomy matrix: question-free runs keep them
    at advice — emaint is never executed without an operator."""
    from aimerge import whitelist

    binary, calls, fixfile = _flip_stub(tmp_path, monkeypatch, WORLD_STUB_ERR)
    world = tmp_path / "world"
    world.write_text("app-misc/foo\n")
    monkeypatch.setattr(whitelist, "WORLD_FILE", str(world))

    def no_input(prompt=""):
        raise AssertionError("question-free runs must not be asked")

    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=no_input)
    assert rc == 0
    assert not fixfile.exists()  # the (stub) world fix never ran
    assert not list(tmp_path.glob("world.aimerge.*.bak"))  # nor its backup
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved.get("consent_repairs", []) == []


def test_deselect_no_effect_never_reoffered(emerge_stub, ok_compat, monkeypatch,
                                            tmp_path, capsys):
    """spec: repair-actions / design D4 — a deselect that ran without effect
    (portage exits 0 even on 'No matching atoms found in "world"') must not
    come back as an executable item and must not be counted as a repair."""
    from aimerge import gate as gate_mod
    from aimerge import portage_compat, whitelist

    binary, _log, _fix = _flip_stub(tmp_path, monkeypatch,
                                    "!!! dev-libs/jemalloc-5.4.0-r2 conflicts with app-misc/foo-1.0\n")
    world = tmp_path / "world"
    world.write_text("dev-libs/jemalloc\n")
    monkeypatch.setattr(whitelist, "WORLD_FILE", str(world))
    real_atoms = portage_compat.world_atoms
    monkeypatch.setattr(portage_compat, "world_atoms",
                        lambda path=str(world): real_atoms(path))
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)

    answers = iter(["1", "q"])  # run the deselect, then quit on the rebuilt menu
    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers))
    assert rc != 0  # quit
    out = capsys.readouterr()
    assert "no effect" in out.out + out.err
    assert "emerge --deselect dev-libs/jemalloc" in out.out + out.err  # manual command
    # the stub emerge ran the deselect exactly once — the menu did not re-offer it
    calls = [ln.split() for ln in (tmp_path / "calls.log").read_text().splitlines()]
    assert [c for c in calls if "--deselect" in c] == [["--deselect", "dev-libs/jemalloc"]]
    # audited as a no-effect, journaled as NOT a repair
    audit = [json.loads(ln) for ln in
             pathlib.Path(gate_mod.AUDIT_PATH).read_text().splitlines() if ln.strip()]
    eff = [e for e in audit if e.get("decision") == "command-effect"]
    assert eff and eff[-1]["changed"] is False
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert saved.get("consent_repairs", []) == []
    assert "ran this run without effect" in out.out + out.err  # moved to manual lines


def test_deselect_effective_is_counted_as_repair(emerge_stub, ok_compat, monkeypatch,
                                                 tmp_path, capsys):
    """The honest positive path: when the line really leaves the world file,
    the run counts the repair (no no-effect wording anywhere)."""
    from aimerge import gate as gate_mod
    from aimerge import portage_compat, whitelist

    binary, _log, _fix = _flip_stub(tmp_path, monkeypatch,
                                    "!!! dev-libs/jemalloc-5.4.0-r2 conflicts with app-misc/foo-1.0\n")
    world = tmp_path / "world"
    world.write_text("dev-libs/jemalloc\n")
    monkeypatch.setattr(whitelist, "WORLD_FILE", str(world))
    real_atoms = portage_compat.world_atoms
    monkeypatch.setattr(portage_compat, "world_atoms",
                        lambda path=str(world): real_atoms(path))
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)

    import subprocess as sp

    real_run = sp.run  # capture before wrapping: the default runner is bound at import

    class _Proc:
        returncode, stdout, stderr = 0, '>>> Removing from "world" favorites file\n', ""

    def runner(argv, **kwargs):  # a deselect that touches the favorites file
        if "--deselect" in argv:
            world.write_text("")
            return _Proc()
        return real_run(argv, **kwargs)

    real_execute = whitelist.execute

    def execute(name, slots, **kw):  # inject the runner for the deselect command
        if name == "emerge-deselect":
            kw["runner"] = runner
        return real_execute(name, slots, **kw)

    monkeypatch.setattr(whitelist, "execute", execute)
    answers = iter(["1", "q"])
    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id),
                  input_fn=lambda prompt="": next(answers))
    assert rc != 0  # quit on the rebuilt menu
    out = capsys.readouterr()
    assert "no effect" not in out.out + out.err
    audit = [json.loads(ln) for ln in
             pathlib.Path(gate_mod.AUDIT_PATH).read_text().splitlines() if ln.strip()]
    eff = [e for e in audit if e.get("decision") == "command-effect"]
    assert eff and eff[-1]["changed"] is True
    saved = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert [r["variant"] for r in saved["consent_repairs"]] == ["deselect-dev-libs/jemalloc"]
    assert "no effect" not in out.out + out.err


# --- news digest in the run report (spec: repair-actions, design D5) ----------

ESELECT_STUB = """#!/usr/bin/env python3
import sys
if sys.argv[2] == "list":
    print(" [1: 1 of 1 ] GLSA 202611-01 [2026-11-20] (unread)")
else:
    print("Affected: dev-libs/openssl. Multiple vulnerabilities, upgrade soon.")
sys.exit(0)
"""


def _eselect_stub(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    eselect = bin_dir / "eselect"
    eselect.write_text(ESELECT_STUB)
    eselect.chmod(eselect.stat().st_mode | 0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + ":" + os.environ["PATH"])


def test_pretend_report_carries_news_digest(emerge_stub, ok_compat, monkeypatch,
                                            tmp_path, capsys):
    """No endpoint: the digest is still produced (deterministic) — the GLSA
    id/title is in the report and nobody is sent to read the news manually."""
    binary, calls = emerge_stub
    _eselect_stub(tmp_path, monkeypatch)
    rc = cli.main(["app-misc/foo", "--pretend"], emerge_binary=binary,
                  runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]))
    assert rc == 0
    err = capsys.readouterr().err
    assert "news digest: 1 unread item(s)" in err
    assert "GLSA 202611-01" in err and "2026-11-20" in err
    assert "eselect news read" not in err and "manually" not in err


def test_mutation_report_carries_llm_news_digest(emerge_stub, ok_compat, monkeypatch,
                                                 tmp_path, capsys):
    """With an endpoint the model digest (from the read bodies) replaces the
    raw title list in the mutation-mode report."""
    binary, calls = emerge_stub
    _eselect_stub(tmp_path, monkeypatch)
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"endpoint": "http://endpoint.invalid/v1",
                               "model": "m"}))
    monkeypatch.setenv("AIMERGE_CONFIG", str(cfg))

    seen = []

    class FakeNewsClient:
        def __init__(self, cfg, verbose=False):
            pass

        def chat(self, messages, **kw):
            seen.append(messages)
            return {"choices": [{"message": {
                "content": "item 1: OpenSSL vulns, affects dev-libs/openssl, high"}}]}

    monkeypatch.setattr(cli, "LLMClient", FakeNewsClient)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    rc = cli.main(["app-misc/foo"], emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]),
                  protect_fn=lambda run, plan: Protection(run_id=run.run_id))
    assert rc == 0
    captured = capsys.readouterr()
    captured_err = captured.out + captured.err
    assert "news digest: 1 unread item(s)" in captured_err
    assert "OpenSSL vulns" in captured_err  # the digest, not just the title
    news_calls = [m for m in seen if any("news briefer" in str(x) for x in m)]
    assert news_calls and "Affected: dev-libs/openssl" in news_calls[0][1]["content"]


def test_changelog_digest_gets_resolved_language(emerge_stub, ok_compat, monkeypatch, tmp_path):
    """Post-run changelog digest must receive the normalized language
    (spec: config-prompts) — cfg value "ru", prompt directive "Russian"."""
    binary, _ = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True, language="ru")
    seen = {}

    def capture(**kw):
        seen.update(kw)
        return "aimerge changelog digest (raw):\n- none"

    monkeypatch.setattr(cli.changelog, "collect_digest", capture)
    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
                  str(binary), config_path=str(cfg), runs_dir=str(tmp_path / "runs"),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    assert seen["language"] == "Russian"


def test_changelog_mode_gets_resolved_language(monkeypatch, tmp_path):
    # the explicit --changelog mode resolves the language the same way
    cfg = _changelog_cfg(tmp_path, language="ru")
    seen = {}
    monkeypatch.setattr(cli.changelog, "collect_digest",
                        lambda **kw: seen.update(kw) or "d")
    assert cli._changelog_mode(str(cfg)) == 0
    assert seen["language"] == "Russian"


def test_verbose_shows_reasoning_of_post_run_clients(emerge_stub, ok_compat, monkeypatch,
                                                    tmp_path, capsys):
    """-v must surface [reasoning] from the post-run changelog client (spec:
    config-prompts, change fix-verbose-thinking-output): the print lives in
    chat(), so every constructed client shows thinking; without -v silence."""
    import io
    import json

    from aimerge import llm as llm_mod

    binary, _ = emerge_stub
    cfg = _changelog_cfg(tmp_path, changelog_digest=True, endpoint="http://localhost:1/v1")

    class _Body(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    payload = json.dumps({"choices": [{"message": {
        "content": "- nothing important", "reasoning_content": "checking news"},
        "finish_reason": "stop"}]}).encode()
    monkeypatch.setattr(llm_mod.urllib.request, "urlopen",
                        lambda req, timeout=None: _Body(payload))

    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-av", "app-misc/foo"],
                  str(binary), config_path=str(cfg), runs_dir=str(tmp_path / "r1"),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err = capsys.readouterr().err
    assert "[reasoning] checking news" in err
    assert "changelog digest" in err

    rc = cli.main(["--noninteractive", "--i-understand-the-risks", "-a", "app-misc/foo"],
                  str(binary), config_path=str(cfg), runs_dir=str(tmp_path / "r2"),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "hint")]))
    assert rc == 0
    err2 = capsys.readouterr().err
    assert "[reasoning]" not in err2 and "changelog digest" in err2


# --- the interpreter registers the overlay it writes into (design D2) ---


def _fake_portage(monkeypatch, tree):
    import types

    mod = types.ModuleType("portage")
    mod.settings = {"PORTDIR": str(tree)}
    monkeypatch.setitem(sys.modules, "portage", mod)


def test_apply_action_overlay_copy_registers_the_overlay(tmp_path, monkeypatch, capsys):
    """spec: overlay-patching "Overlay registry" — copying an ebuild is what
    makes the overlay a repository portage reads; an unregistered location is a
    fix that never takes effect."""
    from aimerge import overlay as overlay_mod

    tree = tmp_path / "portage-tree"
    (tree / "cat" / "pkg").mkdir(parents=True)
    (tree / "cat" / "pkg" / "pkg-1.0.ebuild").write_text("EAPI=8\n")
    _fake_portage(monkeypatch, tree)
    conf = tmp_path / "repos.conf"
    run = type("R", (), {"run_id": "r-1"})()
    res = cli._apply_action({"type": "overlay-copy", "cpv": "cat/pkg-1.0"}, run=run,
                            overlay_root=str(tmp_path / "ov"), overlay_repos_conf=str(conf))
    assert res["status"] == "applied"
    text = (conf / "aimerge.conf").read_text()
    assert "[aimerge]" in text and f"location = {tmp_path / 'ov'}" in text
    entry = overlay_mod.load_registry(tmp_path / "ov")["cat/pkg-1.0"]
    assert entry["registered"] is True and entry["journal_id"] == "r-1"


def test_apply_action_overlay_copy_registration_failure_is_not_fatal(tmp_path, monkeypatch,
                                                                    capsys):
    from aimerge import overlay as overlay_mod

    tree = tmp_path / "portage-tree"
    (tree / "cat" / "pkg").mkdir(parents=True)
    (tree / "cat" / "pkg" / "pkg-1.0.ebuild").write_text("EAPI=8\n")
    _fake_portage(monkeypatch, tree)
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    conf = tmp_path / "repos.conf"
    conf.mkdir()
    conf.chmod(0o500)  # the registration file cannot be written
    run = type("R", (), {"run_id": "r-2"})()
    res = cli._apply_action({"type": "overlay-copy", "cpv": "cat/pkg-1.0"}, run=run,
                            overlay_root=str(tmp_path / "ov"), overlay_repos_conf=str(conf))
    assert res["status"] == "applied"  # the copy survives an unregistered repository
    assert overlay_mod.load_registry(tmp_path / "ov")["cat/pkg-1.0"]["registered"] is False
    conf.chmod(0o700)
    assert "overlay not registered" in capsys.readouterr().err


def test_apply_action_defaults_to_the_production_repos_conf():
    """A real run registers without the caller remembering: the sandbox switch is
    opt-out, not opt-in."""
    import inspect

    from aimerge import overlay as overlay_mod

    default = inspect.signature(cli._apply_action).parameters["overlay_repos_conf"].default
    assert default == overlay_mod.REPOS_CONF


# --- the user-patch level of the ladder (spec: overlay-patching, design D3) ---


def _user_patch_tree(tmp_path):
    files = tmp_path / "tree" / "app-misc" / "foo" / "files"
    files.mkdir(parents=True)
    patch = files / "0001-fix-build.patch"
    patch.write_text("--- a\n+++ b\n")
    return tmp_path / "tree", patch


def test_apply_action_user_patch_writes_the_audited_patch(tmp_path, capsys):
    tree, patch = _user_patch_tree(tmp_path)
    patches = tmp_path / "etc" / "patches"
    run = type("R", (), {"run_id": "run7"})()
    res = cli._apply_action(
        {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": str(patch),
         "reason": "aimerge repair after 'compile' incident"},
        run=run, patches_dir=str(patches), portage_tree=str(tree))
    assert res["status"] == "applied"
    written = pathlib.Path(res["path"])
    assert written == patches / "app-misc" / "foo" / "20-aimerge-run7.diff"
    first = written.read_text().splitlines()[0]
    assert first.startswith("# aimerge:") and "run7" in first and "aimerge repair" in first
    assert "--- a" in written.read_text()  # the bytes came from the tree unchanged
    assert f"writing patch {written}" in capsys.readouterr().err


def test_apply_action_user_patch_refuses_a_path_outside_the_package(tmp_path, capsys):
    tree, _patch = _user_patch_tree(tmp_path)
    outside = tmp_path / "evil.patch"
    outside.write_text("--- a\n+++ b\n")
    run = type("R", (), {"run_id": "run8"})()
    res = cli._apply_action(
        {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": str(outside)},
        run=run, patches_dir=str(tmp_path / "patches"), portage_tree=str(tree))
    assert res["status"] == "rejected" and res["retry_cycle"] is True
    assert "user-patch refused" in capsys.readouterr().err
    assert not (tmp_path / "patches").exists() or list((tmp_path / "patches").rglob("*")) == []


def test_apply_action_user_patch_follows_no_symlink_out_of_the_tree(tmp_path):
    tree, _patch = _user_patch_tree(tmp_path)
    secret = tmp_path / "secret.patch"
    secret.write_text("--- a\n+++ b\n")
    link = tmp_path / "tree" / "app-misc" / "foo" / "files" / "escape.patch"
    link.symlink_to(secret)
    run = type("R", (), {"run_id": "run9"})()
    res = cli._apply_action(
        {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": str(link)},
        run=run, patches_dir=str(tmp_path / "patches"), portage_tree=str(tree))
    assert res["status"] == "rejected"  # realpath containment, not string prefixes


def test_apply_action_user_patch_without_a_tree_is_refused(tmp_path, capsys):
    _tree, patch = _user_patch_tree(tmp_path)
    run = type("R", (), {"run_id": "run10"})()
    res = cli._apply_action(
        {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": str(patch)},
        run=run, patches_dir=str(tmp_path / "patches"), portage_tree="")
    assert res["status"] == "rejected"
    assert "no portage tree" in capsys.readouterr().err


def test_apply_action_user_patch_is_scored_through_the_plan(tmp_path):
    """the matrix needs the level of the package the patch touches (risk-tiers):
    a patch for a boot-tier package is not a rest-tier fix"""
    from aimerge.plan import Plan, PlanEntry

    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 1, "hint")])
    spec = {"key": "k", "title": "t",
            "action": {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": "/x"}}
    assert cli._variant_tiers(spec, plan) == (1,)


# --- the stdout contract in every mode (spec: console-output "Own analysis text
#     is stderr-only", design D5) ---


@pytest.mark.parametrize("argv", [["-p", "app-misc/foo"], ["-a", "app-misc/foo"]])
def test_plan_phase_leaves_nothing_of_its_own_on_stdout(emerge_stub, ok_compat, monkeypatch,
                                                        tmp_path, capsys, argv):
    """Whether the run pretends or asks, a redirected stdout carries emerge's
    stdout and nothing else: the digest, the triage report, the news digest and
    the consent dialogue are aimerge's own text and go to stderr."""
    binary, calls = emerge_stub
    monkeypatch.setattr(cli, "_stdin_is_tty", lambda: True)  # an operator in front of -a
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    rc = cli.main(argv, emerge_binary=binary, runs_dir=str(tmp_path),
                  plan_fn=lambda a, s: Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")]))
    assert rc == 0
    captured = capsys.readouterr()
    # emerge's stdout, byte for byte and nothing else (the -a run shows it twice:
    # once for the plan phase, once for the merge)
    assert set(captured.out.splitlines()) == {"STUB-OUT line1"}
    for own_line in ("plan digest", "aimerge:"):
        assert own_line in captured.err


# --- the undo wording of an option (spec: repair-actions "Undo wording names a
#     way to undo", agent-loop-consent "Offered repair options state their undo") ---


def test_every_action_type_names_its_undo():
    """The dispatcher covers exactly the types `_apply_action` interprets: a new
    one that forgets its wording shows up here, not in one menu."""
    w = lambda a: cli._undo_wording(a, run_id="run42")
    assert "remove_by_run('run42')" in w(
        {"type": "package-edit", "kind": "unmask", "lines": ["=a/b-1 ~amd64"]})
    assert "remove_patches_by_run('run42')" in w(
        {"type": "user-patch", "cpv": "app-misc/foo-1.0", "patch_path": "/x"})
    assert "remove_package('app-misc/foo-1.0')" in w(
        {"type": "overlay-copy", "cpv": "app-misc/foo-1.0"})
    assert w({"type": "command", "name": "emerge-deselect",
              "slots": {"atom": "a/b"}}) == "emerge --noreplace a/b"
    assert ".pre-aimerge" in w({"type": "etc-update", "path": "/etc/portage/make.conf"})
    assert w({"type": "retry"}) == w({"type": "env-retry", "env": {}}) == "no file is changed"


def test_the_repair_menu_shows_the_undo_of_each_option(tmp_path, capsys):
    tree, _patch = _user_patch_tree(tmp_path)
    run = state.RunState(run_id="run42", argv=["app-misc/foo"])
    run.incident = {"class": "compile", "cpv": "app-misc/foo-1.0", "argv": ["app-misc/foo"]}
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")])
    seen = {}

    def gate_fn(variants, **kw):
        seen["variants"] = list(variants)
        return {"status": "quit"}

    applied = cli._incident_flow(run, Mode(), plan, audit_path=str(tmp_path / "log"),
                                 etc_dir=str(tmp_path / "etc"), gate_fn=gate_fn,
                                 interactive=True, world=[], patches_dir=str(tmp_path / "patches"),
                                 portage_tree=str(tree))
    assert applied is None
    by_key = {v.key: v for v in seen["variants"]}
    patch_undo = by_key["user-patch-fix"].undo
    assert "remove_patches_by_run('run42')" in patch_undo
    assert "package." not in patch_undo  # the patch level says nothing about edits
    assert by_key["retry"].undo == "no file is changed"
    # and the menu text itself carries the line, beside the risk it already shows
    text = cli.gate_mod.render(seen["variants"])
    assert "undo: remove the patches this run wrote" in text
    assert "affects levels rest" in text


def test_a_matrix_apply_records_the_undo_it_would_have_shown(tmp_path):
    """The question-free path shows no menu, so the audit line is where the undo
    has to be written (spec: agent-loop-consent "A question-free run still
    records it")."""
    tree, _patch = _user_patch_tree(tmp_path)
    run = state.RunState(run_id="run43", argv=["app-misc/foo"])
    run.incident = {"class": "compile", "cpv": "app-misc/foo-1.0", "argv": ["app-misc/foo"]}
    plan = Plan(entries=[PlanEntry("app-misc/foo-1.0", 5, "h")])
    audit = tmp_path / "decisions.log"
    applied = cli._incident_flow(run, Mode(responsibility=True), plan, audit_path=str(audit),
                                 etc_dir=str(tmp_path / "etc"), interactive=False, world=[],
                                 patches_dir=str(tmp_path / "patches"), portage_tree=str(tree))
    assert applied["key"] == "user-patch-fix"
    line = json.loads(audit.read_text().splitlines()[-1])
    assert line["decision"] == "apply" and "remove_patches_by_run('run43')" in line["undo"]


def _repair_run(run_id="run9", *, protection=None, undo="remove the patches this run wrote "
                                                           "… remove_patches_by_run('run9')"):
    run = state.RunState(run_id=run_id, argv=["app-misc/foo"])
    run.protection = protection
    run.repair = [{"attempt": 1, "variant": "user-patch-fix", "undo": undo}]
    return run


def test_the_undo_survives_a_run_that_had_no_recovery_point(tmp_path, capsys):
    """spec: run-reporting "Post-run digest" — a `rest`-tier run takes no point at
    all, so the undo has to outlive the menu even with the digest option off."""
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"show_digest": False}))
    cli._post_run_digest(_repair_run(), "", str(cfg), str(tmp_path))
    err = capsys.readouterr().err
    assert "undo: remove the patches this run wrote" in err
    assert "run digest" not in err  # nothing else of the digest appears


def test_a_run_with_a_recovery_point_keeps_the_undo_in_the_digest(tmp_path, capsys):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"show_digest": False}))
    run = _repair_run(protection={"snapshot": "/.snapshots/aimerge/run9", "archive": None})
    cli._post_run_digest(run, "", str(cfg), str(tmp_path))
    # --rollback restores the point; the run does not lecture about the second way
    assert "undo" not in capsys.readouterr().err

    cfg.write_text(json.dumps({"show_digest": True}))
    cli._post_run_digest(run, "", str(cfg), str(tmp_path))
    err = capsys.readouterr().err
    assert "run digest" in err and "repairs applied: user-patch-fix" in err
    assert "undo: remove the patches this run wrote" in err


def test_a_run_that_applied_nothing_promises_no_undo(tmp_path, capsys):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"show_digest": False}))
    cli._post_run_digest(state.RunState(run_id="run10", argv=[]), "", str(cfg), str(tmp_path))
    assert "undo" not in capsys.readouterr().err
