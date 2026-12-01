"""Declared levels in `/etc/portage/aimerge/tiers/<tier>` and the deterministic leaf
rule (change tier-classification-throughput, tasks 2.5 and 3.4). Fixtures only: the
declaration directory lives in `tmp_path`, never in `/etc` (design D8)."""

import json
from pathlib import Path

import pytest
from test_plan_tiering import Collector, FakeClient, FakeContext

from aimerge import plan as plan_mod
from aimerge import portage_compat
from aimerge.tiers import (
    DEFAULT_HINTS,
    PackageEvidence,
    TierService,
    cache_key,
    cpv_parts,
    has_service_trace,
    leaf_rest,
    package_of,
    parse_declaration,
    read_declarations,
    tier_for_dir_name,
)

# ------------------------------- the directory --------------------------------


def declare(root, tier_dir, *lines, name="manual"):
    """One file of one level, the way the operator would write it."""
    target = root / tier_dir
    target.mkdir(parents=True, exist_ok=True)
    (target / name).write_text("\n".join(lines) + "\n")
    return target / name


def test_an_absent_directory_is_the_normal_state_and_is_silent(tmp_path):
    declarations = read_declarations(str(tmp_path / "nope"))
    assert declarations.entries == () and declarations.warnings == ()


def test_a_directory_is_named_by_level_and_holds_any_file_names(tmp_path):
    declare(tmp_path, "rest", "app-misc/yazi", name="curious")
    declare(tmp_path, "boot", "sys-boot/refind", name="whatever-i-like")
    declare(tmp_path, "1", "sys-kernel/vanilla-sources", name="by-number")
    declarations = read_declarations(str(tmp_path))
    assert declarations.level_for("app-misc/yazi-0.4.3") is not None
    assert declarations.level_for("app-misc/yazi-0.4.3").tier == 5
    assert declarations.level_for("sys-boot/refind-0.9.2").tier == 1
    # the ordinal names the same vocabulary as the word
    assert declarations.level_for("sys-kernel/vanilla-sources-6.12").tier == 1


def test_comments_and_blank_lines_are_free(tmp_path):
    declare(tmp_path, "rest", "# my laptop's oddities", "", "app-misc/yazi")
    declarations = read_declarations(str(tmp_path))
    assert len(declarations.entries) == 1 and declarations.warnings == ()


def test_a_pinned_declaration_matches_only_that_version(tmp_path):
    declare(tmp_path, "network", "=dev-libs/glib-2.84.0")
    declarations = read_declarations(str(tmp_path))
    assert declarations.level_for("dev-libs/glib-2.84.0") is not None
    assert declarations.level_for("dev-libs/glib-2.86.0") is None


def test_a_bare_name_covers_every_version(tmp_path):
    declare(tmp_path, "network", "dev-libs/glib")
    declarations = read_declarations(str(tmp_path))
    assert declarations.level_for("dev-libs/glib-2.84.0").tier == 3
    assert declarations.level_for("dev-libs/glib-2.86.0-r1").tier == 3


@pytest.mark.parametrize("line", [
    ">=dev-libs/glib-2 slots and use deps",
    "dev-libs/glib:2",
    "app-crypt/gcr[gtk]",
    "!<dev-libs/boost-1.9",
    "@world",
    "dev-libs/glib extra words",
    "glib",
    "=dev-libs/glib",
])
def test_an_unsupported_line_is_skipped_and_named(tmp_path, line):
    declare(tmp_path, "rest", line, "app-misc/yazi")
    declarations = read_declarations(str(tmp_path))
    assert [entry.cp for entry in declarations.entries] == ["app-misc/yazi"]
    assert len(declarations.warnings) == 1
    assert f"{tmp_path}/rest/manual:1" in declarations.warnings[0]


def test_a_typo_in_a_level_name_is_said_not_swallowed(tmp_path):
    declare(tmp_path, "netowrk", "dev-libs/glib")
    declarations = read_declarations(str(tmp_path))
    assert declarations.entries == ()
    assert "netowrk" in declarations.warnings[0]


def test_two_levels_of_one_package_resolve_to_the_strictest(tmp_path):
    declare(tmp_path, "boot", "dev-libs/glib")
    declare(tmp_path, "rest", "dev-libs/glib", name="other")
    declarations = read_declarations(str(tmp_path))
    assert declarations.level_for("dev-libs/glib-2.84.0").tier == 1
    assert len(declarations.warnings) == 1
    assert "boot" in declarations.warnings[0] and "rest" in declarations.warnings[0]


def test_an_unreadable_file_costs_itself_only(tmp_path, monkeypatch):
    declare(tmp_path, "rest", "app-misc/yazi", name="broken")
    declare(tmp_path, "rest", "app-misc/other", name="readable")
    real_read = Path.read_text

    def read_text(self, *args, **kwargs):
        if self.name == "broken":
            raise OSError("Permission denied")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    declarations = read_declarations(str(tmp_path))
    assert [entry.cp for entry in declarations.entries] == ["app-misc/other"]
    assert any("broken" in line for line in declarations.warnings)


def test_cpv_parts_split_a_name_from_a_version():
    assert cpv_parts("sys-libs/zlib-1.3.1:0/1::gentoo") == ("sys-libs/zlib", "1.3.1")
    assert cpv_parts("net-wireless/ipw2100-fw-3.10") == ("net-wireless/ipw2100-fw", "3.10")
    assert cpv_parts("app-misc/yazi") == ("app-misc/yazi", None)
    assert parse_declaration("=media-libs/libpng-1.6.44") == ("media-libs/libpng", "1.6.44")
    assert tier_for_dir_name("6") is None and tier_for_dir_name("display") == 4


# ----------------------------- the service, ordered ---------------------------


def service(cache=None, declarations=None, client=None):
    return TierService(client or FakeClient(), cache_path=cache,
                       declarations=declarations)


def test_a_declaration_beats_a_built_in_hint(tmp_path):
    declare(tmp_path, "display", "sys-libs/glibc")
    svc = service(declarations=read_declarations(str(tmp_path)))
    found = svc.classify("sys-libs/glibc-2.42")
    assert DEFAULT_HINTS["sys-libs/glibc"] == 1
    assert (found.tier, found.source) == (4, "declared")
    assert str(tmp_path) in found.reason


def test_a_declaration_beats_a_measured_cache_record_and_leaves_it(tmp_path):
    cache = tmp_path / "cache.json"
    warm = service(cache=cache)
    warm.classify("app-misc/odd-1.0", evidence=PackageEvidence(cpv="app-misc/odd-1.0"))
    before = json.loads(cache.read_text())

    declare(tmp_path / "host", "boot", "app-misc/odd")
    svc = service(cache=cache, declarations=read_declarations(str(tmp_path / "host")))
    found = svc.classify("app-misc/odd-1.0",
                         evidence=PackageEvidence(cpv="app-misc/odd-1.0"))
    assert (found.tier, found.source) == (1, "declared")
    assert json.loads(cache.read_text()) == before  # untouched, still a measurement


def test_a_declaration_survives_a_flag_change(tmp_path):
    declare(tmp_path, "network", "dev-libs/glib")
    svc = service(cache=None, declarations=read_declarations(str(tmp_path)))
    flags = PackageEvidence(cpv="dev-libs/glib-2.84.0", use_state=("dbus",))
    assert svc.classify("dev-libs/glib-2.84.0", evidence=flags).source == "declared"
    other = PackageEvidence(cpv="dev-libs/glib-2.84.0", use_state=())
    assert svc.classify("dev-libs/glib-2.84.0", evidence=other).source == "declared"


def test_a_declaration_needs_no_model_and_no_cache_key(tmp_path):
    declare(tmp_path, "rest", "app-misc/yazi")
    svc = service(cache=None, declarations=read_declarations(str(tmp_path)),
                  client=None)
    found = svc.classify("app-misc/yazi-0.4.3")
    assert (found.tier, found.source, found.evidence) == (5, "declared", "none")
    assert svc.needs_model("app-misc/yazi-0.4.3") is False


def test_a_declaration_of_the_cache_key_never_touches_the_cache_file(tmp_path):
    cache = tmp_path / "cache.json"
    declare(tmp_path / "host", "rest", "app-misc/yazi")
    svc = TierService(FakeClient(), cache_path=cache,
                      declarations=read_declarations(str(tmp_path / "host")))
    svc.classify("app-misc/yazi-0.4.3", evidence=PackageEvidence(cpv="app-misc/yazi-0.4.3"))
    assert not cache.exists()


def test_known_levels_count_a_declaration(tmp_path):
    declare(tmp_path, "boot", "sys-apps/oddity")
    svc = service(declarations=read_declarations(str(tmp_path)))
    assert svc.known_levels()["sys-apps/oddity"] == 1


# ------------------------------- the leaf rule --------------------------------


def files(*paths):
    return tuple(paths)


def test_a_leaf_without_service_traces_is_rest():
    rule = leaf_rest(dependents=(), in_system=False,
                     installed_files=files("/usr/bin/yazi", "/usr/share/man/man1/yazi.1.gz"))
    assert rule is not None and rule.tier == 5


@pytest.mark.parametrize("path", [
    "/etc/init.d/zookeeper",
    "/etc/conf.d/redis",
    "/usr/lib/systemd/system/redis.service",
    "/usr/lib64/systemd/system/redis.service",
    "/usr/lib/sysusers.d/x.conf",
    "/usr/lib/tmpfiles.d/x.conf",
    "/etc/pam.d/x",
    "/etc/xorg.conf.d/10-intel.conf",
    "/usr/lib/firmware/ipw2100-3.10.fw",
    "/lib/firmware/ipw2200-5.13.fw",
    "/usr/lib/modules/x.ko",
    "/usr/lib64/xorg/modules/drivers/intel_drv.so",
    "/usr/lib/dri/radeonsi_dri.so",
    "/etc/grub.d/10_linux",
    "/usr/lib/grub/x86_64-efi/moddep.lst",
    # a login entry is not a daemon, and `rest` would be a lie: it is `display`
    "/etc/lightdm/lightdm-gtk-greeter.conf",
    "/usr/share/xsessions/hyprland.desktop",
    "/usr/share/wayland-sessions/sway.desktop",
    "/usr/share/xgreeters/lightdm-gtk-greeter.desktop",
])
def test_a_service_trace_silences_the_rule(path):
    assert has_service_trace([path, "/usr/bin/x"]) is True
    assert leaf_rest((), False, files(path, "/usr/bin/x")) is None


def test_a_data_package_still_qualifies():
    assert has_service_trace(["/usr/share/doc/x/readme.gz", "/usr/bin/x"]) is False
    # the ordinary places a tool's own config lives are not a login or a service
    assert has_service_trace(["/etc/mpv/mpv.conf", "/usr/bin/mpv"]) is False


def test_no_dependents_because_portage_is_silent_is_not_a_rest():
    assert leaf_rest(dependents=("app-crypt/gcr-3.41.2",), in_system=False,
                     installed_files=files("/usr/bin/x")) is None
    assert leaf_rest(dependents=(), in_system=True, installed_files=files("/usr/bin/x")) is None
    assert leaf_rest(dependents=(), in_system=False, installed_files=None) is None


def test_the_rule_is_never_stricter_than_rest():
    rule = leaf_rest((), False, files("/usr/bin/x"))
    assert rule.tier == 5


# ------------------------- the rule inside the plan phase ---------------------


class LeafContext(FakeContext):
    """A context that also answers `installed_files`, and says which cpvs have no
    installed files at all (a planned version nobody has merged yet)."""

    def __init__(self, installed=None, missing=(), **kwargs):
        super().__init__(**kwargs)
        self.installed = installed or {}
        self.missing = set(missing)
        self.read = []

    def reverse_deps(self, cp):
        return ()

    def installed_files(self, cpv):
        self.read.append(cpv)
        if cpv in self.missing:
            return None
        return tuple(self.installed.get(cpv, ("/usr/bin/tool",)))


def test_a_leaf_package_needs_no_model_call(tmp_path):
    context = LeafContext()
    client = FakeClient()
    svc = TierService(client, cache_path=None)
    announce = Collector()
    entries = plan_mod.classify_queue(["app-misc/yazi-0.4.3"], svc, context=context,
                                      announce=announce)
    assert [(e.tier, e.tier_source) for e in entries] == [(5, "heuristic")]
    assert client.calls == 0
    assert not any(line.startswith("tiering ") for line in announce)


def test_a_leaf_record_is_cached_as_a_rule_answer(tmp_path):
    cache = tmp_path / "tiers.json"
    context = LeafContext()
    client = FakeClient()
    first = plan_mod.classify_queue(["app-misc/yazi-0.4.3"], TierService(client,
                                                                        cache_path=cache),
                                    context=context, announce=Collector())
    assert first[0].tier_source == "heuristic" and client.calls == 0
    record = next(iter(json.loads(cache.read_text())["entries"].values()))
    assert record["source"] == "heuristic"
    # the next run hits the cache and stays out of the model
    second = TierService(client, cache_path=cache)
    entries = plan_mod.classify_queue(["app-misc/yazi-0.4.3"], second, context=context,
                                      announce=Collector())
    assert entries[0].tier_source == "cache"
    assert client.calls == 0


def test_the_rule_answers_on_a_host_without_a_model(tmp_path):
    """The rule reads the host, not the endpoint: without a client a provable leaf
    keeps its `rest` instead of the conservative default, and the answer is cached
    like any other (spec: risk-tiers "Heuristic layer closes a distinguishable tail")."""
    cache = tmp_path / "tiers.json"
    svc = TierService(None, cache_path=cache)
    found = svc.classify("app-misc/yazi-0.4.3", evidence=PackageEvidence(cpv="app-misc/yazi-0.4.3"),
                         leaf=leaf_rest((), False, ("/usr/bin/yazi",)))
    assert (found.tier, found.source) == (5, "heuristic")
    # nothing was asked, and the package the rule did not vouch for is still
    # conservative — the rule relaxes, it does not research
    silent = svc.classify("dev-libs/oddity-1.0",
                          evidence=PackageEvidence(cpv="dev-libs/oddity-1.0"))
    assert (silent.tier, silent.source) == (1, "fallback")
    sources = [r["source"] for r in json.loads(cache.read_text())["entries"].values()]
    assert sources == ["heuristic"]


def test_a_package_without_installed_files_keeps_its_model_call():
    context = LeafContext(missing=["app-misc/yazi-0.4.3"])
    client = FakeClient()
    entries = plan_mod.classify_queue(["app-misc/yazi-0.4.3"],
                                      TierService(client, cache_path=None),
                                      context=context, announce=Collector())
    assert client.calls == 1
    assert entries[0].tier_source == "llm"


def test_a_service_trace_keeps_the_model_call():
    context = LeafContext(installed={"app-misc/daemon-1.0": ("/usr/bin/d",
                                                             "/etc/init.d/d")})
    client = FakeClient()
    entries = plan_mod.classify_queue(["app-misc/daemon-1.0"],
                                      TierService(client, cache_path=None),
                                      context=context, announce=Collector())
    assert client.calls == 1 and entries[0].tier_source == "llm"


def test_a_dependent_or_a_system_member_keeps_the_model_call():
    class SystemLeaf(LeafContext):
        def reverse_deps(self, cp):
            return ("app-crypt/gcr-3.41.2",) if cp == "app-misc/dep" else ()

        def set_members(self, name):
            if name == "system":
                return ("app-misc/systemed",)
            raise portage_compat.PortageUnavailable("no @world")

    context = SystemLeaf()
    client = FakeClient()
    entries = plan_mod.classify_queue(["app-misc/dep-1.0", "app-misc/systemed-1.0",
                                       "app-misc/plain-1.0"],
                                      TierService(client, cache_path=None),
                                      context=context, announce=Collector())
    assert [e.tier_source for e in entries] == ["llm", "llm", "heuristic"]
    assert client.calls == 2


def test_a_hint_is_not_scanned_and_the_estimate_says_what_is_closed():
    context = LeafContext(installed={"app-misc/daemon-1.0": ("/usr/bin/d",
                                                             "/etc/conf.d/d")})
    client = FakeClient()
    announce = Collector()
    entries = plan_mod.classify_queue(
        ["sys-libs/glibc-2.42", "app-misc/yazi-0.4.3", "app-misc/daemon-1.0"],
        TierService(client, cache_path=None), context=context, announce=announce)
    # the hint was not measured; the other two were, and the rule read their files
    assert context.asked == ["app-misc/yazi-0.4.3", "app-misc/daemon-1.0"]
    assert [e.tier_source for e in entries] == ["hint", "heuristic", "llm"]
    assert client.calls == 1
    assert "closed before the model: 1 hint, 1 heuristic" in announce[1]


def test_declared_packages_are_closed_before_anything_else(tmp_path):
    declare(tmp_path, "rest", "app-misc/yazi")
    context = LeafContext()
    svc = TierService(FakeClient(), cache_path=None,
                      declarations=read_declarations(str(tmp_path)))
    announce = Collector()
    entries = plan_mod.classify_queue(["app-misc/yazi-0.4.3", "app-misc/other-1.0"],
                                      svc, context=context, announce=announce)
    assert context.asked == ["app-misc/other-1.0"]
    assert [e.tier_source for e in entries] == ["declared", "heuristic"]
    # nothing is left for the model, so nothing is promised to it (spec:
    # progress-logging "Plan risk-tiering progress"), now including a plan the
    # operator declared away
    assert announce == []


def test_the_cache_read_is_not_offered_to_the_rule(tmp_path):
    """A cached level is a measurement of this host and wins over a rule that could
    only relax it (spec: risk-tiers "Heuristic layer closes a distinguishable tail")."""
    cache = tmp_path / "tiers.json"
    context = LeafContext()
    ev = plan_mod.collect_evidence(["app-misc/odd-1.0"], context)["app-misc/odd-1.0"]
    TierService(FakeClient('{"tier": 2, "reason": "login tool"}'), cache_path=cache)\
        .classify("app-misc/odd-1.0", evidence=ev)  # measured by the model, not the rule
    assert next(iter(json.loads(cache.read_text())["entries"].values()))["source"] == "llm"

    entries = plan_mod.classify_queue(["app-misc/odd-1.0"],
                                      TierService(FakeClient(), cache_path=cache),
                                      context=context, announce=Collector())
    assert entries[0].tier_source == "cache" and entries[0].tier == 2


def test_cache_key_of_a_rule_answer_matches_the_package_flags():
    ev = PackageEvidence(cpv="app-misc/odd-1.0", use_state=("dbus",), iuse=("dbus",))
    assert cache_key("app-misc/odd", ("+dbus",), False) == TierService.key_for(
        package_of("app-misc/odd-1.0"), ev)
