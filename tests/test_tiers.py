import json

import pytest

from aimerge.llm import LLMError, Response
from aimerge.tiers import (
    CACHE_SCHEMA_VERSION,
    TIER_NAMES,
    UNKNOWN_TIER_NAME,
    Classification,
    TierService,
    distribution,
    level_of,
    level_phrase,
    most_critical,
    noninteractive_auto_allowed,
    package_of,
    snapshot_required,
    tier_from_text,
    tier_label,
    tier_name,
    tier_name_or_unknown,
    tier_vocabulary,
)


class FakeClient:
    def __init__(self, answer=None, error=None):
        self.answer = answer
        self.error = error
        self.calls = 0
        self.last_messages = None

    def chat(self, messages, tools=None, temperature=0.2):
        self.calls += 1
        self.last_messages = messages
        if self.error:
            raise self.error
        return Response(content=self.answer)


@pytest.mark.parametrize(
    ("atom", "cp"),
    [
        ("sys-libs/glibc", "sys-libs/glibc"),
        ("sys-libs/glibc-2.42", "sys-libs/glibc"),
        (">=dev-libs/openssl-3.0.15:0/3", "dev-libs/openssl"),
        ("sys-kernel/gentoo-sources-6.6.87", "sys-kernel/gentoo-sources"),
        ("app-editors/vim", "app-editors/vim"),
    ],
)
def test_package_of(atom, cp):
    assert package_of(atom) == cp


def test_hint_beats_llm(tmp_path):
    fake = FakeClient('{"tier": 4}')
    svc = TierService(fake, cache_path=tmp_path / "tiers.json")
    c = svc.classify("sys-libs/glibc-2.42")
    assert (c.tier, c.source) == (1, "hint")
    assert fake.calls == 0


def test_llm_classification_cached(tmp_path):
    """v2 record (D6): the file is `{version, entries}` keyed by package + flag
    state + @system bit, and a second service reads it back without a model call."""
    cache = tmp_path / "tiers.json"
    svc = TierService(FakeClient('{"tier": 5, "reason": "editor"}'), cache_path=cache)
    c = svc.classify("app-editors/vim-9.1")
    assert (c.tier, c.source) == (5, "llm")
    data = json.loads(cache.read_text())
    assert data["version"] == CACHE_SCHEMA_VERSION
    key = TierService.key_for("app-editors/vim", None)
    assert data["entries"][key]["tier"] == 5
    assert data["entries"][key]["cp"] == "app-editors/vim"

    fake2 = FakeClient('{"tier": 5}')
    svc2 = TierService(fake2, cache_path=cache)
    c2 = svc2.classify("app-editors/vim")  # another version, same flag state
    assert (c2.tier, c2.source) == (5, "cache")
    assert fake2.calls == 0


@pytest.mark.parametrize("client", [None, FakeClient(error=LLMError("down"))])
def test_model_down_is_conservative_and_uncached(tmp_path, client):
    cache = tmp_path / "tiers.json"
    svc = TierService(client, cache_path=cache)
    c = svc.classify("app-editors/emacs")
    assert (c.tier, c.source) == (1, "fallback")
    assert not cache.exists() or "app-editors/emacs" not in json.loads(cache.read_text())


def test_garbage_answer_is_fallback(tmp_path):
    svc = TierService(FakeClient("probably tier three?"), cache_path=tmp_path / "t.json")
    assert svc.classify("app-misc/odd").tier == 1


def test_system_set_hint_in_prompt(tmp_path):
    fake = FakeClient('{"tier": 2}')
    svc = TierService(fake, cache_path=tmp_path / "t.json")
    svc.classify("app-shells/zsh-5.9", in_system_set=True)
    assert fake.last_messages[-1]["content"].count("@system") == 1
    svc.classify("app-shells/fish", in_system_set=False)
    assert "@system" not in fake.last_messages[-1]["content"]


# ------------- consumer API on fake data (task 4.2) -------------


def _c(*tiers):
    return [Classification(f"cat/pkg{i}", t, "hint") for i, t in enumerate(tiers)]


def test_consumer_helpers():
    assert distribution(_c(5, 5, 1)) == {5: 2, 1: 1}
    assert most_critical(_c(5, 2, 4)) == 2
    assert most_critical(_c()) is None  # empty set: unknown, not a crash
    assert snapshot_required(_c(5, 4)) is True
    assert snapshot_required(_c(5, 5)) is False


# ------- the level of a SET (spec: risk-tiers, change fail-closed-autonomy-levels)


@pytest.mark.parametrize("tiers,expected", [
    ((5,), 5),
    ((1, 5), 1),          # a queue with boot in it is not a rest queue
    ((3, 5), 3),
    ((4, 2, 5), 2),
    ((), None),           # unknown is not rest
    ((7,), None),         # garbage makes the whole set unknown
    ((None,), None),
])
def test_level_of_is_the_strictest_level(tiers, expected):
    assert level_of(tiers) == expected


def test_level_of_ignores_input_order():
    # the contract is the strictest level, not the last or the largest number
    assert level_of((5, 1)) == level_of((1, 5)) == 1


def test_level_phrase_names_levels_or_says_unknown():
    phrase = level_phrase((5, 1))
    assert "boot" in phrase and "rest" in phrase and "1" not in phrase
    empty = level_phrase(())
    assert "unknown" in empty and "rest" not in empty


def test_noninteractive_autonomy_rule():
    assert noninteractive_auto_allowed(_c(5)[0]) is True
    assert noninteractive_auto_allowed(_c(1)[0]) is False


# ------------- tier vocabulary (change name-risk-tiers, task 1.3) -------------


@pytest.mark.parametrize(
    ("tier", "name"),
    [(1, "boot"), (2, "shell"), (3, "network"), (4, "display"), (5, "rest")],
)
def test_tier_names_round_trip(tier, name):
    assert tier_name(tier) == name
    assert tier_from_text(name, "English") == tier


@pytest.mark.parametrize(("text", "tier"), [("boot", 1), ("BOOT", 1), ("shell-login", 2),
                                            ("shell_login", 2), ("network", 3)])
def test_tier_token_is_case_and_separator_insensitive(text, tier):
    assert tier_from_text(text, "English") == tier


@pytest.mark.parametrize(
    ("text", "tier"),
    [("тир 1", 1), ("tier 1", 1), ("уровень 2", 2), ("Tier=5", 5), ("тир 6", None)],
)
def test_numbered_tier_still_parses(text, tier):
    assert tier_from_text(text, "Russian") == tier


def test_ambiguous_or_foreign_words_are_not_a_tier():
    # a wrong tier drives a mutation scenario: silence beats a guess (design D6)
    assert tier_from_text("restricted-пакеты обновить", "Russian") is None
    assert tier_from_text("критичный пакет", "Russian") is None
    assert tier_from_text("важные изменения", "Russian") is None
    assert tier_from_text("boot и rest вместе", "English") is None
    assert tier_from_text("", "English") is None


@pytest.mark.parametrize(("text", "tier"), [
    ("сетевой уровень", 3),
    ("оставь только rest", 5),
    ("что по графическому входу", 4),
    ("загрузочные пакеты", 1),
])
def test_russian_labels_parse(text, tier):
    assert tier_from_text(text, "Russian") == tier


def test_labels_localized_token_is_not():
    assert tier_label(3, "Russian") == "сеть и ssh"
    assert tier_label(3, "English") == "network"
    assert tier_label(3, "German") == "network"  # unknown language -> token


def test_unknown_levels_report_instead_of_raising():
    assert tier_name(0) == UNKNOWN_TIER_NAME
    assert tier_name(6) == UNKNOWN_TIER_NAME
    assert tier_name_or_unknown(None) == UNKNOWN_TIER_NAME
    assert tier_name_or_unknown("3") == "network"
    assert tier_name_or_unknown("network") == "network"
    assert tier_name_or_unknown(object()) == UNKNOWN_TIER_NAME


def test_vocabulary_covers_every_level():
    vocab = tier_vocabulary("Russian")
    for name in TIER_NAMES.values():
        assert name in vocab
    assert "загрузочный" in vocab  # localized form rides the same source
