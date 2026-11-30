"""Synthetic-host tests for the tier evidence seams (tier-classification-evidence
task 1.5): a fake vdb/porttree, never a live host (design D9)."""

import pytest

from aimerge import portage_compat as pc
from aimerge.tiers import package_of


class FakeDbapi:
    """vdb/porttree stand-in: cpv -> aux fields, with cpv_all and aux_get."""

    def __init__(self, aux: dict[str, dict[str, str]], fail: tuple[str, ...] = ()):
        self._aux = aux
        self._fail = fail
        self.aux_calls = 0

    def cpv_all(self):
        return sorted(self._aux)

    def aux_get(self, cpv, keys):
        self.aux_calls += 1
        if cpv in self._fail:
            raise KeyError(cpv)
        return [self._aux[cpv].get(key, "") for key in keys]


@pytest.fixture
def host():
    """Four installed packages: two depend on dev-libs/glib, one on
    sys-apps/baselayout, one on nothing. One cpv has unreadable metadata."""
    vdb = FakeDbapi(
        {
            "app-crypt/gcr-3.41.2": {"RDEPEND": ">=dev-libs/glib-2.74:2= dbus? ( media-libs/gstreamer )"
                                       " !app-crypt/tpm2-tss:0"},
            "gnome-base/gvfs-1.54.2": {"RDEPEND": "|| ( dev-libs/glib:2 virtual/libglib )",
                                       "DEPEND": "sys-devel/gettext"},
            "sys-apps/baselayout-2.18": {"RDEPEND": "", "DEPEND": ""},
            "media-libs/fontconfig-2.15": {"RDEPEND": "virtual/pkgconfig"},
            "broken/pkg-1": {"RDEPEND": "dev-libs/glib"},
        },
        fail=("broken/pkg-1",),
    )
    porttree = FakeDbapi(
        {
            "app-crypt/gcr-3.41.2": {
                "RDEPEND": ">=dev-libs/glib-2.74:2=",
                "DEPEND": "dev-build/meson sys-libs/readline:0=",
                "IUSE": "gtk +introspection -test abi_x86_64",
            }
        }
    )
    return pc.PortageContext(vdb=vdb, porttree=porttree, settings={})


# ------------------------------- dep parsing ---------------------------------


def test_dep_atoms_flattens_groups_conditionals_and_slots():
    text = ("|| ( dev-libs/glib:2 virtual/libglib ) dbus? ( media-libs/gstreamer ) "
            ">=sys-libs/glibc-2.38:2.38= !<app-crypt/tpm2-tss-2.4.6:0 "
            "app-crypt/gcr[gtk,introspection] x11-libs/cairo::gentoo")
    assert pc.dep_atoms(text) == {"dev-libs/glib", "virtual/libglib",
                                 "media-libs/gstreamer", "sys-libs/glibc",
                                 "app-crypt/gcr", "x11-libs/cairo"}


def test_dep_atoms_ignores_noise():
    assert pc.dep_atoms("") == set()
    assert pc.dep_atoms(None) == set()
    assert pc.dep_atoms("|| ( )") == set()
    assert pc.dep_atoms("@world world") == set()  # set references name no package
    assert pc.dep_atoms("!!>=dev-libs/blocker-1") == set()  # a block is not a need


def test_atom_cp_agrees_with_the_tier_cache_key_rule():
    """The cp rule is a machine contract (tier cache keys): the seam and
    `tiers.package_of` must never drift apart."""
    corpus = ["sys-apps/baselayout-2.18-r1", ">=dev-libs/glib-2.74:2=",
              "acct-group/adm-0-r3", "x11-libs/cairo-1.18.0::gentoo",
              "sys-devel/gcc-14:nonsense", "media-libs/fontconfig"]
    for atom in corpus:
        assert pc._atom_cp(atom) == package_of(atom), atom


# ---------------------------- reverse dependencies ----------------------------


def test_reverse_deps_index_counts_only_installed(host):
    assert host.reverse_deps("dev-libs/glib") == ("app-crypt/gcr-3.41.2",
                                                 "gnome-base/gvfs-1.54.2")
    assert host.reverse_deps("sys-apps/baselayout") == ()
    assert host.reverse_deps("dev-libs/absent") == ()


def test_reverse_deps_index_is_built_once(host):
    host.reverse_deps("dev-libs/glib")
    calls = host._dbapi("vdb").aux_calls
    host.reverse_deps("dev-libs/glib")
    host.reverse_deps("sys-devel/gettext")
    assert host._dbapi("vdb").aux_calls == calls  # index cached on the context


def test_unreadable_installed_package_is_skipped_not_fatal(host):
    """A vdb entry whose aux file is gone must not break the whole index: an
    unknown dependency edge is worse than no edge, an exception is worse still."""
    assert "broken/pkg-1" not in " ".join(host.reverse_deps("dev-libs/glib"))
    assert host.reverse_deps("dev-libs/glib")  # still resolves


def test_missing_database_raises_portage_unavailable():
    empty = pc.PortageContext()
    with pytest.raises(pc.PortageUnavailable):
        empty.reverse_deps("dev-libs/glib")
    with pytest.raises(pc.PortageUnavailable):
        empty.depends_on("dev-libs/glib-2.74")


# -------------------------------- depends_on ---------------------------------


def test_depends_on_reads_porttree_metadata(host):
    assert host.depends_on("app-crypt/gcr-3.41.2") == (
        "dev-build/meson", "dev-libs/glib", "sys-libs/readline")


def test_depends_on_unknown_cpv_is_portage_unavailable(host):
    with pytest.raises(pc.PortageUnavailable):
        host.depends_on("dev-libs/nope-1.0")


# ------------------------------ USE state seam --------------------------------


class FakeSettingsConfig:
    """portage `config` clone stand-in: setcpv() latches a cpv, USE reads back."""

    def __init__(self, states: dict[str, str]):
        self.states = states
        self.cpv = None

    def setcpv(self, cpv, mydb=None):
        if cpv not in self.states:
            raise KeyError(cpv)
        self.cpv = cpv

    def __getitem__(self, key):
        return self.states[self.cpv] if key == "USE" else ""


class FakePortage:
    """Only the one entry point the USE seam uses: `config(clone=...)`."""

    def __init__(self, config):
        self.config_object = config
        self.clone_calls = 0

    def config(self, clone=None):
        self.clone_calls += 1
        return self.config_object


@pytest.fixture
def fake_portage(monkeypatch):
    def install(states):
        fake = FakePortage(FakeSettingsConfig(states))
        monkeypatch.setattr(pc, "load_portage", lambda: fake)
        return fake

    return install


def test_package_use_state_returns_effective_and_declared_flags(fake_portage, host):
    fake_portage({"app-crypt/gcr-3.41.2": "gtk abi_x86_64 pam systemd"})
    state = host.package_use_state("app-crypt/gcr-3.41.2")
    assert state["cpv"] == "app-crypt/gcr-3.41.2"
    assert state["use"] == ("abi_x86_64", "gtk", "pam", "systemd")
    assert state["iuse"] == ("+introspection", "-test", "abi_x86_64", "gtk")


def test_package_use_state_reuses_one_settings_clone(fake_portage, host):
    fake = fake_portage({"app-crypt/gcr-3.41.2": "gtk"})
    host.package_use_state("app-crypt/gcr-3.41.2")
    host.package_use_state("app-crypt/gcr-3.41.2")
    assert fake.clone_calls == 1


def test_package_use_state_failure_is_portage_unavailable(fake_portage, host):
    fake_portage({})  # every setcpv blows up
    with pytest.raises(pc.PortageUnavailable):
        host.package_use_state("app-crypt/gcr-3.41.2")


def test_package_use_state_without_settings_is_portage_unavailable(host):
    bare = pc.PortageContext(vdb=host._vdb, porttree=host._porttree)
    with pytest.raises(pc.PortageUnavailable):
        bare.package_use_state("app-crypt/gcr-3.41.2")


# ------------------------------ run-level context -----------------------------


class FakeTree:
    def __init__(self, dbapi):
        self.dbapi = dbapi


def test_portage_context_is_built_once_and_reused(monkeypatch):
    calls = []
    cfg = (
        {"ROOT": "/"},
        {"/": {"vartree": FakeTree(FakeDbapi({})), "porttree": FakeTree(FakeDbapi({}))}},
        None,
    )

    def fake_load(action, args, opts):
        calls.append((action, args, opts))
        return cfg

    monkeypatch.setattr(pc, "load_emerge_config", fake_load)
    monkeypatch.setattr(pc, "_CONTEXT", None)
    first = pc.portage_context()
    assert pc.portage_context() is first
    assert len(calls) == 1
    # read-only config, and never a resolve: the seam's whole point is 0.15 s,
    # not the minutes a depgraph would cost
    assert calls[0] == ("build", [], {"--quiet": True})


def test_portage_context_failure_is_portage_unavailable(monkeypatch):
    def boom(action, args, opts):
        raise SystemExit("!!! error reading profiles")

    monkeypatch.setattr(pc, "load_emerge_config", boom)
    monkeypatch.setattr(pc, "_CONTEXT", None)
    with pytest.raises(pc.PortageUnavailable):
        pc.portage_context()


def test_module_functions_take_an_injected_context(host):
    """The classifier passes the run's context in; nothing here goes through the
    process-wide default (which would need a live host)."""
    assert pc.reverse_deps("dev-libs/glib", context=host)
    assert pc.depends_on("app-crypt/gcr-3.41.2", context=host)
