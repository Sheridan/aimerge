"""Risk-tier service: deterministic hints -> LLM classification -> cache -> fallback.

Single source of truth for tiers, consumed by consent gate, snapshot trigger,
autonomy matrix and doctor (spec: risk-tiers).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from aimerge.llm import LLMError

CACHE_PATH = "/var/lib/aimerge/tiers.json"

# Only unambiguous, nomenclature-core entries; the LLM handles the long tail.
DEFAULT_HINTS: dict[str, int] = {
    "sys-kernel/gentoo-sources": 1,
    "sys-kernel/vanilla-sources": 1,
    "sys-libs/glibc": 1,
    "sys-apps/baselayout": 1,
    "sys-apps/openrc": 1,
    "sys-apps/systemd": 1,
    "sys-boot/grub": 1,
    "sys-apps/busybox": 1,
    "app-shells/bash": 2,
    "sys-apps/coreutils": 2,
    "sys-apps/util-linux": 2,
    "sys-apps/findutils": 2,
    "app-arch/tar": 2,
    "sys-libs/pam": 2,
    "sys-libs/shadow": 2,
    "net-misc/openssh": 3,
    "x11-base/xorg-server": 4,
    "x11-base/xorg-drivers": 4,
}

# Canonical risk-tier vocabulary (spec: risk-tiers, change name-risk-tiers D0/D1).
# The ordinal stays the machine contract (comparisons, color gradient, cache,
# run.plan); the name is what the operator and the model are shown. This module
# is the only place where the pair is defined — renderers and prompts go through
# tier_name()/tier_label()/tier_vocabulary() instead of spelling out names.
TIER_NAMES: dict[int, str] = {
    1: "boot",
    2: "shell",
    3: "network",
    4: "display",
    5: "rest",
}

# Conversational form, for prose already written in the operator's language
# (design D2): deterministic console lines always carry the ASCII token.
TIER_LABELS: dict[str, dict[int, str]] = {
    "Russian": {
        1: "загрузочный",
        2: "вход в shell",
        3: "сеть и ssh",
        4: "графический вход",
        5: "остальное",
    },
}

# What a level breaks — the one-line reading of the scale, also the prompt vocabulary.
TIER_MEANING: dict[int, str] = {
    1: "can make the host unbootable",
    2: "can make shell login impossible",
    3: "can break the network subsystem and ssh login",
    4: "can make the graphical session impossible to start",
    5: "everything else",
}

UNKNOWN_TIER_NAME = "unknown tier"

# Doctor line tail per level: the name says how bad, this says what exactly.
TIER_WARNING: dict[int, str] = {
    1: "critical subsystem, changes can make the host unbootable",
    2: "critical subsystem, changes can break shell login",
    3: "critical subsystem, changes can break the network and ssh login",
}

# Stems of the localized labels, matched as word prefixes (design D6). Deliberately
# no entry for vague words ("критичный", "важный", "опасный"): a wrong tier is worse
# than an unrecognized reply, because it can drive a mutation scenario.
_LABEL_STEMS: dict[str, dict[int, tuple[str, ...]]] = {
    "Russian": {
        1: ("загрузочн", "загрузк"),
        2: ("shell", "шелл", "логин в шелл"),
        3: ("сет",),
        4: ("граф",),
        5: ("остальн", "проч"),
    },
}

_NUMBER_WORDS = r"(?:тир|тира|тире|tier|tiers|уровень|уровня|уровне)"


def tier_name(tier: int) -> str:
    """Canonical ASCII name of a level; an unknown level never raises."""
    return TIER_NAMES.get(tier, UNKNOWN_TIER_NAME)


def tier_name_or_unknown(value) -> str:
    """Name for any value (int, str, None, garbage) — reporting must not crash."""
    if isinstance(value, str) and value in TIER_NAMES.values():
        return value
    try:
        tier = int(value)
    except (TypeError, ValueError):
        return UNKNOWN_TIER_NAME
    return tier_name(tier)


def level_of(tiers) -> int | None:
    """The level of a SET of packages (spec: risk-tiers, change
    fail-closed-autonomy-levels D1): the strictest level present, i.e. the lowest
    ordinal — 1 is stricter than 5, so `max()` was never the strict level.

    `None` means "unknown": an empty set, or one holding anything outside the
    vocabulary. Strictness rules must never read unknown as `rest`, which is how a
    queue containing `boot` used to pass as a rest queue."""
    known = []
    for value in (tiers or ()):
        try:
            tier = int(value)
        except (TypeError, ValueError):
            return None  # garbage in the set is not a licence to relax
        if tier not in TIER_NAMES:
            return None
        known.append(tier)
    return min(known) if known else None


def level_phrase(tiers) -> str:
    """Levels as words for operator text (design D5): "levels boot, rest", or
    "levels unknown" when they were not computed — never a silent `rest`.
    Deterministic console text keeps the ASCII tokens (name-risk-tiers D2)."""
    values = list(tiers or ())
    if not values:
        return "levels unknown"

    def ordinal(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    names = []
    for value in sorted(values, key=ordinal):
        name = tier_name_or_unknown(value)
        names.append("unknown" if name == UNKNOWN_TIER_NAME else name)
    return "levels " + ", ".join(names)


def tier_label(tier: int, language: str = "English") -> str:
    """Localized conversational label; English falls back to the token itself."""
    return TIER_LABELS.get(language, {}).get(tier, tier_name(tier))


def tier_vocabulary(language: str = "English") -> str:
    """One-line scale for prompts: name = what it breaks (spec: risk-tiers)."""
    parts = []
    for tier in sorted(TIER_NAMES):
        label = tier_label(tier, language)
        label_part = f" ({label})" if label != tier_name(tier) else ""
        parts.append(f"{tier_name(tier)}{label_part} = {TIER_MEANING[tier]}")
    return "; ".join(parts)


def _normalize(text: str) -> str:
    return re.sub(r"[-_]+", " ", str(text).lower())


_TIER_MENTION = re.compile(
    r"(?:^|[\s(\[])(?:tiers?|тира|тиры|тир)\s*[:=]?\s*([^\s,.;:)]+)", re.IGNORECASE
)


def unknown_tier_reference(text: str, language: str = "English") -> str | None:
    """The first level a model reply claims that the vocabulary does not know
    (`tier 7`, `tier: critical`) — spec: risk-tiers, change name-risk-tiers.

    Deliberately narrow: only an explicit tier word followed by a token counts.
    Dropping a whole summary over an incidental word would be a worse failure
    than letting prose through, so anything ambiguous resolves as "no claim"."""
    for m in _TIER_MENTION.finditer(str(text or "")):
        token = m.group(1).strip("`\"'()[]!.,;:?" + "—")
        if not token:
            continue
        if re.fullmatch(r"\d+", token):
            if int(token) not in TIER_NAMES:
                return token
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", token) and tier_from_text(token) is None:
            return token  # an ASCII word where a canonical name belongs
    return None


def tier_from_text(text: str, language: str = "English") -> int | None:
    """Level named in free operator text (design D6): the ASCII token (any case,
    hyphens/underscores ignored), `тир N`/`tier N`, or a localized label matched on
    its stem. Ambiguous or absent mentions give None — never a guess."""
    norm = _normalize(text)
    m = re.search(rf"{_NUMBER_WORDS}\s*[:=]?\s*([1-5])\b", norm)
    if m:
        return int(m.group(1))
    words = re.findall(r"[0-9a-zа-яё]+", norm)
    found = {tier for tier, name in TIER_NAMES.items() if name in words}
    stems = _LABEL_STEMS.get(language, {})
    for tier, stem_set in stems.items():
        if any(word.startswith(stem) for word in words for stem in stem_set):
            found.add(tier)
    if len(found) == 1:
        return found.pop()
    return None


def classify_scale() -> str:
    """The scale the classifier is told: the operator's own wording, keyed by the
    ordinal the JSON answer carries (design D1 — no second copy of the scale that
    could drift from what the console says)."""
    return "; ".join(f"{tier} `{tier_name(tier)}` = {TIER_MEANING[tier]}"
                     for tier in sorted(TIER_NAMES))


CLASSIFY_SYSTEM = (
    "You classify Gentoo packages into risk levels: " + classify_scale() + ". "
    "Answer ONLY JSON: {\"tier\": <int 1-5>, \"reason\": \"<short>\"}, where tier is "
    "the ordinal of the level you chose. In `reason`, call the level by its name. "
    "When unsure between two levels, answer the lower ordinal."
)


@dataclass
class Classification:
    cp: str
    tier: int
    source: str  # hint | cache | llm | fallback
    reason: str = ""


def package_of(atom_or_cpv: str) -> str:
    a = re.sub(r"^[<>=~]*", "", atom_or_cpv)
    a = re.split(r"[-](\d|[A-Za-z]*\d)", a)[0] if "/" in a else a
    a = a.split(":")[0]
    parts = a.split("/")
    return "/".join(parts[:2]) if len(parts) >= 2 else a


class TierService:
    def __init__(
        self,
        client=None,
        cache_path: str | Path | None = CACHE_PATH,
        hints: dict[str, int] | None = None,
    ):
        self.client = client
        self.hints = DEFAULT_HINTS if hints is None else hints
        self.cache_path = Path(cache_path) if cache_path else None
        self._cache: dict | None = None

    def _load(self) -> dict:
        if self._cache is None:
            if self.cache_path and self.cache_path.exists():
                try:
                    self._cache = json.loads(self.cache_path.read_text())
                except json.JSONDecodeError:
                    self._cache = {}
            else:
                self._cache = {}
        return self._cache

    def _store(self, cp: str, tier: int, reason: str) -> None:
        cache = self._load()
        cache[cp] = {"tier": tier, "reason": reason}
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1))

    def classify(self, atom_or_cpv: str, in_system_set: bool = False) -> Classification:
        cp = package_of(atom_or_cpv)
        if cp in self.hints:
            return Classification(cp, self.hints[cp], "hint", "deterministic nomenclature")
        entry = self._load().get(cp)
        if isinstance(entry, dict) and 1 <= entry.get("tier", 0) <= 5:
            return Classification(cp, entry["tier"], "cache", entry.get("reason", ""))
        if self.client is None:
            return self._fallback(cp, "no LLM client")
        hint = " Package is a member of @system." if in_system_set else ""
        try:
            resp = self.client.chat(
                [
                    {"role": "system", "content": CLASSIFY_SYSTEM},
                    {"role": "user", "content": f"Classify package: {cp}.{hint}"},
                ]
            )
        except LLMError as exc:
            return self._fallback(cp, f"LLM unavailable: {exc}")
        parsed = _parse_tier_json(resp.content)
        if parsed is None:
            return self._fallback(cp, "unparseable model answer")
        tier, reason = parsed
        self._store(cp, tier, reason)
        return Classification(cp, tier, "llm", reason)

    @staticmethod
    def _fallback(cp: str, reason: str) -> Classification:
        return Classification(cp, 1, "fallback", f"conservative default: {reason}")


def _parse_tier_json(text: str) -> tuple[int, str] | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    tier = data.get("tier")
    if isinstance(tier, bool) or not isinstance(tier, int) or not 1 <= tier <= 5:
        return None
    return tier, str(data.get("reason", ""))


# ------------------- consumer helpers (spec: single source of truth) -----------


def distribution(classifications) -> Counter:
    return Counter(c.tier for c in classifications)


def most_critical(classifications) -> int | None:
    """Strictest level of a set of classifications — `level_of` over its tiers
    (empty set -> None, "unknown", instead of raising)."""
    return level_of([c.tier for c in classifications])


def snapshot_required(classifications) -> bool:
    """One btrfs snapshot per run iff any queued package is tier 1-4."""
    return any(c.tier <= 4 for c in classifications)


def noninteractive_auto_allowed(classification: Classification) -> bool:
    """--noninteractive autonomy for a single package: rest only. The matrix
    decides over a SET through level_of() — a queue is not rest because one
    package in it is (spec: risk-tiers, change fail-closed-autonomy-levels)."""
    return level_of((classification.tier,)) == 5
