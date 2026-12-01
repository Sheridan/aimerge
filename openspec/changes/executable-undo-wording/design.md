# Design

## Context

Three entry points undo what a run wrote and none of them is reachable from the interface:
`config_edit.remove_by_run` (marked `package.*` lines), `config_edit.remove_patches_by_run`
(patch files with the run's audit header) and `overlay.remove_package` (registry entry plus the
copied ebuild). The wording that promises the undo is generated in two unrelated places:
`config_edit.undo_text` renders the `package.*` sentence, `whitelist.undo_text` renders a real
command for the command family (`emerge --noreplace <atom>`, restore the world copy), and the
repair-loop menu of `cli._incident_flow` renders no undo at all. `consent.menu_specs` builds its
detail lines without knowing the run id, which is the only piece of data a per-run undo needs.

Constraints the design has to respect:

- `repair-actions` requires the file name in the undo wording to be the one portage reads, taken
  from `channel_file`/`destination_label` — a command must be appended to that wording, not put in
  place of it.
- `remove_by_run` and `remove_patches_by_run` walk the real layouts (directory channels included)
  and are idempotent, which a hand-written `grep`/`sed` in the wording would not be.
- Both modules import only the standard library and `aimerge.ui` — verified by importing them in an
  interpreter without portage. That is what makes "run this python" a command an operator can
  actually paste on a host where the ebuild installed the package.
- The digest is a config-gated, stderr-only decoration of a finished run; the specs of
  `run-reporting` keep it that way.

## Goals / Non-Goals

**Goals:**

- An undo promise an operator can act on: a paste-able command, or an explicit statement of the
  residue they remove by hand.
- The same wording in the menu, in the audit line and in the post-run report — one derivation per
  action type, so the three cannot drift.
- The undo is visible at the moment it becomes necessary: after the run, including when the digest
  is off and no recovery point was ever created.

**Non-Goals:**

- No own flag, no `--undo`/`--revert` command, no new exit code: this change adds no mutation
  surface to the CLI. A CLI undo channel would need its own proposal, gate and audit rules.
- No change to what any action writes, to file formats, or to the three entry points themselves.
- No automatic review channel for `package.*` lines (`get_package_edit_lines` stays a library
  function; it promises nothing to the operator today, so it lies to nobody).
- No localisation of the command text: it is a shell fragment, English at any `language` setting,
  like every other console line.

## Decisions

### D1 — the command form is the library entry point, not a shell pipeline

`python3 -c "from aimerge.config_edit import remove_by_run; remove_by_run('<run-id>')"` (and the
matching `remove_patches_by_run` / `overlay.remove_package` forms), prefixed with `as root:` where
the target lives under `/etc`. Alternatives considered:

- **A shell pipeline** (`sed -i '/# aimerge: .*<run-id>/d' <file>`) — rejected: it re-implements
  the marker rules badly (it cannot walk a directory channel, it rewrites file ownership and
  permissions, it drops the "only this run's lines, never the file itself" rule) and it would
  promise something the tested code does differently.
- **A new CLI command** — rejected as out of scope (see Non-Goals): it is a new mutation surface
  with consent, audit and autonomy questions of its own, none of which this change answers.
- **Saying only "remove the run's lines"** — rejected: that is the current state, and it is the
  sentence the operator cannot execute.

The command is chosen because it *is* the tested behaviour: the operator runs the same code the
tests run, on the same interpreter that installed the package, and repeating it is a no-op.

### D2 — wording keeps its shape, the command is appended, and it stays optional

`config_edit.undo_text(kind, *, line=None, etc_dir=..., run_id="")`: without `run_id` the text is
byte-for-byte what it is today (the existing `endswith("package.license")` style assertions and the
audit-wording tests keep their meaning); with `run_id` the sentence gains
` — as root: python3 -c "…"`. Two siblings live next to their entry points, so a channel's wording
cannot be invented by a caller: `config_edit.patch_undo_text(run_id, patches_dir=...)` and
`overlay.remove_wording(cpv, repo_root=...)`. The latter names what stays behind — `remove_package`
deletes the registry entry and the copied ebuild, while `<cat>/files/<pv>`, the `Manifest` and the
`<pn>-<pv>.ebuild.*` extras of `add_package` remain — because an honest wording that names only
part of the residue is a smaller lie than a command, but still a lie.

### D3 — the interpreter of actions owns the wording

A single `cli._undo_wording(action, *, run_id, patches_dir)` maps every action type the loop can
execute to its undo wording: `package-edit` → `config_edit.undo_text(kind, line=first line, …,
run_id=…)`, `user-patch` → `patch_undo_text`, `overlay-copy` → `overlay.remove_wording`, `command`
→ `whitelist.undo_text(name, slots)`, `retry`/`env-retry`/read-only → "nothing to undo: <what it
did>". It sits next to `_apply_action`, which already interprets the same types, so a new action
type that forgets its undo wording is visible in one file. `consent.menu_specs` gains a `run_id`
parameter and calls `config_edit.undo_text` directly — it builds only keyword edits, and the
`undo:` detail line it already prints gains the command.

### D4 — the repair menu shows an `undo:` line per option

`gate.Variant` gains `undo: str = ""`, rendered as one more indented body line
(`      undo: <text>`) after pros/cons/risks, only when non-empty. The default keeps every existing
variant and every existing menu-rendering test unchanged; the `agent-loop-consent` scenario pins
that the line does not displace the tier and consequence information. The consent dialogue keeps its
own `detail` mechanism rather than adopting the field: its lines already exist and are asserted by
`test_consent.py`.

### D5 — the post-run digest repeats the wording, with one always-on exception

`digest.post_run_digest` gains a `  repairs applied: <variant>, <variant>` line and one
`  undo: <wording>` line per distinct channel among `run.repair` (deduplicated: three keyword
edits of one run print one command). Because the digest is gated by `show_digest`, `cli` prints the
same `undo:` line on stderr when the run applied a repair and `run.protection` records neither a
snapshot nor an archive — the `rest`-tier case where the point was never created, and the only
situation where the operator has no other net. When a recovery point existed, the digest line is
enough: `--rollback` is the undo the operator was already told about.

### D6 — documentation states the situation plainly

README's undo section stops presenting `remove_by_run` as machinery and starts presenting it as the
documented undo path with its command form, says in the same paragraph that this build has no CLI
undo command, and repeats the command in the `package.*` and patch rows of "Data layout".
`DECISIONS.md` records why the wording was chosen over a command. No new flag, key, path or exit
code appears, so `test_docs_coverage.py` needs no new constant — its guards keep their meaning
because the wording helpers are still the single source of the file names.

## Risks / Trade-offs

- **The command runs library code as root outside any consent dialogue.** It is deliberately the
  narrowest of the three: each function only touches files marked with the run id it is given, is
  idempotent, and never removes the file or the directory itself. A wrong run id removes nothing,
  which is the safe direction of failure.
- **A long menu line.** The undo wording with its command is around 180 characters; the consent
  dialogue already prints comparable `edit:`/`undo:` pairs, and the line is information the operator
  asked for by being offered a mutation.
- **Two sources of undo wording could drift again.** Mitigated by D3: both menus and the digest call
  the same helpers, and tests assert that the text in the menu is the text the audit recorded.
- **`show_digest: false` prints one extra line.** Bounded by D5 to the no-recovery-point case, where
  silence would leave the operator with no undo at all.
- **The no-undo wording is `no file is changed`.** The design sketched
  "nothing to undo: …"; rendered through the menu's `undo: ` prefix that reads
  "undo: nothing to undo: …", so the wording states the fact instead of restating the
  label. The spec's requirement — the option says there is nothing to undo — is what the
  line delivers.
- **The wording is stored on the run.** `run.repair` entries gained an `undo` key, which
  is how the digest and the always-on line get their text without re-deriving it from a
  variant that no longer exists; two tests that asserted the exact shape of a repair
  entry were updated with it.
- **Wording without `run_id` stays command-less.** That is intentional: the callers that genuinely do
  not know a run (library use, wording tables) must not print a command with a placeholder id.
