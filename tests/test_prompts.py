import io
import os

import pytest

from aimerge.config import Config
from aimerge import prompts
from aimerge.llm import LLMClient

ENDPOINT = os.environ.get("AIMERGE_TEST_ENDPOINT", "http://127.0.0.1:8080/v1")
MODEL = os.environ.get(
    "AIMERGE_TEST_MODEL", "qwen3.8-flash-next-unsloth-ud-q5_k_xl"
)


@pytest.fixture
def rules_dir(tmp_path, monkeypatch):
    d = tmp_path / "rules"
    (d / "rules").mkdir(parents=True)
    inner = d / "rules"
    (inner / "00-canary.md").write_text(
        "House rule: in this build the cat's name is Барсик. Never invent it."
    )
    (inner / "10-safety.md").write_text("Safety text.")
    monkeypatch.setenv(prompts.ENV_RULES_DIR, str(inner))
    return inner


def test_rules_loaded_sorted(rules_dir):
    rules = prompts.load_rules()
    assert rules.index("Барсик") < rules.index("Safety text")
    assert "## 00-canary" in rules


# --- the tier vocabulary comes from the tier service, not from the rule files
# (spec: risk-tiers, change name-risk-tiers D1) ---

def test_shipped_rules_carry_the_token_not_a_spelled_out_scale():
    rules = prompts.load_rules()  # the real prompts/rules/ directory
    assert prompts.TIER_VOCABULARY_TOKEN in rules
    # the old hand-written scale named levels the vocabulary does not know
    assert "boot-critical" not in rules and "network-remote" not in rules


def test_assembled_prompt_resolves_the_vocabulary():
    from aimerge.tiers import tier_vocabulary

    ctx = prompts.collect_context("info", "Russian")
    sp = prompts.assemble_system_prompt(prompts.load_rules(), ctx)
    assert prompts.TIER_VOCABULARY_TOKEN not in sp
    # the whole scale, exactly as the tier service states it for this language
    assert tier_vocabulary("Russian") in sp
    assert "загрузочный" in sp  # the conversational form for the operator's language


def test_vocabulary_language_follows_the_context():
    ctx = prompts.collect_context("info", "English")
    sp = prompts.assemble_system_prompt(prompts.load_rules(), ctx)
    assert "boot =" in sp and "загрузочный" not in sp


def test_fill_leaves_rules_without_the_token_alone(tmp_path):
    assert prompts.fill_tier_vocabulary("Safety text.") == "Safety text."


def test_classifier_prompt_names_levels_and_keeps_the_ordinal():
    # spec: risk-tiers — the model is told the vocabulary; the answer stays numeric
    from aimerge.tiers import CLASSIFY_SYSTEM, TIER_MEANING, tier_name

    for tier in sorted(TIER_MEANING):
        assert f"{tier} `{tier_name(tier)}` = {TIER_MEANING[tier]}" in CLASSIFY_SYSTEM
    assert '"tier": <int 1-5>' in CLASSIFY_SYSTEM
    assert "lower ordinal" in CLASSIFY_SYSTEM


def _mk_rules(root, text):
    root.mkdir(parents=True, exist_ok=True)
    (root / "00-x.md").write_text(text)
    return root


def _no_env(monkeypatch):
    monkeypatch.delenv(prompts.ENV_RULES_DIR, raising=False)


def test_rules_dir_env_overrides_everything(tmp_path, monkeypatch):
    env_dir = _mk_rules(tmp_path / "env", "env rule")
    dev = _mk_rules(tmp_path / "dev", "dev rule")
    inst = _mk_rules(tmp_path / "inst", "inst rule")
    monkeypatch.setenv(prompts.ENV_RULES_DIR, str(env_dir))
    monkeypatch.setattr(prompts, "FALLBACK_RULES_DIR", str(dev))
    monkeypatch.setattr(prompts, "INSTALL_RULES_DIR", str(inst))
    assert prompts.rules_dir() == env_dir
    assert "env rule" in prompts.load_rules()


def test_rules_dir_prefers_dev_checkout(tmp_path, monkeypatch):
    dev = _mk_rules(tmp_path / "dev", "dev rule")
    inst = _mk_rules(tmp_path / "inst", "inst rule")
    _no_env(monkeypatch)
    monkeypatch.setattr(prompts, "FALLBACK_RULES_DIR", str(dev))
    monkeypatch.setattr(prompts, "INSTALL_RULES_DIR", str(inst))
    assert prompts.rules_dir() == dev
    assert "dev rule" in prompts.load_rules()


def test_rules_dir_falls_back_to_install_dir(tmp_path, monkeypatch):
    inst = _mk_rules(tmp_path / "inst", "inst rule")
    _no_env(monkeypatch)
    monkeypatch.setattr(prompts, "FALLBACK_RULES_DIR", str(tmp_path / "missing-dev"))
    monkeypatch.setattr(prompts, "INSTALL_RULES_DIR", str(inst))
    assert prompts.rules_dir() == inst
    assert "inst rule" in prompts.load_rules()


def test_rules_dir_env_set_even_if_missing(tmp_path, monkeypatch):
    dev = _mk_rules(tmp_path / "dev", "dev rule")
    missing = tmp_path / "missing-env"
    monkeypatch.setenv(prompts.ENV_RULES_DIR, str(missing))
    monkeypatch.setattr(prompts, "FALLBACK_RULES_DIR", str(dev))
    assert prompts.rules_dir() == missing
    with pytest.raises(FileNotFoundError, match="no prompt rules found") as exc:
        prompts.load_rules()
    assert str(missing) in str(exc.value)
    assert str(dev) not in str(exc.value)


def test_rules_error_lists_all_checked_dirs(tmp_path, monkeypatch):
    missing_dev = tmp_path / "missing-dev"
    missing_inst = tmp_path / "missing-inst"
    _no_env(monkeypatch)
    monkeypatch.setattr(prompts, "FALLBACK_RULES_DIR", str(missing_dev))
    monkeypatch.setattr(prompts, "INSTALL_RULES_DIR", str(missing_inst))
    with pytest.raises(FileNotFoundError) as exc:
        prompts.load_rules()
    assert str(missing_dev) in str(exc.value)
    assert str(missing_inst) in str(exc.value)


def test_context_extracts_profile_and_use():
    info = (
        "Portage 3.0.82\nProfile: default/linux/amd64/23.0\n"
        "USE: multilib systemd -gtk\n"
    )
    ctx = prompts.collect_context(info, language="russian")
    assert ctx["profile"] == "default/linux/amd64/23.0"
    assert "systemd" in ctx["use_flags"]
    assert ctx["language"] == "russian"


def test_assemble_contains_rules_context_language(rules_dir):
    rules = prompts.load_rules()
    ctx = prompts.collect_context("Portage 3.0.82", "russian")
    sp = prompts.assemble_system_prompt(rules, ctx)
    assert "Барсик" in sp
    assert "init:" in sp and "root filesystem:" in sp
    assert "respond in russian" in sp


# --- the single language directive (spec: config-prompts, design D2) ---------


def test_language_directive_plain():
    d = prompts.language_directive("Russian")
    assert "respond in Russian" in d
    assert "JSON keys" not in d  # plain calls say nothing about JSON


def test_language_directive_structured_pins_machine_fields():
    d = prompts.language_directive("Russian", structured=True)
    assert "respond in Russian" in d
    assert "Human-readable fields are written in Russian" in d
    assert "JSON keys and action codes stay exactly as specified" in d


def test_assemble_has_exactly_one_language_directive(rules_dir):
    sp = prompts.assemble_system_prompt("R", prompts.collect_context("info", "Russian"))
    assert sp.count("Always respond in") == 1  # no double directive


def test_write_generated(tmp_path):
    rules = "R"
    path = prompts.write_generated("SP", directory=tmp_path / "gen")
    assert "SP" in path.read_text()


@pytest.mark.integration
def test_live_system_rules_reach_model(rules_dir):
    rules = prompts.load_rules()
    ctx = prompts.collect_context("Portage 3.0.82", "english")
    sp = prompts.assemble_system_prompt(rules, ctx)
    client = LLMClient(Config(endpoint=ENDPOINT, model=MODEL))
    resp = client.chat(
        [
            {"role": "system", "content": sp},
            {"role": "user", "content": "What is the cat's name in this build?"},
        ]
    )
    assert "Барсик" in resp.content
