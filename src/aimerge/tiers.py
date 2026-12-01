"""Risk-tier service: deterministic hints -> LLM classification -> cache -> fallback.

Single source of truth for tiers, consumed by consent gate, snapshot trigger,
autonomy matrix and doctor (spec: risk-tiers).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from aimerge import ui
from aimerge.llm import LLMError

CACHE_PATH = "/var/lib/aimerge/tiers.json"

# v2 (change tier-classification-evidence D6): key = cat/pkg + flag state +
# @system bit, record = tier + reason + raw answer + snapshots. A file without
# `version` is v1 (key = cat/pkg only) and migrates as `prior`.
CACHE_SCHEMA_VERSION = 2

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

# How a level was obtained (spec: risk-tiers "Risk-tier source is distinguishable").
# One place spells them out; `run.plan`, the digest and the report only carry the
# tokens. `declared` is the operator's directory (D8), `operator` a level named in
# the classification question (D9) — both are a person's word, never a model's.
SOURCE_HINT = "hint"
SOURCE_DECLARED = "declared"
SOURCE_CACHE = "cache"
SOURCE_HEURISTIC = "heuristic"
SOURCE_LLM = "llm"
SOURCE_OPERATOR = "operator"
SOURCE_FALLBACK = "fallback"
TIER_SOURCES: tuple[str, ...] = (
    SOURCE_DECLARED, SOURCE_HINT, SOURCE_CACHE, SOURCE_HEURISTIC,
    SOURCE_LLM, SOURCE_OPERATOR, SOURCE_FALLBACK,
)

# The levels nobody reasoned about (change tier-answer-aggregate D6): the aggregate
# marks these rows deterministic, so a rule's text or a dictionary entry is never
# quoted back to the operator as the model's opinion. A cache hit is NOT in here: its
# own record says whether a model or a rule wrote it (`obtained`).
DETERMINISTIC_SOURCES: frozenset[str] = frozenset(
    {SOURCE_DECLARED, SOURCE_HINT, SOURCE_HEURISTIC, SOURCE_OPERATOR, SOURCE_FALLBACK})

# Doctor line tail per level: the name says how bad, this says what exactly.
TIER_WARNING: dict[int, str] = {
    1: "critical subsystem, changes can make the host unbootable",
    2: "critical subsystem, changes can break shell login",
    3: "critical subsystem, changes can break the network and ssh login",
}

# Stems of the localized labels, matched as word prefixes (design D6). Deliberately
# no entry for vague words ("critical", "important", "dangerous"): a wrong tier is worse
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
    hyphens/underscores ignored), `tier N`/`level N` in either language, or a
    localized label matched on its stem. Ambiguous or absent mentions give None —
    never a guess."""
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
    "When unsure between two levels, answer the lower ordinal. "
    "The request may carry evidence measured on this host: how many installed "
    "packages depend on it, what it depends on, its effective USE flags, and "
    "whether it or its dependents sit in @system/@world. Weigh it — the number of "
    "installed dependents is what turns a level from a guess into a judgement. "
    "A line about a previous classification is history, not an answer: re-evaluate."
)


@dataclass
class Classification:
    cp: str
    tier: int
    source: str  # a token of TIER_SOURCES: declared|hint|cache|heuristic|llm|operator|fallback
    reason: str = ""
    # "collected" — the host snapshot backed this answer; "unavailable" — portage
    # gave nothing and the level came from the bare name (spec: risk-tiers, D9);
    # "none" — no evidence was needed (hint, fallback).
    evidence: str = "none"


def package_of(atom_or_cpv: str) -> str:
    a = re.sub(r"^[<>=~]*", "", atom_or_cpv)
    a = re.split(r"[-](\d|[A-Za-z]*\d)", a)[0] if "/" in a else a
    a = a.split(":")[0]
    parts = a.split("/")
    return "/".join(parts[:2]) if len(parts) >= 2 else a


def cpv_parts(cpv: str) -> tuple[str, str | None]:
    """`sys-libs/zlib-1.3.1:0/1::gentoo` -> (`sys-libs/zlib`, `1.3.1`). The split
    rule is `portage_compat._atom_cp`'s, so a declaration and the reverse-dependency
    index read a name the same way; a bare `cat/pkg` has no version."""
    token = str(cpv).strip().strip("[]").split("::")[0].split(":")[0]
    token = re.sub(r"^[<>=~]*", "", token)
    if "/" not in token:
        return token, None
    head, _, tail = token.partition("/")
    stem = re.split(r"[-](\d|[A-Za-z]*\d)", tail)[0]
    version = tail[len(stem):].lstrip("-")
    return f"{head}/{stem}", (version or None)


# --------------- levels declared by the operator (change throughput D8) --------
#
# `/etc/portage/package.mask` is the model: a directory whose name says the
# verdict, files inside with any names, one package per line. The operator edits
# it, commits it and reverts it without aimerge, and aimerge only ever reads it —
# writing there would be a mutation of the host's config, which the plan phase
# never performs.

DECLARED_DIR = "/etc/portage/aimerge/tiers"

# Anything beyond these two forms is refused with a warning rather than guessed
# at: slots, use-dependencies, blocks, conditionals and sets are portage's own
# language, and a tier store that silently misreads one of them assigns a level
# to the wrong package.
_DECLARATION_MAX_TOKENS = 1
_DECLARATION_FORBIDDEN = "[:!<>~?@"


def tier_for_dir_name(name: str) -> int | None:
    """A declaration directory is named by the canonical level name or by its
    ordinal — the number is the machine contract of the same vocabulary."""
    text = str(name).strip().lower()
    for tier, canonical in TIER_NAMES.items():
        if text in (canonical, str(tier)):
            return tier
    return None


@dataclass(frozen=True)
class Declaration:
    """One line of the declaration directory (D8): the package it names, the level
    of the directory it lives in, and where it came from."""

    cp: str
    version: str | None
    tier: int
    origin: str

    def matches(self, cpv: str) -> bool:
        cp, version = cpv_parts(cpv)
        if cp != self.cp:
            return False
        return self.version is None or version == self.version

    def text(self) -> str:
        """The line as the operator would write it (used in the print-it-yourself
        hint after an in-run level, D9)."""
        return f"{self.cp}-{self.version}" if self.version else self.cp


def parse_declaration(token: str) -> tuple[str, str | None] | None:
    """`app-misc/yazi` or `=dev-libs/glib-2.84.0` -> (`cat/pkg`, version|None).
    None for every other shape — the caller says which file and line said so."""
    raw = str(token).strip()
    if not raw or raw[0] == "#":
        return None
    if any(bad in raw for bad in _DECLARATION_FORBIDDEN):
        return None
    body = raw.removeprefix("=")
    if "/" not in body:
        return None
    cp, version = cpv_parts(body)
    if "/" not in cp or not cp.split("/")[-1]:
        return None
    if raw.startswith("=") and version is None:
        return None  # `=cat/pkg` names no version, so it is not a pin
    return cp, version


@dataclass(frozen=True)
class Declarations:
    """What the operator declared, plus the trouble found reading it (D8). An
    absent directory is not trouble: it is the normal state of a host."""

    entries: tuple[Declaration, ...] = ()
    warnings: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.entries)

    def level_for(self, cpv: str) -> Declaration | None:
        """The level of one package: when two levels claim it, the strictest one —
        the conflict itself is already in `warnings` from the read."""
        found = [entry for entry in self.entries if entry.matches(cpv)]
        if not found:
            return None
        return min(found, key=lambda entry: (entry.tier, entry.origin))

    def cps(self) -> frozenset[str]:
        """Packages declared for every version — the scan-skip set (a declared
        package is never measured, so it must not join the snapshot)."""
        return frozenset(entry.cp for entry in self.entries if entry.version is None)

    def path_for(self, tier: int) -> str:
        """Where a level is declared (the hint printed after an in-run answer)."""
        return f"{DECLARED_DIR}/{tier_name(tier)}/"


def read_declarations(tiers_dir: str | None = DECLARED_DIR) -> Declarations:
    """Read `/etc/portage/aimerge/tiers/<tier>/*` (D8) — never write it.

    Every skip is a warning with a path (spec: risk-tiers "Tier declaration is not
    read silently"): a typo in a directory name must not look like "the operator
    declared nothing". A directory that cannot be read costs its declarations and
    nothing else, and the run continues."""
    if not tiers_dir:
        return Declarations()
    root = Path(tiers_dir)
    warnings: list[str] = []
    if not root.exists():
        return Declarations()
    if not root.is_dir():
        return Declarations(warnings=(
            f"{root} is not a directory; risk-tier declarations ignored",))
    try:
        children = sorted(root.iterdir(), key=lambda entry: entry.name)
    except OSError as exc:
        return Declarations(warnings=(
            f"cannot read {root}: {exc}; no risk-tier declarations applied",))
    entries: list[Declaration] = []
    for level_dir in children:
        if not level_dir.is_dir():
            warnings.append(f"{level_dir} is ignored: declare a level in a directory "
                            f"named after it, {root}/<level>/<file>")
            continue
        tier = tier_for_dir_name(level_dir.name)
        if tier is None:
            warnings.append(f"{level_dir} is not a risk tier (known: "
                            f"{', '.join(tier_name(t) for t in sorted(TIER_NAMES))}); "
                            "nothing in it is declared")
            continue
        entries.extend(_read_declaration_dir(level_dir, tier, warnings))
    warnings.extend(_declaration_conflicts(entries))
    return Declarations(entries=tuple(entries), warnings=tuple(warnings))


def _read_declaration_dir(level_dir: Path, tier: int, warnings: list[str]) -> list[Declaration]:
    """Every file of one level directory, in name order (D8: the file name is the
    operator's, so nothing is privileged over anything else)."""
    try:
        files = sorted(entry for entry in level_dir.iterdir() if not entry.is_dir())
        nested = [entry.name for entry in level_dir.iterdir()
                  if entry.is_dir() and not entry.is_symlink()]
    except OSError as exc:
        warnings.append(f"cannot read {level_dir}: {exc}; this level declares nothing")
        return []
    for name in nested:
        warnings.append(f"{level_dir}/{name} is ignored: only files hold declarations")
    found: list[Declaration] = []
    for path in files:
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            warnings.append(f"cannot read {path}: {exc}; its declarations are skipped")
            continue
        for number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            tokens = stripped.split()
            origin = f"{path}:{number}"
            if len(tokens) > _DECLARATION_MAX_TOKENS:
                warnings.append(f"{origin} is not one package atom; the line is skipped")
                continue
            parsed = parse_declaration(tokens[0])
            if parsed is None:
                warnings.append(f"{origin} is not a supported form "
                                f"(use 'cat/pkg' or '=cat/pkg-version'); "
                                "the line is skipped")
                continue
            cp, version = parsed
            found.append(Declaration(cp=cp, version=version, tier=tier, origin=origin))
    return found


def _declaration_conflicts(entries: list[Declaration]) -> list[str]:
    """One package claimed by two levels (D8): the strictest wins, and the operator
    hears about it — picking a side silently would invent a verdict."""
    by_package: dict[tuple[str, str | None], list[Declaration]] = {}
    for entry in entries:
        by_package.setdefault((entry.cp, entry.version), []).append(entry)
    conflicts = []
    for (cp, _version), claims in sorted(by_package.items()):
        tiers = {claim.tier for claim in claims}
        if len(tiers) < 2:
            continue
        strictest = min(claims, key=lambda claim: claim.tier)
        conflicts.append(
            f"{cp} is declared "
            + " and ".join(f"{tier_name(claim.tier)} ({claim.origin})"
                           for claim in sorted(claims, key=lambda claim: claim.tier))
            + f"; the strictest level `{tier_name(strictest.tier)}` is used")
    return conflicts


# ------------------ the deterministic leaf rule (change throughput D1) ---------
#
# A package with no installed dependents, outside @system and without a single
# service file is `rest` — and nothing else, ever. Measured on the live plan
# (LIVE_CHECKS): the bare "leaf outside @system" rule covered 45 % of the plan and
# was wrong three times (`sys-boot/grub`, two firmware packages); requiring an
# empty service trail covers 40 % with no false answer among the known levels.
# The live plan then produced one more: a login greeter, which the trail did not
# see because a greeter is not a daemon — hence the login entries below.
# Prefixes are matched on a normalized path, so `/usr/lib64/...`, `/lib64/...` and
# `/lib/...` say the same thing.

_SERVICE_PATH_PREFIXES: tuple[str, ...] = (
    "/etc/init.d/", "/etc/conf.d/", "/etc/pam.d/", "/etc/security/",
    "/etc/xorg.conf.d/", "/etc/modprobe.d/", "/etc/modules-load.d/",
    "/etc/sysctl.d/", "/etc/udev/", "/etc/default/", "/etc/grub.d/",
    "/etc/cron.",
    "/lib/systemd/system/", "/lib/systemd/user/", "/lib/systemd/system-generators/",
    "/lib/sysusers.d/", "/lib/tmpfiles.d/", "/lib/binfmt.d/",
    "/lib/firmware/", "/lib/modules/", "/lib/udev/", "/lib/modules-load.d/",
    "/lib/sysctl.d/", "/lib/pam.d/", "/lib/environment.d/",
    "/lib/xorg/modules/", "/lib/dri/", "/lib/vdpau/", "/lib/grub/",
)

# A login entry is a different kind of trace from a daemon: nothing runs by itself,
# but the graphical session of a person is started through it, so the honest level is
# `display`, not `rest`. Found on the live plan, not in the 19 known levels the design
# measured: `x11-misc/lightdm-gtk-greeter` is a leaf outside @system whose only config
# is `/etc/lightdm/lightdm-gtk-greeter.conf` — and it is what greets you at login.
_LOGIN_PATH_PREFIXES: tuple[str, ...] = (
    "/etc/lightdm/", "/share/lightdm/", "/share/xsessions/", "/share/xgreeters/",
    "/share/wayland-sessions/", "/etc/X11/Sessions/", "/lib/lightdm/",
)


def normalize_installed_path(path: str) -> str:
    """`/usr/lib64/systemd/system/x.service` -> `/lib/systemd/system/x.service`."""
    text = str(path)
    if text.startswith("/usr/"):
        text = "/" + text[len("/usr/"):]
    return re.sub(r"^/lib(64|32|x86_64-pc-linux-gnu)/", "/lib/", text)


def has_service_trace(paths) -> bool:
    """Any installed file that starts, configures or boots something, or that a
    graphical login is routed through (D1)."""
    for path in (paths or ()):
        normalized = normalize_installed_path(path)
        if normalized.startswith(_SERVICE_PATH_PREFIXES + _LOGIN_PATH_PREFIXES):
            return True
    return False


@dataclass(frozen=True)
class LeafRule:
    """The leaf rule spoke: `rest`, and why it was allowed to say it."""

    tier: int
    reason: str


LEAF_RULE = LeafRule(5, "no installed dependents, not @system, no service files")


def leaf_rest(dependents, in_system: bool, installed_files) -> LeafRule | None:
    """The leaf rule (D1), and just as often its silence.

    Anything unreadable is silence, not an answer: no dependents because portage
    did not answer is not "no dependents", and a package whose installed files
    cannot be read (or whose planned version is not installed yet) keeps its
    model call. The rule only ever relaxes, never tightens."""
    if dependents or in_system or installed_files is None:
        return None
    if has_service_trace(installed_files):
        return None
    return LEAF_RULE


class TierService:
    """Hint -> cache -> LLM -> conservative fallback (spec: risk-tiers).

    A record is keyed by the package, the signed state of its own flags and the
    @system bit (D4/D5), and it stores everything that produced the answer, so a
    later change can re-read the evidence instead of re-asking the model (D6).

    Levels the operator declared (D8) sit above all of it: they are a person's
    statement about their own host, so they need no snapshot, no model call and no
    flag key, and they never enter the cache — the cache holds what was measured,
    the directory holds what was decided."""

    def __init__(
        self,
        client=None,
        cache_path: str | Path | None = CACHE_PATH,
        hints: dict[str, int] | None = None,
        declarations: Declarations | None = None,
    ):
        self.client = client
        self.hints = DEFAULT_HINTS if hints is None else hints
        self.declarations = declarations if declarations is not None else Declarations()
        self.cache_path = Path(cache_path) if cache_path else None
        self._entries: dict | None = None
        self._prior: dict = {}
        # a classification run may have several packages in flight (D5): the cache is
        # read-modify-write, so the whole of `_store` holds this lock — one writer at
        # a time, and the file stays a complete JSON document (spec: risk-tiers —
        # parallel classification must not corrupt the cache)
        self._write_lock = threading.Lock()
        # what the service answered in THIS run, per package (change
        # tier-answer-aggregate D6): the aggregate is built from this, so an
        # answer read from the cache of an earlier run carries its reason too
        self._ledger: dict[str, dict] = {}
        self._ledger_lock = threading.Lock()

    # ------------------------------- cache I/O --------------------------------

    def _load(self) -> dict:
        """Validated v2 entries — or an empty cache after an honest warning when the
        file cannot be trusted (D7). A silent `{}` is exactly what used to swallow
        18 collected answers, so every path out of here says why."""
        if self._entries is None:
            self._prior = {}
            self._entries = {}
            if self.cache_path is not None and self.cache_path.exists():
                self._read(self.cache_path)
        return self._entries

    def _read(self, path: Path) -> None:
        try:
            text = path.read_text()
        except OSError as exc:
            _warn(f"risk-tier cache {path} is unreadable ({exc}); "
                  "treating it as empty for this run")
            return
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            _warn(f"risk-tier cache {path} is not valid JSON ({exc}); treating it as "
                  f"empty: about {_suspect_entries(text)} record(s) lost")
            return
        if not isinstance(data, dict):
            _warn(f"risk-tier cache {path} is not a tier cache; treating it as empty")
            return
        if data.get("version") != CACHE_SCHEMA_VERSION:
            # v1: key was cat/pkg alone. Its level becomes history for the new
            # request (D6), never a hit — the flags it says nothing about decide.
            self._prior = _legacy_records(data)
            return
        entries = data.get("entries")
        if not isinstance(entries, dict):
            _warn(f"risk-tier cache {path} has no entries object; treating it as empty")
            return
        self._entries = {k: r for k, r in entries.items() if _valid_record(r)}
        dropped = len(entries) - len(self._entries)
        if dropped:
            _warn(f"risk-tier cache {path}: {dropped} record(s) do not match the schema "
                  "and were skipped")
        prior = data.get("prior")
        if isinstance(prior, dict):
            self._prior = _legacy_records(prior)

    def _write(self, payload: dict) -> None:
        """Atomic replace (D7): a crash mid-write leaves the previous full file on
        disk, never a half-written one. Ownership mirrors the file being replaced so
        a run under sudo cannot strand the cache on an unreadable uid."""
        path = self.cache_path
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(payload, ensure_ascii=False, indent=1)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            _mirror_ownership(path, tmp)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _payload(self) -> dict:
        payload = {"version": CACHE_SCHEMA_VERSION, "entries": self._load()}
        if self._prior:
            payload["prior"] = self._prior
        return payload

    # ------------------------------ key and lookup ----------------------------

    @staticmethod
    def key_for(cp: str, evidence: PackageEvidence | None) -> str:
        flags = (flag_state(evidence.iuse, evidence.use_state)
                 if evidence is not None and evidence.available else ())
        return cache_key(cp, flags, bool(evidence and evidence.in_system))

    def lookup(self, atom_or_cpv: str, evidence: PackageEvidence | None = None) -> dict | None:
        record = self._load().get(self.key_for(package_of(atom_or_cpv), evidence))
        return record if _valid_record(record) else None

    def declared(self, atom_or_cpv: str) -> Declaration | None:
        """The operator's own level for this package (D8), if the directory says
        one. Checked before everything else, including the built-in hints."""
        return self.declarations.level_for(atom_or_cpv)

    def needs_model(self, atom_or_cpv: str, evidence: PackageEvidence | None = None) -> bool:
        """Would classifying this package cost an LLM call? Cheap by design: the
        caller has already collected the evidence the key needs (D8 — the estimate
        is built from this, before the first request)."""
        if self.declared(atom_or_cpv) is not None:
            return False
        if package_of(atom_or_cpv) in self.hints:
            return False
        return self.lookup(atom_or_cpv, evidence) is None

    def known_levels(self) -> dict[str, int]:
        """Every level already known on this host: declarations, hints plus cache
        records. Feeds the "known levels among dependents" line of the aggregate
        (D3) — an operator's declaration is as known as a model's answer."""
        levels = {entry.cp: entry.tier for entry in self.declarations.entries
                  if entry.version is None}
        levels.update(self.hints)
        for record in self._load().values():
            cp = record.get("cp")
            if isinstance(cp, str) and cp not in levels:
                levels[cp] = record["tier"]
        return levels

    def prior_level(self, cp: str, evidence: PackageEvidence | None = None) -> int | None:
        """A level already recorded for this package under a DIFFERENT key: a v1
        record, or a v2 record of another flag layout. It is history for the new
        request, never the answer itself (spec: risk-tiers — old records are not
        discarded)."""
        self._load()
        legacy = self._prior.get(cp)
        if legacy:
            return legacy["tier"]
        key = self.key_for(cp, evidence)
        for other, record in self._entries.items():
            if other != key and record.get("cp") == cp:
                return record["tier"]
        return None

    # ------------------------------- classify ---------------------------------

    def note(self, atom_or_cpv: str, cls: Classification, *,
             evidence: PackageEvidence | None = None,
             summary: dict | None = None, answer: dict | None = None,
             obtained: str | None = None) -> Classification:
        """Write what was answered about this package into the run's ledger
        (change tier-answer-aggregate D2/D6) and hand back the classification.

        The ledger is memory of this run only — never the cache file: the document
        it feeds is a snapshot of one plan, while the cache holds what was measured
        under a flag layout. An answer read from an earlier run's cache arrives here
        too, which is how a package the model was never asked about in this run
        still carries a reason (spec: risk-tiers — an answer from a past run's cache
        is not anonymous).

        `obtained` names who produced a cached answer — the cache keeps its own
        provenance, and a level a rule wrote months ago must not read as the words
        of a model.
        """
        why: dict = {}
        facts = summary or {}
        for key in ("dependents", "dependencies"):
            if isinstance(facts.get(key), int):
                why[key] = facts[key]
        for key in ("in_system", "in_world"):
            if facts.get(key):
                why[key] = list(facts[key])[:EVIDENCE_LIST_CAP]
                if facts.get(f"{key}_more"):
                    why[f"{key}_more"] = facts[f"{key}_more"]
        if evidence is not None and evidence.available:
            enabled = [f for f in flag_state(evidence.iuse, evidence.use_state)
                       if f.startswith("+")]
            why["enabled_flags"] = len(enabled)
            why["in_system_set"] = bool(evidence.in_system)
        entry = {
            "cpv": str(atom_or_cpv), "cp": cls.cp, "tier": cls.tier,
            "tier_name": tier_name(cls.tier), "source": cls.source,
            "evidence": cls.evidence, "reason": cls.reason, "why": why,
            # deterministic means the text is ours: no model reasoned about this
            # package, so nothing in its row may be quoted as an opinion (spec:
            # risk-tiers — a deterministic tier does not pose as a model opinion)
            "deterministic": cls.source in DETERMINISTIC_SOURCES
            or (obtained or cls.source) in DETERMINISTIC_SOURCES,
        }
        if obtained:
            entry["obtained"] = obtained
        # `answer` is the model's own JSON, and it is only there when a model said
        # something: a deterministic level carries no answer
        if answer:
            entry["answer"] = answer
        with self._ledger_lock:
            self._ledger[cls.cp] = entry
        return cls

    def ledger(self) -> list[dict]:
        """What this run answered, in the order it was answered (the aggregate's
        rows). Empty when nothing was classified — that is a normal run, not an
        error."""
        with self._ledger_lock:
            return [dict(entry) for entry in self._ledger.values()]

    def classify(
        self,
        atom_or_cpv: str,
        in_system_set: bool = False,
        evidence: PackageEvidence | None = None,
        summary: dict | None = None,
        leaf: LeafRule | None = None,
    ) -> Classification:
        cp = package_of(atom_or_cpv)
        declaration = self.declared(atom_or_cpv)
        if declaration is not None:
            # the operator's word about this host: no snapshot, no key, no model
            return self.note(atom_or_cpv,
                             Classification(cp, declaration.tier, SOURCE_DECLARED,
                                            f"declared by the operator in {declaration.origin}"))
        if cp in self.hints:
            # a hint needs no snapshot and no model (spec: risk-tiers)
            return self.note(atom_or_cpv,
                             Classification(cp, self.hints[cp], SOURCE_HINT,
                                            "deterministic nomenclature"))
        if evidence is None:
            evidence = unavailable_evidence(atom_or_cpv, in_system=in_system_set)
        record = self.lookup(atom_or_cpv, evidence)
        if record is not None:
            # the record carries its own provenance: a `cache` row answers a "why"
            # with whatever was stored, and `obtained` says who stored it
            obtained = str(record.get("source") or SOURCE_LLM)
            return self.note(
                atom_or_cpv,
                Classification(cp, record["tier"], SOURCE_CACHE, record.get("reason", ""),
                               evidence=evidence.source),
                evidence=evidence, summary=summary or record.get("deps_summary") or {},
                answer=(record.get("answer") or {}) if obtained == SOURCE_LLM else {},
                obtained=obtained)
        if leaf is not None:
            # the deterministic rule spoke (D1): cached like any other answer and
            # marked with where it came from, so a later run can tell a rule from
            # a model. It sits above the client check on purpose: the rule reads the
            # host, not the endpoint, so a machine without a model keeps the answer
            # it is entitled to instead of falling back to `boot` by default
            self._store(cp, leaf.tier, leaf.reason, evidence=evidence, summary=summary,
                        source=SOURCE_HEURISTIC)
            return self.note(atom_or_cpv,
                             Classification(cp, leaf.tier, SOURCE_HEURISTIC, leaf.reason,
                                            evidence=evidence.source),
                             evidence=evidence, summary=summary)
        if self.client is None:
            return self.conservative(atom_or_cpv, "no LLM client", evidence)
        if evidence.available and summary is None:
            summary = deps_summary(evidence)
        prior = self.prior_level(cp, evidence)
        try:
            resp = self.client.chat(
                [
                    {"role": "system", "content": CLASSIFY_SYSTEM},
                    {"role": "user", "content": classify_request(cp, evidence, summary, prior)},
                ]
            )
        except LLMError as exc:
            return self.conservative(atom_or_cpv, f"LLM unavailable: {exc}", evidence)
        parsed = _parse_tier_json(resp.content)
        if parsed is None:
            return self.conservative(atom_or_cpv, "unparseable model answer", evidence)
        tier, reason = parsed
        answer = _answer_json(resp.content)
        self._store(cp, tier, reason, evidence=evidence, summary=summary, answer=answer)
        # only the parsed answer is remembered: whatever the model wrapped around the
        # JSON — reasoning, prose, a second attempt — stays outside the aggregate and
        # therefore outside everything the aggregate is fed into (spec: risk-tiers
        # "Classification is isolated from the shared context")
        return self.note(atom_or_cpv,
                         Classification(cp, tier, SOURCE_LLM, reason, evidence=evidence.source),
                         evidence=evidence, summary=summary, answer=answer)

    def _store(
        self,
        cp: str,
        tier: int,
        reason: str,
        *,
        evidence: PackageEvidence | None = None,
        summary: dict | None = None,
        answer: dict | None = None,
        source: str = SOURCE_LLM,
    ) -> None:
        with self._write_lock:
            self._write_record(cp, tier, reason, evidence=evidence, summary=summary,
                               answer=answer, source=source)

    def _write_record(self, cp, tier, reason, *, evidence=None, summary=None,
                      answer=None, source=SOURCE_LLM) -> None:
        entries = self._load()
        collected = evidence is not None and evidence.available
        entries[self.key_for(cp, evidence)] = {
            "tier": tier,
            "reason": reason,
            # who answered: a model or the deterministic rule (spec: risk-tiers
            # "Risk-tier source is distinguishable"). A hit is still served as
            # `cache`; this is the provenance of what the cache holds.
            "source": source,
            "answer": answer or {},
            "flags_key": list(flag_state(evidence.iuse, evidence.use_state)) if collected else [],
            # the whole snapshot, not only the key's subset (spec: risk-tiers —
            # the full snapshot is stored)
            "use_state": list(full_use_state(evidence.iuse, evidence.use_state) or ()) if collected else [],
            "deps_summary": summary or {},
            "in_system": bool(evidence and evidence.in_system),
            "cp": cp,
            "evidence": evidence.source if evidence is not None else "none",
        }
        self._write(self._payload())

    def conservative(self, atom_or_cpv: str, reason: str,
                     evidence: PackageEvidence | None = None) -> Classification:
        """The conservative level from outside the service (the plan loop needs it
        when the budget ran out; spec: risk-tiers "Model calls are bounded by a run
        ceiling")."""
        cp = package_of(atom_or_cpv)
        return self.note(atom_or_cpv, self._fallback(cp, reason, evidence), evidence=evidence)

    @staticmethod
    def _fallback(cp: str, reason: str, evidence: PackageEvidence | None = None) -> Classification:
        return Classification(cp, 1, SOURCE_FALLBACK, f"conservative default: {reason}",
                              evidence=evidence.source if evidence is not None else "none")


def _valid_record(record) -> bool:
    return (isinstance(record, dict)
            and isinstance(record.get("tier"), int)
            and not isinstance(record.get("tier"), bool)
            and 1 <= record["tier"] <= 5)


def _legacy_records(data) -> dict:
    """v1 `{cat/pkg: {"tier": .., "reason": ..}}`, and the `prior` section of a v2
    file, read as the history map (D6): only a sane level survives."""
    if not isinstance(data, dict):
        return {}
    return {
        str(cp): {"tier": record["tier"], "reason": str(record.get("reason", ""))}
        for cp, record in data.items()
        if _valid_record(record)
    }


def _first_sibling(path: Path):
    try:
        for entry in sorted(path.parent.iterdir()):
            if entry.is_file():
                return entry
    except OSError:
        return None
    return None


def _mirror_ownership(path: Path, tmp: str) -> None:
    """The replacement takes the mode and owner of the file it replaces, or of the
    first neighbour in `/var/lib/aimerge` when there is nothing to replace yet."""
    source = path if path.exists() else _first_sibling(path)
    if source is None:
        return
    try:
        info = os.stat(source)
    except OSError:
        return
    try:
        os.chmod(tmp, stat.S_IMODE(info.st_mode))
    except OSError:
        pass
    try:
        os.chown(tmp, info.st_uid, info.st_gid)
    except OSError:
        pass  # not root: mkstemp's own 0600 for the invoking uid is still conservative


def _parse_tier_json(text: str) -> tuple[int, str] | None:
    """One package, one answer (spec: risk-tiers "Package tier is defined by the
    response about that package"). A reply that carries a nested object or list is
    answering for more than the package it was asked about: measured on a batch of
    eight, such an answer softened `virtual/os-headers` from `boot` to `rest`, so
    the whole reply is refused rather than partly believed."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    if any(isinstance(value, (dict, list)) for value in data.values()):
        return None
    tier = data.get("tier")
    if isinstance(tier, bool) or not isinstance(tier, int) or not 1 <= tier <= 5:
        return None
    return tier, str(data.get("reason", ""))


# ---------------- host evidence for the classifier (evidence change D1-D3) ----

# IUSE marks defaults on the flag token (`+introspection`, `-test`); the marker
# describes the default, it is not part of the flag name.
_FLAG_MARKERS = "-+?*"

# D3: the prompt gets numbers plus only the intersections worth naming. 165 CPVs
# are a stronger signal as a number than as a list, and the list breaks the budget.
EVIDENCE_CATEGORY_CAP = 12
EVIDENCE_LIST_CAP = 10
EVIDENCE_FLAG_CAP = 60

EVIDENCE_COLLECTED = "collected"
EVIDENCE_UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class PackageEvidence:
    """What the host says about one package (D1). `source` is `collected` when
    portage answered and `unavailable` when it did not: classification then falls
    back to the bare name and says so, it never blocks (D9)."""

    cpv: str
    dependencies: tuple[str, ...] = ()
    dependents: tuple[str, ...] = ()
    use_state: tuple[str, ...] = ()
    iuse: tuple[str, ...] = ()
    in_system: bool = False
    source: str = EVIDENCE_COLLECTED

    @property
    def available(self) -> bool:
        return self.source == EVIDENCE_COLLECTED


def unavailable_evidence(cpv: str, in_system: bool = False) -> PackageEvidence:
    return PackageEvidence(cpv=cpv, in_system=in_system, source=EVIDENCE_UNAVAILABLE)


def _flag_names(tokens) -> set[str]:
    return {name for name in (str(tok).strip(_FLAG_MARKERS) for tok in (tokens or ())) if name}


def flag_state(iuse, use) -> tuple[str, ...]:
    """The cache key's payload (D4): every flag the package itself declares — IUSE,
    which carries the USE_EXPAND group values it touches — signed `+flag`/`-flag`,
    sorted. A host-wide flag the package does not declare is not in here, so
    flipping it cannot invalidate the answer; neither is the version."""
    declared = _flag_names(iuse)
    enabled = set(use or ())
    return tuple(f"+{f}" if f in enabled else f"-{f}" for f in sorted(declared))


def full_use_state(iuse, use) -> tuple[str, ...] | None:
    """The whole effective USE snapshot of the package, signed (D4): kept in the
    record so an answer can be re-checked, never used as a key — that would let one
    `make.conf` edit invalidate the entire cache."""
    if use is None:
        return None
    enabled = set(use)
    names = enabled | _flag_names(iuse)
    return tuple(sorted(f"+{f}" if f in enabled else f"-{f}" for f in names))


def cache_key(cp: str, flags=(), in_system: bool = False) -> str:
    """v2 record key (D4/D5): `cat/pkg` + digest of the signed flag state + the
    @system bit. Flag order and package version are not in the key; an empty flag
    set (a host without portage) digests to a stable `no-flags` and still caches."""
    values = tuple(flags or ())
    digest = ("no-flags" if not values
              else hashlib.sha1("\0".join(values).encode()).hexdigest()[:12])
    return f"{cp}|{digest}|{'system' if in_system else 'other'}"


def deps_summary(evidence: PackageEvidence, *, known_levels: dict[str, int] | None = None,
                 system_cps=(), world_cps=()) -> dict:
    """Collapse the evidence into prompt-sized numbers (D3). Only the intersections
    with @system/@world are named, everything else is a count, and `truncated` says
    so explicitly when a cap cut the listing."""
    dependents = {package_of(cpv) for cpv in (evidence.dependents or ())}
    by_category = Counter(cp.split("/")[0] for cp in dependents if "/" in cp)
    ranked = sorted(by_category, key=lambda cat: (-by_category[cat], cat))
    system = sorted(cp for cp in dependents if cp in set(system_cps or ()))
    world = sorted(cp for cp in dependents if cp in set(world_cps or ()))
    levels = Counter(
        tier_name_or_unknown(level)
        for cp, level in (known_levels or {}).items()
        if cp in dependents
    )
    categories_more = max(0, len(ranked) - EVIDENCE_CATEGORY_CAP)
    system_more = max(0, len(system) - EVIDENCE_LIST_CAP)
    world_more = max(0, len(world) - EVIDENCE_LIST_CAP)
    return {
        "dependencies": len(evidence.dependencies or ()),
        "dependents": len(dependents),
        "dependents_installed": len(evidence.dependents or ()),
        "by_category": {cat: by_category[cat] for cat in ranked[:EVIDENCE_CATEGORY_CAP]},
        "categories_more": categories_more,
        "in_system": system[:EVIDENCE_LIST_CAP],
        "in_system_more": system_more,
        "in_world": world[:EVIDENCE_LIST_CAP],
        "in_world_more": world_more,
        "levels": {name: levels[name] for name in sorted(levels)},
        "truncated": bool(categories_more or system_more or world_more),
    }


def _listing(values, more: int) -> str:
    text = ", ".join(values)
    return f"{text} (+{more} more)" if more else text


def classify_request(cp: str, evidence: PackageEvidence | None = None,
                     summary: dict | None = None, prior: int | None = None) -> str:
    """The user turn of a classification request (D3): the name plus host evidence.
    Without evidence this is exactly the old one-line request (D9) — classification
    must keep working where portage is not."""
    if evidence is None or not evidence.available:
        # No portage: the bare name, as before — but @system membership is ours to
        # know without portage, and it is part of the cache key (D5).
        if evidence is not None and evidence.in_system:
            return f"Classify package: {cp}. Package is a member of @system."
        return f"Classify package: {cp}."
    summary = summary if summary is not None else deps_summary(evidence)
    lines = [f"Classify package: {cp}. Package cpv: {evidence.cpv}."]
    if evidence.in_system:
        lines.append("Package is a member of @system.")
    lines.append("Host evidence for this package:")
    lines.append(f"  it depends on {summary['dependencies']} package(s)")
    categories = ", ".join(f"{cat} {n}" for cat, n in summary["by_category"].items())
    if summary["categories_more"]:
        categories += f", +{summary['categories_more']} more categories"
    dependents = summary["dependents"]
    lines.append(f"  installed packages that depend on it: {dependents}"
                 + (f" ({categories})" if categories else ""))
    if summary["in_system"]:
        lines.append("  among them in @system: "
                     + _listing(summary["in_system"], summary["in_system_more"]))
    if summary["in_world"]:
        lines.append("  among them in @world: "
                     + _listing(summary["in_world"], summary["in_world_more"]))
    if summary["levels"]:
        lines.append("  risk levels already known among them: "
                     + ", ".join(f"{name} {n}" for name, n in summary["levels"].items()))
    flags = flag_state(evidence.iuse, evidence.use_state)
    if flags:
        listed = list(flags)[:EVIDENCE_FLAG_CAP]
        more = max(0, len(flags) - EVIDENCE_FLAG_CAP)
        lines.append("  effective USE of this package: " + " ".join(listed)
                     + (f" (+{more} more flags)" if more else ""))
    if prior is not None:
        lines.append(f"  previously classified as: {prior} (`{tier_name(prior)}`) — "
                     "re-evaluate on the evidence above")
    return "\n".join(lines)


def _answer_json(text: str) -> dict:
    """The raw model answer kept verbatim in the record (D6) — the layer
    `tier-answer-aggregate` reads. Unparseable stores {}: the tier is validated by
    `_parse_tier_json` before anything is written."""
    m = re.search(r"\{.*\}", str(text or ""), re.DOTALL)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _warn(message: str) -> None:
    """Cache trouble is operator-visible (D7). A tiny indirection, so tests can
    count the warnings that reach the console."""
    print(ui.warn(message), file=sys.stderr)


def _suspect_entries(text: str) -> int:
    """How many records a corrupt file looks like it held — best effort: the point
    is that the operator learns the size of the loss, not an exact count."""
    return str(text or "").count('"tier"')


# ----------------------- the aggregate of one run's answers --------------------

# Change tier-answer-aggregate D2/D3: one document per run, one row per package,
# the strict end first so that a cut removes the safe tail and never a `boot`.
ANSWER_DOC_VERSION = 1
ANSWER_BANNER = "\n[capped; full text: {path}]"


def answer_document(rows, *, run_id: str = "", generated: str | None = None) -> dict:
    """The run's answers as one document (D2). `rows` are the ledger entries the
    service collected — level, who said it, the reason and the compressed
    evidence. Sorted from the strictest level to `rest`, because the document is
    truncated from its tail later and that tail has to be the harmless part.

    Nothing here invents a reason: a deterministic level carries the deterministic
    text the rule produced, and an answer of the model carries the model's own JSON
    (spec: risk-tiers — a deterministic tier does not pose as a model opinion)."""
    ordered = sorted(rows, key=lambda row: (row.get("tier", 1), row.get("cp", "")))
    return {
        "version": ANSWER_DOC_VERSION,
        "run_id": run_id,
        "generated": generated or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "packages": ordered,
        "truncated": False,
        "dropped": 0,
    }


def cap_answers(doc: dict, budget_bytes: int, path: str | None = None) -> dict:
    """Fit the document into a byte budget by dropping whole packages from its tail
    (D3): no partial rows, and the strict end is never what goes — the rows are
    already sorted from the strictest level to `rest`, so the last row is the least
    interesting one. `truncated` and `dropped` say what happened, and the caller adds
    the banner pointing at the full document the way a degraded plan does.

    The count is honest (whole packages, not characters) because the operator has to
    tell "the model said nothing about the rest" from "the rest was not sent"
    (spec: risk-tiers "Aggregate truncation does not lose the strict")."""
    capped = dict(doc)
    packages = list(doc.get("packages") or [])
    capped["packages"] = packages

    def fits(candidate: dict) -> bool:
        return len(json.dumps(candidate, ensure_ascii=False).encode()) <= budget_bytes

    if budget_bytes > 0 and fits(capped):
        return capped
    dropped = 0
    while packages and not fits(capped):
        packages = packages[:-1]
        dropped += 1
        capped["packages"] = packages
        capped["truncated"] = True
        capped["dropped"] = dropped
    return capped


def answers_block(doc: dict, budget_bytes: int, path: str | None = None) -> str:
    """The document as it is handed to a model: capped JSON, and when it was capped a
    banner naming the full file (the same shape as a severity slice of a degraded
    plan — D4: the context gets what fits, the disk keeps everything)."""
    capped = cap_answers(doc, budget_bytes, path)
    body = json.dumps(capped, ensure_ascii=False)
    return body + (ANSWER_BANNER.format(path=path) if capped.get("truncated") else "")


def strict_slice(doc: dict, cap_rows: int = 12, reason_chars: int = 120,
                 path: str | None = None) -> str:
    """The strict end of the document as a few lines (D4): for a context that must
    carry evidence about a failure but never the whole document — a degraded plan
    references its artifact, and so does an incident about levels.

    Only levels stricter than `rest` are named: `rest` is not a finding, and a
    slice of the safe tail would push the interesting rows out."""
    strict = [row for row in doc.get("packages") or () if int(row.get("tier", 5)) < 5]
    lines = []
    for row in strict[:cap_rows]:
        reason = " ".join(str(row.get("reason", "")).split())[:reason_chars]
        lines.append(f"  {row.get('cpv')} — {row.get('tier_name')} ({row.get('source')})"
                     + (f" — {reason}" if reason else ""))
    if len(strict) > cap_rows:
        tail = f"  … +{len(strict) - cap_rows} more package(s) stricter than rest"
        lines.append(tail + (f", full document: {path}" if path else ""))
    return "\n".join(lines)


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
