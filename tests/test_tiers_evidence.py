"""Host evidence, cache key, v2 schema and atomic storage for tier classification
(change tier-classification-evidence, tasks 2.x-4.x). Fixtures only: no portage,
no live host (design D9)."""

import json
import os

import pytest

from aimerge import tiers
from aimerge.llm import Response
from aimerge.tiers import (
    CACHE_SCHEMA_VERSION,
    DEFAULT_HINTS,
    EVIDENCE_CATEGORY_CAP,
    EVIDENCE_FLAG_CAP,
    EVIDENCE_LIST_CAP,
    PackageEvidence,
    TierService,
    cache_key,
    classify_request,
    deps_summary,
    flag_state,
    full_use_state,
    unavailable_evidence,
)


class FakeClient:
    def __init__(self, reply='{"tier": 3, "reason": "shared library"}'):
        self.reply = reply
        self.requests = []
        self.calls = 0

    def chat(self, messages, tools=None, temperature=0.2):
        self.calls += 1
        self.requests.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return Response(content=self.reply)

    @property
    def last_user(self):
        return self.requests[-1][-1]["content"]


def host_flag(count=2):
    return tuple(f"cat-pkg-{n}-1.0" for n in range(count))


def evidence(**overrides):
    base = {
        "cpv": "dev-libs/glib-2.84.0",
        "dependencies": ("dev-libs/libffi-3.4.6", "virtual/libiconv"),
        "dependents": ("app-crypt/gcr-3.41.2", "gnome-base/gvfs-1.54.2"),
        "use_state": ("dbus", "elf", "pam"),
        "iuse": ("dbus", "+elf", "-test"),
    }
    if "use" in overrides:  # readable shorthand in the tests
        overrides["use_state"] = overrides.pop("use")
    base.update(overrides)
    return PackageEvidence(**base)


# --------------------------- 2.1 snapshot of a package ------------------------


def test_evidence_defaults_to_collected_and_can_say_it_is_missing():
    assert evidence().available is True
    missing = unavailable_evidence("dev-libs/glib-2.84.0", in_system=True)
    assert missing.available is False
    assert missing.source == "unavailable"
    assert missing.in_system is True


# ----------------------- 2.2 the aggregate, not the list ----------------------


def wide_evidence(dependents=165, system=7, categories=18):
    """165 installed dependents over `categories` categories, `system` of them in
    @system — the shape the design measured for dev-libs/glib."""
    names = []
    for index in range(dependents):
        category = f"cat{index % categories:02d}"
        names.append(f"{category}/pkg{index:03d}-1.0")
    system_cps = {f"cat{n % categories:02d}/pkg{n:03d}" for n in range(system)}
    return evidence(dependents=tuple(names)), system_cps


def test_deps_summary_reduces_dependents_to_numbers():
    ev, system_cps = wide_evidence()
    summary = deps_summary(ev, system_cps=system_cps)
    assert summary["dependents"] == 165
    assert summary["dependents_installed"] == 165
    assert summary["dependencies"] == 2
    assert len(summary["by_category"]) == EVIDENCE_CATEGORY_CAP
    assert summary["categories_more"] == 18 - EVIDENCE_CATEGORY_CAP
    assert summary["truncated"] is True
    assert sum(summary["by_category"].values()) <= 165
    # the biggest categories are the ones named
    assert list(summary["by_category"])[:2] == ["cat00", "cat01"]


def test_deps_summary_names_only_the_intersections():
    ev, system_cps = wide_evidence()
    world = {"cat00/pkg000", "cat01/pkg001"}
    summary = deps_summary(ev, system_cps=system_cps, world_cps=world)
    assert set(summary["in_system"]) <= system_cps
    assert len(summary["in_system"]) <= EVIDENCE_LIST_CAP
    assert set(summary["in_world"]) == world
    assert summary["in_world_more"] == 0


def test_deps_summary_counts_known_levels_among_dependents():
    ev = evidence(dependents=("sys-apps/baselayout-2.18", "app-crypt/gcr-3.41.2"))
    summary = deps_summary(ev, known_levels={"sys-apps/baselayout": 1})
    assert summary["levels"] == {"boot": 1}


def test_small_graph_is_not_marked_truncated():
    summary = deps_summary(evidence())
    assert summary["truncated"] is False
    assert summary["categories_more"] == 0


# ------------------------- 2.3 the prompt itself ------------------------------


def test_request_carries_the_aggregate_and_the_system_bit():
    ev, system_cps = wide_evidence()
    summary = deps_summary(ev, system_cps=system_cps)
    request = classify_request("dev-libs/glib", ev, summary)
    assert "Classify package: dev-libs/glib." in request
    assert "installed packages that depend on it: 165" in request
    assert f"+{summary['categories_more']} more categories" in request
    assert "Package is a member of @system." not in request  # the cp itself is not
    assert "among them in @system:" in request


def test_request_stays_small_and_leaks_no_cpv():
    """Task 2.5: 165 dependents fit the cap, the truncation is marked, and no CPV
    (a package with a version) reaches the model — only category/package names of
    the intersections are ever spelled out."""
    ev, system_cps = wide_evidence()
    summary = deps_summary(ev, system_cps=system_cps)
    request = classify_request("dev-libs/glib", ev, summary)
    assert len(request) < 3000
    assert "-1.0" not in request
    named = set(summary["in_system"]) | set(summary["in_world"])
    unnamed = [f"cat{index % 18:02d}/pkg{index:03d}" for index in range(165)
               if f"cat{index % 18:02d}/pkg{index:03d}" not in named]
    assert unnamed and all(cp not in request for cp in unnamed[:20])


def test_request_flags_are_capped_with_a_marker():
    flags = tuple(f"flag{n}" for n in range(EVIDENCE_FLAG_CAP + 20))
    ev = evidence(iuse=flags, use=flags[:10])
    request = classify_request("dev-libs/glib", ev)
    line = next(ln for ln in request.splitlines()
                if ln.startswith("  effective USE of this package:"))
    assert f"(+{len(flags) - EVIDENCE_FLAG_CAP} more flags)" in line
    listed = [token for token in line.split() if token.startswith(("+", "-"))]
    assert len(listed) == EVIDENCE_FLAG_CAP


def test_system_membership_of_the_package_itself_is_stated():
    ev = evidence(in_system=True)
    assert "Package is a member of @system." in classify_request("dev-libs/glib", ev)


def test_request_without_evidence_is_the_bare_name():
    """D9: a host that cannot answer is classified exactly as before."""
    assert classify_request("app-misc/odd") == "Classify package: app-misc/odd."
    missing = unavailable_evidence("app-misc/odd-1")
    assert classify_request("app-misc/odd", missing) == "Classify package: app-misc/odd."
    assert classify_request("app-misc/odd", unavailable_evidence("x", True)) == (
        "Classify package: app-misc/odd. Package is a member of @system.")


def test_classify_system_prompt_still_demands_json_only():
    assert 'Answer ONLY JSON: {"tier"' in tiers.CLASSIFY_SYSTEM
    assert "evidence" in tiers.CLASSIFY_SYSTEM


# --------------------- 2.4 degradation without portage -----------------------


def test_missing_evidence_is_recorded_on_the_level(tmp_path):
    client = FakeClient()
    svc = TierService(client, cache_path=tmp_path / "tiers.json")
    result = svc.classify("app-misc/odd-1", evidence=unavailable_evidence("app-misc/odd-1"))
    assert (result.source, result.evidence) == ("llm", "unavailable")
    assert "Host evidence" not in client.last_user
    record = next(iter(json.loads((tmp_path / "tiers.json").read_text())["entries"].values()))
    assert record["evidence"] == "unavailable"
    assert record["flags_key"] == [] and record["use_state"] == []


def test_hint_needs_no_evidence_and_no_model(tmp_path):
    client = FakeClient('{"tier": 5}')
    svc = TierService(client, cache_path=tmp_path / "tiers.json")
    result = svc.classify("sys-libs/glibc-2.42")
    assert (result.source, result.evidence, result.tier) == ("hint", "none", 1)
    assert client.calls == 0


# ---------------------------- 3.1 / 3.5 the key ------------------------------


def test_flag_state_signs_the_package_flags_only():
    state = flag_state(["dbus", "+elf", "-test", "abi_x86_64"], ["dbus", "elf", "pam"])
    # sorted by flag name, signed by the host's state: abi_x86_64 is declared but off
    assert state == ("-abi_x86_64", "+dbus", "+elf", "-test")
    # `pam` is a host-wide flag the package never declared: it is not part of a key
    assert not any("pam" in token for token in state)


def test_key_is_order_free_and_version_free():
    a = flag_state(["a", "b"], ["a"])
    b = flag_state(["b", "a"], ["a"])
    assert a == b
    key_new = TierService.key_for("dev-libs/glib", evidence(iuse=("a", "b"), use=("a",)))
    key_old = TierService.key_for("dev-libs/glib",
                                 evidence(cpv="dev-libs/glib-2.74.0", iuse=("b", "a"), use=("a",)))
    assert key_new == key_old


def test_new_iuse_flag_misses_the_cache_and_reclassifies(tmp_path):
    cache = tmp_path / "tiers.json"
    svc = TierService(FakeClient('{"tier": 4, "reason": "display"}'), cache_path=cache)
    before = evidence(iuse=("dbus", "+elf"), use=("dbus", "elf"))
    assert svc.classify("dev-libs/glib-2.84.0", evidence=before).source == "llm"

    client2 = FakeClient('{"tier": 2, "reason": "shell"}')
    svc2 = TierService(client2, cache_path=cache)
    after = evidence(iuse=("dbus", "+elf", "xkb"), use=("dbus", "elf"))
    result = svc2.classify("dev-libs/glib-2.84.0", evidence=after)
    assert (result.source, client2.calls) == ("llm", 1)
    assert result.tier == 2
    # the previous answer survives for the previous layout (spec scenario)
    assert svc2.classify("dev-libs/glib-2.74.0", evidence=before).source == "cache"


def test_toggled_package_flag_misses_the_cache(tmp_path):
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 4}'), cache_path=cache).classify(
        "dev-libs/glib-2.84.0", evidence=evidence(iuse=("dbus", "elf"), use=("dbus", "elf")))
    client = FakeClient('{"tier": 3}')
    svc = TierService(client, cache_path=cache)
    off = evidence(iuse=("dbus", "elf"), use=("dbus",))
    assert svc.classify("dev-libs/glib-2.84.0", evidence=off).source == "llm"
    assert client.calls == 1


def test_flag_outside_the_package_keeps_the_hit(tmp_path):
    cache = tmp_path / "tiers.json"
    iuse = ("dbus", "elf")
    TierService(FakeClient('{"tier": 4, "reason": "display"}'), cache_path=cache).classify(
        "dev-libs/glib-2.84.0", evidence=evidence(iuse=iuse, use=("dbus", "elf")))
    client = FakeClient('{"tier": 1}')
    svc = TierService(client, cache_path=cache)
    flipped = evidence(iuse=iuse, use=("dbus", "elf", "systemd", "pam"))
    result = svc.classify("dev-libs/glib-2.84.0", evidence=flipped)
    assert (result.tier, result.source, client.calls) == (4, "cache", 0)


def test_system_membership_is_part_of_the_key(tmp_path):
    cache = tmp_path / "tiers.json"
    inside = evidence(in_system=True)
    TierService(FakeClient('{"tier": 1, "reason": "system"}'), cache_path=cache).classify(
        "sys-apps/whatever-1", in_system_set=True, evidence=inside)
    client = FakeClient('{"tier": 5, "reason": "not system"}')
    svc = TierService(client, cache_path=cache)
    outside = evidence()
    result = svc.classify("sys-apps/whatever-1", evidence=outside)
    assert (result.tier, result.source, client.calls) == (5, "llm", 1)
    assert cache_key("sys-apps/whatever", ("+a",), True) != cache_key("sys-apps/whatever", ("+a",), False)


def test_hints_stay_a_cat_pkg_level_regardless_of_flags():
    """`DEFAULT_HINTS` is deliberately flag-free (proposal: Impact): a deterministic
    nomenclature entry must not depend on the host's USE layout."""
    assert all(cp.count("/") == 1 and not any(ch.isdigit() for ch in cp.split("/")[1])
               for cp in DEFAULT_HINTS)
    for cp in ("sys-libs/glibc", "app-shells/bash", "net-misc/openssh"):
        for flags in (("dbus", "elf"), ("dbus",), ()):
            svc = TierService(FakeClient('{"tier": 5}'), cache_path=None)
            result = svc.classify(f"{cp}-1.0", evidence=evidence(iuse=flags, use=flags[:1]))
            assert (result.source, result.tier) == ("hint", DEFAULT_HINTS[cp])


# ------------------------------ 3.3 record shape -----------------------------


def test_record_keeps_the_whole_snapshot_and_the_raw_answer(tmp_path):
    cache = tmp_path / "tiers.json"
    ev = evidence(in_system=True)
    TierService(FakeClient('{"tier": 3, "reason": "shared lib", "extra": 1}'),
                cache_path=cache).classify("dev-libs/glib-2.84.0", evidence=ev,
                                           summary=deps_summary(ev, system_cps={"dev-libs/glib"}))
    data = json.loads(cache.read_text())
    assert data["version"] == CACHE_SCHEMA_VERSION
    record = next(iter(data["entries"].values()))
    # `source` (change tier-classification-throughput D2): who answered — the model
    # or the deterministic rule. Optional in the schema: a record written before it
    # exists is still a valid record.
    assert sorted(record) == sorted(["tier", "reason", "answer", "flags_key", "use_state",
                                     "deps_summary", "in_system", "cp", "evidence",
                                     "source"])
    assert record["source"] == "llm"
    # every effective flag of the host is in the record, signed, not only the key's
    assert "+pam" in record["use_state"] and "-test" in record["use_state"]
    assert record["flags_key"] == ["+dbus", "+elf", "-test"]
    assert record["answer"] == {"tier": 3, "reason": "shared lib", "extra": 1}
    assert record["deps_summary"]["dependents"] == 2
    assert record["in_system"] is True and record["cp"] == "dev-libs/glib"
    assert record["evidence"] == "collected"


def test_full_use_state_signs_declared_and_host_flags():
    assert full_use_state(["dbus", "+elf", "-test"], ["dbus", "elf", "pam"]) == (
        "+dbus", "+elf", "+pam", "-test")
    assert full_use_state(["a"], None) is None


# --------------------------- 3.4 migration from v1 ---------------------------


V1_CACHE = {"app-editors/vim": {"tier": 5, "reason": "editor"},
            "sys-apps/weird": {"tier": 9, "reason": "out of scale"},
            "sys-libs/zlib": "not a record"}


def test_v1_record_becomes_history_not_an_answer(tmp_path):
    cache = tmp_path / "tiers.json"
    cache.write_text(json.dumps(V1_CACHE))
    client = FakeClient('{"tier": 2, "reason": "now a shell tool"}')
    svc = TierService(client, cache_path=cache)
    result = svc.classify("app-editors/vim-9.1", evidence=evidence(cpv="app-editors/vim-9.1"))
    assert (result.source, client.calls) == ("llm", 1)
    assert "previously classified as: 5 (`rest`)" in client.last_user
    data = json.loads(cache.read_text())
    assert data["version"] == CACHE_SCHEMA_VERSION
    assert any(record["cp"] == "app-editors/vim" for record in data["entries"].values())
    assert data["prior"]["app-editors/vim"]["tier"] == 5  # kept for the next package
    assert "sys-apps/weird" not in data["prior"]  # a level outside the scale is gone


def test_v1_cache_without_a_model_changes_nothing(tmp_path):
    """No client: the fallback stays conservative and says nothing about the old
    answer — the v1 file is not rewritten, so its levels are not lost either."""
    cache = tmp_path / "tiers.json"
    cache.write_text(json.dumps(V1_CACHE))
    result = TierService(None, cache_path=cache).classify("app-editors/vim-9.1")
    assert (result.tier, result.source) == (1, "fallback")
    assert json.loads(cache.read_text()) == V1_CACHE


def test_prior_of_another_flag_layout_is_history(tmp_path):
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 4, "reason": "display"}'), cache_path=cache).classify(
        "dev-libs/glib-2.84.0", evidence=evidence(iuse=("dbus",), use=("dbus",)))
    client = FakeClient('{"tier": 3}')
    svc = TierService(client, cache_path=cache)
    svc.classify("dev-libs/glib-2.84.0", evidence=evidence(iuse=("dbus", "elf"), use=("dbus",)))
    assert "previously classified as: 4 (`display`)" in client.last_user
    assert len(json.loads(cache.read_text())["entries"]) == 2  # both layouts kept


# --------------------- 4.1/4.2 atomic write, honest loss ---------------------


def test_interrupted_write_keeps_the_previous_readable_cache(tmp_path, monkeypatch):
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 5, "reason": "editor"}'), cache_path=cache).classify(
        "app-editors/vim-9.1")
    before = json.loads(cache.read_text())

    def explode(src, dst):
        raise OSError("killed mid-write")

    monkeypatch.setattr(tiers.os, "replace", explode)
    with pytest.raises(OSError):
        TierService(FakeClient('{"tier": 2}'), cache_path=cache).classify("app-misc/new-1")
    assert json.loads(cache.read_text()) == before  # full and readable
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_the_run_after_an_interrupt_writes_the_full_file(tmp_path, monkeypatch, capsys):
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 5}'), cache_path=cache).classify("app-editors/vim-9.1")
    monkeypatch.setattr(tiers.os, "replace", lambda src, dst: (_ for _ in ()).throw(OSError))
    with pytest.raises(OSError):
        TierService(FakeClient('{"tier": 2}'), cache_path=cache).classify("app-misc/new-1")
    monkeypatch.undo()  # the host recovered; the next run must write the whole file
    TierService(FakeClient('{"tier": 3}'), cache_path=cache).classify("app-misc/other-1")
    records = json.loads(cache.read_text())["entries"]
    assert {r["cp"] for r in records.values()} == {"app-editors/vim", "app-misc/other"}
    # spec: the next run reads the known levels without a loss warning
    assert "lost" not in capsys.readouterr().err


def test_truncated_cache_warns_once_and_classifies_again(tmp_path, capsys):
    cache = tmp_path / "tiers.json"
    cache.write_text('{"version": 2, "entries": {"k": {"tier": 5, "reason": "x"}, '
                     '"k2": {"tier": 4, "reason": "y"}}')  # cut off mid-object
    client = FakeClient('{"tier": 3}')
    result = TierService(client, cache_path=cache).classify("app-misc/odd-1")
    assert (result.source, client.calls) == ("llm", 1)
    err = capsys.readouterr().err
    assert err.count(str(cache)) == 1  # exactly one warning, and it names the file
    assert "2 record(s) lost" in err


def test_unreadable_cache_warns_with_the_path(tmp_path, capsys):
    cache = tmp_path / "tiers.json"
    cache.write_text("[]")  # not a cache at all
    TierService(FakeClient(), cache_path=cache).classify("app-misc/odd-1")
    assert str(cache) in capsys.readouterr().err


def test_records_outside_the_schema_are_skipped_with_a_warning(tmp_path, capsys):
    key = TierService.key_for("dev-libs/good", None)
    cache = tmp_path / "tiers.json"
    cache.write_text(json.dumps({"version": 2, "entries": {
        key: {"tier": 4, "reason": "ok", "cp": "dev-libs/good"},
        "junk-key": {"tier": "four"},
        "off-scale-key": {"tier": 9},
    }}))
    svc = TierService(FakeClient(), cache_path=cache)
    assert svc.lookup("dev-libs/good-1")["tier"] == 4
    err = capsys.readouterr().err
    assert "2 record(s) do not match the schema" in err
    assert svc.lookup("dev-libs/junk-1") is None


def test_replacement_takes_the_mode_of_the_file_it_replaces(tmp_path):
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 5}'), cache_path=cache).classify("app-editors/vim-9.1")
    os.chmod(cache, 0o640)
    TierService(FakeClient('{"tier": 3}'), cache_path=cache).classify("app-misc/new-1")
    assert oct(os.stat(cache).st_mode & 0o777) == "0o640"


def test_new_cache_mirrors_a_neighbour_in_the_state_directory(tmp_path):
    (tmp_path / "other.json").write_text("{}")
    os.chmod(tmp_path / "other.json", 0o600)
    cache = tmp_path / "tiers.json"
    TierService(FakeClient('{"tier": 5}'), cache_path=cache).classify("app-editors/vim-9.1")
    assert oct(os.stat(cache).st_mode & 0o777) == "0o600"
