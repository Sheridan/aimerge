"""The README must describe the whole observable surface of the utility.

spec: documentation-completeness "Documentation coverage is enforced", "README documents the
whole command-line surface", "README documents every config-file option", "README documents the
data directories".

Every expectation is taken from the source of truth (flag registry, config defaults, color
table, path constants, exit-code literals), so a new flag, key, color or path that lands
without a README entry fails here — and fails the package build, which runs this suite.
"""
import inspect
import pathlib
import re

import pytest

from aimerge import (changelog, cli, config, config_edit, flags, gate, journal, overlay,
                     prompts, rollback, sandbox, state, tiers, triage, ui, whitelist)

ROOT = pathlib.Path(__file__).resolve().parent.parent
README_PATH = ROOT / "README.md"

pytestmark = pytest.mark.skipif(
    not README_PATH.exists(), reason="README.md is not shipped with this tree"
)

# Flags aimerge recognizes or rewrites but that are not in its own-flag registry: the
# first-argument meta flags and the emerge flags read/removed/injected, plus the update
# flags whose presence changes the plan-triage verdict (triage.UPDATE_FLAGS).
OBSERVED_EMERGE_FLAGS = (
    "-a", "--ask", "-p", "--pretend", "-v", "--verbose", "--resume",
    "--version", "-V", "--help", "--color=y",
    *triage.UPDATE_FLAGS,
)

# Exit codes the tool can return: 0 plus the codes cli.py returns itself. 1 belongs to the
# one mode that fails soft on its own (`--changelog`, spec: run-reporting "Manual changelog
# invocation fails soft"); the rest are the interface's structural codes.
OWN_EXIT_CODES = (1, 3, 4, 5, 6, 7, 130)

# Environment variables the tool reads, whatever the source happens to spell.
READ_ENV_VARS = (
    "AIMERGE_CONFIG", "AIMERGE_RUNS_DIR", "AIMERGE_TIERS_CACHE", "AIMERGE_TIERS_DIR",
    "AIMERGE_PROMPTS_DIR", "AIMERGE_GENERATED_PROMPTS_DIR", "NO_COLOR", "TERM",
    "LC_ALL", "LC_MESSAGES", "LANG",
)

# Paths with no module constant of their own (suffixes and derived locations).
DERIVED_PATHS = (
    "/etc/portage/repos.conf/aimerge.conf",
    "/etc/portage/patches",
    "/usr/share/aimerge/aimerge.json.default",
    "/usr/share/aimerge/prompts",
    "/var/lib/aimerge/prompts/system.json",
    "/var/log/aimerge",
    "/etc/portage/aimerge.json",
)


@pytest.fixture(scope="module")
def readme() -> str:
    return README_PATH.read_text(encoding="utf-8")


def _missing(readme: str, tokens) -> list[str]:
    return sorted(token for token in tokens if token not in readme)


def _flatten_defaults(mapping: dict, prefix: str = "") -> list[str]:
    keys: list[str] = []
    for key, value in mapping.items():
        keys.append(prefix + key)
        # llm_colors slots are checked through ui.LLM_KEYS; agent is not in DEFAULTS.
        if isinstance(value, dict) and key != "llm_colors":
            keys += _flatten_defaults(value, prefix=f"{prefix + key}.")
    return keys


def _source(module) -> str:
    return inspect.getsource(module)


def _const(module, name: str) -> str:
    """A module constant read from source: conftest redirects the log paths per test."""
    match = re.search(rf"^{name} = [\"'](.*?)[\"']", _source(module), re.M)
    assert match, f"{module.__name__} no longer defines {name} as a string literal"
    return match.group(1)


def test_every_own_flag_is_documented(readme):
    """spec: documentation-completeness "README documents the whole command-line surface"."""
    assert not _missing(readme, flags.OWN_FLAGS), "own flags missing from the README"


def test_read_or_rewritten_emerge_flags_are_documented(readme):
    assert not _missing(readme, OBSERVED_EMERGE_FLAGS), "emerge flags missing from the README"


def test_no_config_option_on_the_command_line_is_implied(readme):
    # The config path is environment-only; the README must say so rather than hint at a flag.
    assert "no `--config`" in readme or "There is no `--config`" in readme


def test_exit_codes_are_documented(readme):
    for code in OWN_EXIT_CODES:
        assert re.search(rf"^\| `?{code}`? \|", readme, re.M), f"exit code {code} has no row"
        assert str(code) in _source(cli), f"exit code {code} is not returned by cli.py anymore"
    assert "emerge's code" in readme or "emerge's return code" in readme


def test_environment_variables_are_documented(readme):
    assert not _missing(readme, READ_ENV_VARS)
    # Drift guard: a new AIMERGE_* variable in the source must be documented too.
    src = "\n".join(_source(module) for module in
                    (cli, config, tiers, prompts, changelog, ui, state, sandbox, rollback,
                     journal, gate, overlay, whitelist, config_edit))
    declared = set(re.findall(r"[\"'](AIMERGE_[A-Z_]+)[\"']", src))
    assert declared, "no AIMERGE_* variable found in the source — the scan itself broke"
    assert not _missing(readme, declared), "undocumented environment variable"


def test_every_config_key_is_documented(readme):
    keys = _flatten_defaults(config.DEFAULTS)
    assert not _missing(readme, keys), "config keys missing from the README"
    assert "agent.web_access" in readme


def test_deprecated_and_removed_keys_are_documented(readme):
    assert not _missing(readme, config._ALIASES), "deprecated alias missing from the README"
    assert not _missing(readme, config._REMOVED_KEYS), "removed key missing from the README"


def test_color_configuration_is_documented(readme):
    assert not _missing(readme, ui.COLOR_SGR), "accepted color name missing from the README"
    assert not _missing(readme, ui.LLM_KEYS), "llm_colors slot missing from the README"


def test_runtime_paths_are_documented(readme):
    constants = {
        "config file": _const(config, "CONFIG_PATH"),
        "runs directory": _const(state, "RUNS_DIR"),
        "tier cache": _const(tiers, "CACHE_PATH"),
        "tier declarations": _const(tiers, "DECLARED_DIR"),
        "decision journal": _const(journal, "JOURNAL_PATH"),
        "decision audit": _const(gate, "AUDIT_PATH"),
        "snapshot base": _const(rollback, "SNAP_BASE"),
        "archive base": _const(rollback, "ARCHIVE_BASE"),
        "overlay root": _const(overlay, "OVERLAY_ROOT"),
        "overlay repos.conf": _const(overlay, "REPOS_CONF"),
        "generated prompts": _const(prompts, "GENERATED_DIR"),
        "installed prompt rules": _const(prompts, "INSTALL_RULES_DIR"),
        "news directory": _const(changelog, "NEWS_DIR"),
        "GLESA index": _const(changelog, "GLESA_INDEX"),
        "world file": _const(whitelist, "WORLD_FILE"),
    }
    missing = {name: value for name, value in constants.items()
               if value.strip("/") and value not in readme}
    assert not missing, f"undocumented runtime paths: {missing}"
    for artifact in (state.PLAN_ARTIFACT, state.ANSWERS_ARTIFACT, rollback.REGISTRY_NAME):
        assert artifact in readme, f"run artifact {artifact} is undocumented"
    for root in sandbox.DEFAULT_JAIL_ROOTS:
        assert root in readme, f"sandbox jail root {root} is undocumented"
    assert not _missing(readme, DERIVED_PATHS), "derived runtime path missing from the README"


def test_edit_channels_are_documented(readme):
    channels = [config_edit.CHANNEL_FILE.get(kind, f"package.{kind}") for kind in
                config_edit.KINDS]
    assert not _missing(readme, channels), "edit channel missing from the README"


def test_git_digest_cache_is_documented(readme):
    default = inspect.signature(changelog.collect_digest).parameters["git_cache"].default
    assert default in readme, "the changelog git cache location is undocumented"


def test_repair_ladder_levels_are_documented(readme):
    """spec: documentation-completeness "README documents the data directories" — every
    level of the intervention ladder that a run can write must appear with the place it
    writes to, taken from the source so a renamed channel cannot stay documented by habit."""
    patch_dir = inspect.signature(config_edit.apply_user_patch).parameters["patches_dir"].default
    assert patch_dir in readme, f"the user-patch channel {patch_dir} is undocumented"
    # the per-run file name the interpreter gives a patch (cli._apply_action)
    prefix = re.search(r"name=f\"(\d+-aimerge)-\{", _source(cli))
    assert prefix, "cli no longer names applied patches after the run"
    assert f"{prefix.group(1)}-<run-id>.diff" in readme, "the patch file name is undocumented"
    # the level above it: the overlay and its registration with portage
    for path in (_const(overlay, "OVERLAY_ROOT"), _const(overlay, "REPOS_CONF")):
        assert path in readme, f"the overlay level is undocumented: {path}"
    assert "registered" in readme, "the overlay registration outcome is undocumented"
    # and the generated-prompt writer, relocated by its own variable
    assert prompts.ENV_GENERATED_DIR in readme
    assert _const(prompts, "GENERATED_DIR") in readme


def test_the_undo_channel_is_documented(readme):
    """Undoing a run has no CLI command, so the README is the interface: it must
    name the commands the option wording prints. Each string is built by the same
    helper the wording uses, so a renamed entry point fails the docs test instead
    of leaving an operator a command that no longer imports."""
    assert "no CLI undo command" in readme
    for module, fn, arg in (("aimerge.config_edit", "remove_by_run", "7d4d5285"),
                            ("aimerge.config_edit", "remove_patches_by_run", "7d4d5285"),
                            ("aimerge.overlay", "remove_package", "app-misc/foo-1.0")):
        assert config_edit.undo_command(module, fn, arg) in readme, fn
    # the overlay undo is partial, and the README says what it leaves
    assert "Manifest" in readme and "registry" in readme


def test_data_layout_states_retention_and_ownership(readme):
    """spec: documentation-completeness "README documents the data directories"."""
    section = readme.split("## Data layout", 1)
    assert len(section) == 2, "the README has no data-layout section"
    body = section[1].split("\n## ", 1)[0]
    for marker in ("Never pruned", "Deleted after a successful merge", "read-only for aimerge",
                   "consent"):
        assert marker in body, f"retention or ownership not stated: {marker!r}"


def test_credits_name_the_development_tooling(readme):
    """spec: documentation-completeness "README credits the development tooling"."""
    section = readme.split("## Development and credits", 1)
    assert len(section) == 2, "the README has no development/credits section"
    body = section[1].lower()
    assert "opencode" in body and "openspec" in body
