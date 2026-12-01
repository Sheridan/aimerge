import json

from aimerge import state
from aimerge.digest import parse_installed, post_run_digest

MERGE_OUT = """Calculating dependencies... done!
[ebuild  N     ] app-misc/foo-1.2::gentoo  USE="x"
[ebuild   U    ] dev-libs/bar-2.0::gentoo
>>> Emerging (1 of 2) app-misc/foo-1.2::gentoo
>>> Installing (1 of 2) app-misc/foo-1.2::gentoo
>>> Emerging (2 of 2) dev-libs/bar-2.0::gentoo
>>> Completed (2 of 2) dev-libs/bar-2.0::gentoo
"""


def test_parse_installed():
    assert parse_installed(MERGE_OUT) == ["app-misc/foo-1.2::gentoo", "dev-libs/bar-2.0::gentoo"]


COLORED_MERGE = (
    "\x1b[1;32m[ebuild   N    ]\x1b[0m app-misc/foo-1.2::gentoo  USE=\"x\"\n"
    ">>> Emerging (1 of 1) \x1b[33mapp-misc/foo-1.2::gentoo\x1b[0m\n"
)


def test_parse_installed_survives_ansi():
    assert parse_installed(COLORED_MERGE) == ["app-misc/foo-1.2::gentoo"]


# live-host shapes (fix-queued-plan-parsing): status flags in the ebuild bracket
# used to drop whole lines — the post-run digest lost those packages
MASKED_STATUS_OUT = """Calculating dependencies... done!
[ebuild     U ~] dev-libs/jemalloc-5.4.0-r2::gentoo [5.3.0::gentoo] USE="stats" 0 KiB
\x1b[1;32m[ebuild  N    *]\x1b[0m app-misc/yazi-26.9.1::gentoo 2 KiB
[ebuild     R ~] app-editors/neovim-0.11.2::gentoo [0.11.1::gentoo] 0 KiB
[blocks B      ] <app-misc/yazi-data-25 ("<app-misc/yazi-data-25 is blocking...")
"""


def test_parse_installed_counts_masked_status_flags():
    assert parse_installed(MASKED_STATUS_OUT) == [
        "dev-libs/jemalloc-5.4.0-r2::gentoo",
        "app-misc/yazi-26.9.1::gentoo",
        "app-editors/neovim-0.11.2::gentoo",
    ]


def test_post_run_digest_on_colored_output_lists_packages():
    from aimerge.flags import Mode
    run = state.new_run(["world"], Mode())
    text = post_run_digest(run, COLORED_MERGE)
    assert "app-misc/foo-1.2" in text and "nothing" not in text


def test_post_run_digest_content():
    from aimerge.flags import Mode
    run = state.new_run(["world"], Mode())
    run.incident = {"class": "compile"}
    run.agent_proposal = "add =dev-libs/bar-2.0 to keywords\nmore text"
    run.protection = {"snapshot": "snap", "archive": None, "failed": False}
    text = post_run_digest(run, MERGE_OUT)
    assert "app-misc/foo-1.2" in text and "dev-libs/bar-2.0" in text
    assert "agent proposed: add =dev-libs/bar-2.0" in text
    assert "recovery point created" in text
    assert "incident compile" in text


# --- the applied repairs and their undo (spec: run-reporting "Post-run digest") ---


def _run_with_repairs(*entries):
    from aimerge.flags import Mode
    run = state.new_run(["app-misc/foo"], Mode())
    run.repair = [dict(e, attempt=i + 1) for i, e in enumerate(entries)]
    return run


def test_the_digest_lists_repairs_and_repeats_their_undo_once():
    edit = "remove the run's lines … remove_by_run('run7')"
    patch = "remove the patches this run wrote … remove_patches_by_run('run7')"
    run = _run_with_repairs(
        {"variant": "package-unmask", "undo": edit},
        {"variant": "package-unmask", "undo": edit},      # same channel, same command
        {"variant": "user-patch-fix", "undo": patch},
        {"variant": "retry", "rejected": True},           # refused: nothing was applied
    )
    text = post_run_digest(run, MERGE_OUT)
    assert "repairs applied: package-unmask, package-unmask, user-patch-fix" in text
    assert text.count(f"undo: {edit}") == 1
    assert text.count(f"undo: {patch}") == 1
    assert "retry" not in text.split("repairs applied")[1].split("undo:")[0]


def test_a_run_without_repairs_names_no_undo():
    run = _run_with_repairs()
    assert "repairs applied" not in post_run_digest(run, MERGE_OUT)
    assert "undo:" not in post_run_digest(run, MERGE_OUT)
