"""Thin read-only adapter around portage internals.

Single point of contact with portage/`_emerge` internals (design D1/D2): every
read of depgraph, sets, vdb or portageq goes through this module, so a portage
3.0.x minor bump breaks — and gets fixed — in exactly one place.
"""

from __future__ import annotations

import importlib
import re
import subprocess


class PortageUnavailable(RuntimeError):
    pass


def load_portage():
    try:
        return importlib.import_module("portage")
    except ImportError as exc:  # pragma: no cover - depends on host
        raise PortageUnavailable(
            "portage python API is not importable in this interpreter "
            "(aimerge must run under the interpreter that owns sys-apps/portage)"
        ) from exc


def portage_version() -> str:
    portage = load_portage()
    version = getattr(portage, "VERSION", None)
    if not version:  # pragma: no cover - defensive
        raise PortageUnavailable("portage module exposes no VERSION")
    return str(version)


def load_emerge_config(action: str, args: list[str], opts: dict):
    """Build emerge_config exactly like emerge's main() does."""
    actions = importlib.import_module("_emerge.actions")
    return actions.load_emerge_config(action=action, args=args, opts=opts)


def parse_emerge_opts(argv: list[str]) -> tuple[str | None, dict, list[str]]:
    """(action, opts, files) from emerge argv the way emerge itself parses them
    (fix-queued-plan-parsing D2): `_emerge.main.parse_opts` owns the option
    table and applies insert_optional_args itself — never pre-apply it. A
    SystemExit on a rejected flag becomes PortageUnavailable: the caller's
    argv already ran through the real emerge, so only a cli/portage mismatch
    can get here."""
    main_mod = importlib.import_module("_emerge.main")
    try:
        action, opts, files = main_mod.parse_opts(list(argv), silent=True)
    except SystemExit as exc:  # pragma: no cover - depends on host argv
        raise PortageUnavailable(f"portage rejected emerge argv {argv!r}") from exc
    return action, dict(opts), list(files)


def queued_cpvs(graph) -> list[str]:
    """cpvs scheduled to merge in a resolved depgraph (fix-queued-plan-parsing
    D2, verified live): under `--pretend` the altlist filtered by
    `not installed` is exactly the schedule `emerge -p` would show —
    `mergelist` stays empty and `--nodeps` turns the altlist into the whole
    set closure. Tolerates MergeTask-style entries (`entry.pkg`) as well."""
    cpvs: list[str] = []
    for entry in graph.altlist():
        pkg = getattr(entry, "pkg", None) or entry
        if getattr(entry, "installed", False) or getattr(pkg, "installed", False):
            continue
        cpv = str(getattr(pkg, "cpv", pkg) or "")
        if "/" in cpv and cpv not in cpvs:
            cpvs.append(cpv)
    return cpvs


def resolve(emerge_config, spinner=None):
    """Run the resolver (read-only; pass --pretend and the emerge options via
    opts — see parse_emerge_opts; never --nodeps for a queue, see queued_cpvs).

    Returns (success, depgraph, favorites).
    """
    depgraph_mod = importlib.import_module("_emerge.depgraph")
    params_mod = importlib.import_module("_emerge.create_depgraph_params")
    settings, trees, _mtimedb = emerge_config
    myopts = emerge_config.opts
    myparams = params_mod.create_depgraph_params(myopts, emerge_config.action)
    return depgraph_mod.backtrack_depgraph(
        settings,
        trees,
        myopts,
        myparams,
        emerge_config.action,
        emerge_config.args,
        spinner,
    )


def config_sets(emerge_config) -> list[str]:
    """Names of all configured sets."""
    return sorted(emerge_config.target_config.setconfig.getSets())


def set_atoms(emerge_config, set_name: str) -> list[str]:
    """Resolved atoms of a configured set (e.g. "world", "system")."""
    atoms = emerge_config.target_config.setconfig.getSetAtoms(set_name, set())
    return sorted(str(atom) for atom in atoms)


def world_atoms(world_path: str = "/var/lib/portage/world") -> list[str]:
    """Atoms listed in the world file (read-only; the file portage itself
    writes). Slot validators go through this module, never through ad-hoc
    readers (design D1/D2 of the thin adapter)."""
    try:
        with open(world_path) as fh:
            text = fh.read()
    except OSError as exc:
        raise PortageUnavailable(f"cannot read world file {world_path}: {exc}") from exc
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _vdb_api():
    return load_portage().vartree().dbapi


def vdb_contents(cpv: str) -> list[str]:
    """Installed file list for a cpv from vdb CONTENTS aux field."""
    raw = vdb_aux(cpv, "CONTENTS")
    names = []
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in ("obj", "dir", "sym"):
            names.append(parts[1])
    return names


def installed_cpvs(category: str | None = None) -> list[str]:
    """All (or one-category) installed cpv strings."""
    keys = [str(k) for k in _vdb_api().cpv_all()]
    if category:
        keys = [k for k in keys if k.startswith(f"{category}/")]
    return sorted(keys)


def tree_root() -> str | None:
    """PORTDIR — the ebuild tree on disk, or None when portage is not importable
    here or answers nothing. The repair ladder reads it to decide whether a user
    patch is feasible (spec: overlay-patching "Minimal-intervention ladder"), and
    None is the conservative answer: no tree, no patch level."""
    try:
        return str(load_portage().settings["PORTDIR"] or "") or None
    except (Exception, SystemExit):  # a broken profile exits rather than raises
        return None


def env_value(key: str) -> str:
    """portageq-compatible environment lookup (subprocess to the real portageq)."""
    proc = subprocess.run(
        ["portageq", "envvar", key],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def vdb_aux(cpv: str, field: str) -> str:
    """Arbitrary vdb aux field (USE, SLOT, REPO...); read-only."""
    return str(_vdb_api().aux_get(cpv, [field])[0])


def emerge_info(emerge_binary: str = "emerge") -> str:
    """Output of `emerge --info`; read-only metadata for the system context."""
    import subprocess

    try:
        proc = subprocess.run(
            [emerge_binary, "--info"], capture_output=True, text=True, timeout=180
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PortageUnavailable(f"emerge --info: {exc}") from exc
    return proc.stdout


# ---------------- tier evidence seams (tier-classification-evidence D1/D2) -----
#
# Everything the risk-tier classifier learns about the host is read here, through
# portage's own Python API, once per run: which installed packages depend on a
# given package, what a package itself depends on, and the effective USE state of
# a package. `tiers.py` never imports portage — it receives these values (D1).


_DEP_NOISE = frozenset({"||", "(", ")"})


def _atom_cp(token: str) -> str | None:
    """`>=dev-libs/glib-2.74:2=`, `app-crypt/gcr[gtk]`, `media-libs/x-1::repo`
    -> `dev-libs/glib`, `app-crypt/gcr`, `media-libs/x`. The category/package rule
    mirrors `tiers.package_of` (the machine contract for tier cache keys); a test
    pins the two against each other so they cannot drift."""
    token = token.strip()
    if not token or token in _DEP_NOISE or token.endswith("?"):
        return None  # `|| (`, parens, and `foo?` conditionals name nothing
    if token.startswith("!"):
        return None  # a block is "must not be installed", not a dependency
    atom = re.sub(r"^[<>=~]+", "", token)
    atom = atom.split("[")[0].split(":")[0]
    if "/" not in atom or atom.startswith("@"):
        return None  # set references (`@world`) and bare words name no package
    head, _, tail = atom.partition("/")
    version = re.split(r"[-](\d|[A-Za-z]*\d)", tail)
    pkg = version[0]
    return f"{head}/{pkg}" if pkg else None


def dep_atoms(depstring: str | None) -> set[str]:
    """Category/package names a portage dependency string pulls in, flattened over
    `|| ( a b )` groups and use-conditionals. Read-only string parsing: no dbapi
    call, so it is unit-testable on synthetic dep strings."""
    cps = set()
    for token in str(depstring or "").split():
        cp = _atom_cp(token)
        if cp:
            cps.add(cp)
    return cps


class PortageContext:
    """One read-only read of portage, reused by every classification in a run.

    The reverse-dependency index scans the installed tree once (measured: 0.29 s
    for 2130 packages) and the settings clone used to compute effective USE is
    built once too (measured: 1.6-2.6 ms per `setcpv`). Tests inject their own
    `vdb`/`porttree`/`settings` and never need a live host (design D9).
    """

    def __init__(self, emerge_config=None, *, vdb=None, porttree=None, settings=None):
        self.settings = settings
        self.emerge_config = emerge_config
        self._vdb = vdb
        self._porttree = porttree
        if emerge_config is not None:
            cfg_settings, trees, _mtimedb = emerge_config
            self.settings = cfg_settings if settings is None else settings
            root = str(cfg_settings.get("ROOT", "/") or "/")
            root_trees = trees.get(root) or next(iter(trees.values()), {})
            self._vdb = root_trees.get("vartree").dbapi if vdb is None else vdb
            self._porttree = (
                root_trees.get("porttree").dbapi if porttree is None else porttree
            )
        self._reverse: dict[str, tuple[str, ...]] | None = None
        self._use_settings = None
        self._contents: dict[str, tuple[str, ...] | None] = {}

    # -- dependencies -------------------------------------------------------
    def _dbapi(self, which: str):
        api = self._vdb if which == "vdb" else self._porttree
        if api is None:
            raise PortageUnavailable(f"portage {which} database is not available")
        return api

    def reverse_deps_index(self) -> dict[str, tuple[str, ...]]:
        """cp -> installed cpvs whose RDEPEND/DEPEND names it (design D2: the
        installed tree only, because the tier question is "what breaks on THIS
        host", not "what could depend on it")."""
        if self._reverse is None:
            dbapi = self._dbapi("vdb")
            index: dict[str, set[str]] = {}
            for cpv in sorted(str(c) for c in dbapi.cpv_all()):
                try:
                    fields = dbapi.aux_get(cpv, ["RDEPEND", "DEPEND"])
                except (KeyError, OSError, AttributeError, TypeError):
                    continue  # a package whose metadata cannot be read is not a dependent
                for cp in dep_atoms(" ".join(str(field or "") for field in fields)):
                    index.setdefault(cp, set()).add(cpv)
            self._reverse = {cp: tuple(sorted(deps)) for cp, deps in index.items()}
        return self._reverse

    def reverse_deps(self, cp: str) -> tuple[str, ...]:
        """Installed packages that depend on `cat/pkg`."""
        return self.reverse_deps_index().get(cp, ())

    def depends_on(self, cpv: str) -> tuple[str, ...]:
        """Category/package names this package itself depends on (porttree
        metadata: RDEPEND + DEPEND of that exact cpv)."""
        portdb = self._dbapi("porttree")
        try:
            fields = portdb.aux_get(cpv, ["RDEPEND", "DEPEND"])
        except (KeyError, OSError, AttributeError, TypeError) as exc:
            raise PortageUnavailable(f"portage metadata for {cpv}: {exc}") from exc
        return tuple(sorted(dep_atoms(" ".join(str(field or "") for field in fields))))

    def set_members(self, name: str) -> tuple[str, ...]:
        """Atoms of a configured set (`system`, `world`) — the intersections the
        tier aggregate names by hand (D3). Read-only, like everything here."""
        if self.emerge_config is None:
            raise PortageUnavailable(f"no emerge config to resolve set {name}")
        try:
            return tuple(set_atoms(self.emerge_config, name))
        except (KeyError, OSError, AttributeError, TypeError) as exc:
            raise PortageUnavailable(f"cannot resolve set {name}: {exc}") from exc

    # -- USE state ----------------------------------------------------------
    def _use_config(self):
        """A single clone of the host settings: `setcpv` is called on it per
        package, the way portage's own porttree reuses one doebuild settings."""
        if self.settings is None:
            raise PortageUnavailable("portage settings are not available")
        if self._use_settings is None:
            try:
                self._use_settings = load_portage().config(clone=self.settings)
            except Exception as exc:  # pragma: no cover - depends on host
                raise PortageUnavailable(f"cannot clone portage settings: {exc}") from exc
        return self._use_settings

    def package_use_state(self, cpv: str) -> dict:
        """Effective USE of one package: the whole host-side set (measured: 456
        flags) and the IUSE set the package itself declares. Signing a flag as
        on/off and picking the package's own subset is `tiers.flag_state`'s job —
        this seam only reads (design D1/D4)."""
        portdb = self._dbapi("porttree")
        config = self._use_config()
        try:
            iuse = str(portdb.aux_get(cpv, ["IUSE"])[0] or "")
            config.setcpv(cpv, mydb=portdb)
            use = str(config["USE"] or "")
        except PortageUnavailable:
            raise
        except Exception as exc:  # portage raises all sorts for a missing cpv
            raise PortageUnavailable(f"cannot read USE state of {cpv}: {exc}") from exc
        return {
            "cpv": cpv,
            "use": tuple(sorted(set(use.split()))),
            "iuse": tuple(sorted(set(iuse.split()))),
        }

    # -- installed files -----------------------------------------------------
    def installed_files(self, cpv: str) -> tuple[str, ...] | None:
        """The file list of one installed cpv, from vdb `CONTENTS` (the leaf rule
        reads it: change tier-classification-throughput D1).

        None means "the rule must stay silent": that cpv is not installed (the plan
        wants a newer version, so its files are not on the host yet), or portage
        would not say. Measured cost is ~0.6 ms per package, and the caller reads
        only the candidates the earlier signs left open."""
        memo = self._contents
        if cpv in memo:
            return memo[cpv]
        files: tuple[str, ...] | None = None
        try:
            raw = str(self._dbapi("vdb").aux_get(cpv, ["CONTENTS"])[0] or "")
        except (KeyError, IndexError, OSError, AttributeError, TypeError):
            raw = ""
        if raw:
            names = [line.split()[1] for line in raw.splitlines()
                     if len(line.split()) >= 2 and line.split()[0] in ("obj", "dir", "sym")]
            files = tuple(names) or None
        memo[cpv] = files
        return files


_CONTEXT: PortageContext | None = None


def portage_context(*, refresh: bool = False) -> PortageContext:
    """Host context for the run: `load_emerge_config` without resolving
    (measured: 0.09-0.15 s), built once and reused. Failure is PortageUnavailable,
    never a half-built context."""
    global _CONTEXT
    if _CONTEXT is None or refresh:
        try:
            cfg = load_emerge_config(action="build", args=[], opts={"--quiet": True})
        except (Exception, SystemExit) as exc:  # a broken profile exits, not raises
            raise PortageUnavailable(f"cannot load portage config: {exc}") from exc
        _CONTEXT = PortageContext(cfg)
    return _CONTEXT


def package_use_state(cpv: str, context: PortageContext | None = None) -> dict:
    return (context or portage_context()).package_use_state(cpv)


def reverse_deps(cp: str, context: PortageContext | None = None) -> tuple[str, ...]:
    return (context or portage_context()).reverse_deps(cp)


def depends_on(cpv: str, context: PortageContext | None = None) -> tuple[str, ...]:
    return (context or portage_context()).depends_on(cpv)
