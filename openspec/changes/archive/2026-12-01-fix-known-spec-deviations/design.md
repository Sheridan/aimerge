# Design

## Context

The six gaps are recorded in README "Known deviations" and in `DECISIONS.md`. What the code
looks like today at each of them:

- **etc-config question.** `cli._etc_flow` (`cli.py:691`) asks per file with
  `input_fn(ui.prompt("Apply LLM decision [Y/n/c=override action[:file]]? "))` (`cli.py:742`)
  and has no notion of the run's mode. The run computed one long before: `interactive = not
  pretend and not mode.noninteractive and _stdin_is_tty()` (`cli.py:923`). Call sites are the
  plan-phase `needs updating` entry (`cli.py:1208`) and the post-incident flow (`cli.py:1379`,
  `cli.py:1381`); with `--noninteractive -a` on a terminal, `input()` waits.
- **Overlay registration.** `overlay.ensure_layout` (`overlay.py:27-53`) creates
  `profiles/repo_name`, `metadata/layout.conf` and `<name>.conf` inside the repos-conf directory,
  skipping a file that already exists; `overlay.add_package` (`overlay.py:91`) copies the ebuild
  and registers the entry in the overlay's own registry, and never calls it. Constants:
  `OVERLAY_ROOT = /var/lib/aimerge/overlay`, `REPOS_CONF = /etc/portage/repos.conf`,
  `REPO_NAME = aimerge`, priority 99, `masters = gentoo`.
- **User-patch level.** `ladder.LEVELS` already ranks `package-edit` → `user-patch` →
  `overlay`, and `ladder.overlay_justified(class, user_patch_feasible)` implements "the overlay
  only when a patch cannot do it" — but `agent.typed_variants` calls it with the literal `False`
  (`agent.py:441`), so a compile/sandbox incident always offers `overlay-copy` and nothing else.
  `config_edit.apply_user_patch` (`config_edit.py:210`) writes
  `<patches>/<cat>/<pn>/<name>.diff` behind the standard `# aimerge: <date> <journal-id> …`
  header and is called from tests only. `_apply_action` (`cli.py:365-434`) knows `retry`,
  `env-retry`, `command`, `etc-update`, `package-edit`, `overlay-copy`. Undo of a run covers
  `package.*` through `config_edit.remove_by_run` (`config_edit.py:167`); nothing undoes patches.
- **Generated prompts.** `prompts.write_generated` (`prompts.py:123`) is dead code; the agent
  assembles the prompt it sends at `agent.py:624`. The rules side already has a relocation
  env var (`prompts.ENV_RULES_DIR = AIMERGE_PROMPTS_DIR`), the generated side has none.
- **Plan-phase stream.** `plan_stream = sys.stdout if (pretend or ask) else sys.stderr`
  (`cli.py:936-938`), with a comment claiming run-reporting normalizes the exception. The
  console-output requirement says aimerge stdout holds only emerge stdout.
- **`--changelog`.** `_changelog_mode` (`cli.py:816-831`) builds the client and calls
  `changelog.collect_digest` unguarded: `LLMError` from an unreachable endpoint escapes to
  `main`, which prints a traceback.

Constraints that shape the fixes: `_apply_action` is the whitelist interpreter and its contract
is that model output is never executed; `gate.audit` returns `False` when the line could not be
written and `--noninteractive` fails closed on that; the ebuild runs the unit suite at build
time, so every behaviour below needs a unit test, not a live host; `pkg_postinst` must not write
to `/etc` (gentoo-packaging).

## Goals / Non-Goals

**Goals:**

- Close all six gaps without inventing new user-facing concepts: existing channels
  (`gate`, `config_edit`, `overlay.ensure_layout`, `prompts.write_generated`) get their runtime
  callers.
- Keep every mutation behind the same consent and audit machinery that already guards the other
  action kinds, and keep the interpreter free of model-authored content.
- Keep stdout a machine channel: only emerge's own bytes.

**Non-Goals:**

- No new configuration keys, no new exit codes, no change to the automatic post-run changelog
  digest, no reworking of the ladder's level ranking, no attempt to auto-generate source patches.
- No migration of overlays created before this change beyond making the next write register them.

## Decisions

### D1 — the etc-config question goes through the autonomy matrix

`_etc_flow` gains an `interactive: bool = True` parameter, fed from the run's `interactive` flag
and from `not mode.noninteractive` for the plan-phase entry. Interactive behaviour is unchanged,
including override parsing and the EOF → keep-current rule. Question-free behaviour: build
`gate.Variant(key="etc-config", kind="etc-config", tiers=<tier of the affected package, or ()>)`
and consult `gate.autonomy_decision(mode_dict, variant)`; `AUTO` applies the LLM decision
unasked, `ASK`/`DENY` keep the current file, and either way one `gate.audit` line is appended
(`variant`, `path`, model action, verdict, reason) plus a stderr line saying that no question was
asked and what happened instead. Reusing the matrix means an unattended etc-config write happens
only under `--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences`, which
is the rule rollbacks already follow; `audit()` returning `False` under `--noninteractive` degrades
to keep-current (fail-closed), never to an unrecorded write.

Rejected: always keep-current silently (the LLM call is wasted and `--responsibility` runs would
never act on a decision they already paid for); always apply (an unattended mutation of `/etc`
that bypasses the matrix).

**D1b — the one-shot `Proceed?` of `-a` goes with it.** Applying D1 surfaced a second stdin read
in the same mode: `-a` with no terminal to run the consent dialogue on fell back to
`Proceed? (queue …) [y/N]` read from stdin (`cli.py:1344-1352`), which `consent-dialogue`
"Non-interactive without a dialogue" already forbids ("a run with `--noninteractive` (or a
non-TTY) … no questions are asked") while README and `cli-compat`/`run-reporting` scenarios
described it as the scripted way to consent. Consent that cannot be given is not consent: the
fallback is removed, such a run declines without touching stdin and stderr names both the reason
and the flags a scripted run needs. The decline is exactly what the read produced on a closed
stdin, and it happens under the responsibility flag too — the legacy question blocked that run
all the same, so no mutation permission widens here. This is the one **BREAKING** behavior of the
change: `echo y | aimerge -a cat/pkg` no longer installs anything (the exit code stays 0, the code
of a declined `Proceed?`), and the scripted path is `--noninteractive` together with the
responsibility flag.

### D2 — registration belongs to the write, not to the package

`overlay.add_package` gains `repos_conf_dir: str | Path | None = None` and calls
`ensure_layout(repo_root, repos_conf_dir)` before copying. Idempotency comes from
`ensure_layout` skipping an existing `<name>.conf`, so a second copy and an operator-written file
are both left alone. The library default is `None` — a function that writes into a temporary
overlay must not touch `/etc` on the side — so the switch is made at the one runtime caller:
`cli._apply_action` defaults `overlay_repos_conf` to `overlay.REPOS_CONF` and a test or a prefix
install passes `None`. When writing the
registration fails (`OSError`), the copy still proceeds, stderr warns that portage cannot see the
overlay and names the file, and the registry entry records `"registered": false`. Registration is
done at runtime only: the ebuild never touches `/etc`.

Ordering matters — `ensure_layout` writes `profiles/repo_name` and `metadata/layout.conf` first,
so the repository is valid (empty, but valid) for portage before any ebuild lands in it.

### D3 — the user-patch level applies a patch that is already on disk

New action kind `{"type": "user-patch", "cpv", "patch_path", "reason"}` in `_apply_action`: the
patch file is resolved with a containment check (its `realpath` must be inside
`PORTDIR/<cat>/<pn>/files/`), then handed to `config_edit.apply_user_patch(cat, pn, text,
name=f"20-aimerge-{run_id}", journal_id=run.run_id, patches_dir=...)`. The candidate is named,
never authored: the diff bytes come from the tree, so the interpreter still executes no model
content (`repair-actions`). A refusal (unwritable `/etc/portage/patches`, path outside the
package's directory) reports like a `package-edit` refusal — one stderr line, `status: rejected`,
`retry_cycle` — and never a traceback.

Feasibility is what `overlay_justified` was written for: `ladder.user_patch_feasible(portage_tree,
cat, pn)` is true when the package's `files/` directory carries at least one `*.patch`/`*.diff`.
`typed_variants` computes it once per incident and passes the result to `overlay_justified(klass,
feasible)`, offering the patch candidate when feasible and the overlay candidate only when it is
not — the level ranking in `ladder.LEVELS` is unchanged.

Undo: `config_edit.remove_patches_by_run(run_id, patches_dir=...)` deletes patch files whose audit
header names the run — the file-level mirror of `remove_by_run`, with the same reach (only files
carrying this run's marker, idempotent, directories left alone) and the same status: a library
channel of the undo machinery, because this build has no CLI undo command and `remove_by_run`
itself has no runtime caller. Embedding the run id in the file name makes the write attributable
and idempotent per run.

Rejected: applying a model-authored diff (that is executing model output, which the whitelist
exists to prevent); a generic "run this command with this content" action (a second execution
channel next to `whitelist.execute`).

### D4 — the generated prompt is written once per process, best effort

`IncidentAgent` calls `prompts.write_generated(prompt)` right after it first assembles the system
prompt, guarded so that `OSError` becomes one `ui.warn` line for the whole run. The fixed file
name `system.json` is kept, so a run replaces the previous prompt instead of accumulating files,
and writing once per process (not per request) keeps a tool loop from rewriting it. A new
`prompts.ENV_GENERATED_DIR = "AIMERGE_GENERATED_PROMPTS_DIR"` relocates the directory in tests and
prefix installs, mirroring `AIMERGE_PROMPTS_DIR`.

### D5 — one stream for the plan phase

`plan_stream` becomes `sys.stderr` unconditionally. `run_emerge_capturing` still forwards the
child's stdout to stdout in every mode, so `aimerge -p` keeps its parseable merge plan on stdout;
only the block aimerge writes itself (triage report, enrichment, tier summary) moves. The comment
that blames run-reporting for the exception is replaced by an anchor to the new console-output
requirement.

### D6 — `--changelog` reports and exits

Everything after the config load in `_changelog_mode` is wrapped: `(LLMError, OSError, ValueError)`
produce one `ui.err("changelog failed: …")` line on stderr and exit code 1; success keeps the
painted stdout block and exit 0. The asymmetry with the automatic digest (which keeps swallowing)
is exactly what the new run-reporting requirement states.

### D7 — documentation moves with the code in the same change

The six bullets leave README "Known deviations" (the section goes away with the last one),
"Output streams" loses its `-p`/`-a` exception, "Data layout" names the writers that now exist
(`/etc/portage/repos.conf/aimerge.conf`, `/etc/portage/patches/<cat>/<pn>`,
`/var/lib/aimerge/prompts/system.json`) and the new env var, the `--changelog` exit-code row gains
the failure code, and `DECISIONS.md` records each decision above. `tests/test_docs_coverage.py`
grows the corresponding entries so the README cannot drift from the new channels silently.

## Risks / Trade-offs

- The stream change is the only user-visible regression risk: an operator who parsed the plan
  block out of stdout in `-p` must read stderr now. The proposal declares it, and the tests and
  `LIVE_CHECKS.md` expectations that read stdout are repointed in the same change.
- Registering the overlay makes `/var/lib/aimerge/overlay` a repository portage reads on every
  resolve. The cost is bounded and deliberate: an empty registered repository is valid, and the
  alternative (a copied ebuild that nothing can see) is the defect being fixed.
- If an operator's `repos.conf` already declares a repo named `aimerge` pointing elsewhere, the
  registration is skipped and the overlay stays invisible until they fix the file — hence the
  warning, the `registered: false` marker and the named path.
- `user-patch` feasibility depends on the tree carrying a patch, so most compile failures still
  land on the overlay level: the change widens the ladder rather than rerouting traffic. A patch
  that exists but does not fix the build costs one repair round, which the repair-cycle cap
  (`ladder`/`retry_cycle`) bounds.
- D1 makes `--noninteractive -a` stricter than its current behaviour of blocking: the LLM decision
  is now usually denied. That is the same visible outcome as today's EOF path (file unchanged),
  plus an audit line and an explanation.
- **BREAKING (D1b):** `echo y | aimerge -a cat/pkg` used to consent through the pipe and install;
  it now declines. The migration is `--noninteractive` with the responsibility flag, which the
  stderr line states, and README's consent section, its flag table and its exit-code table gain
  the new wording in group 7.

## Migration

Nothing is migrated on disk: paths and file formats are the existing ones. An overlay copied
before this change has no `repos.conf` entry, and the next overlay write creates it; an operator
who wants it sooner can write the file themselves — its exact content is what
`overlay.repos_conf_entry()` produces. Rollback of a run created before this change simply finds
no patch files to remove.
