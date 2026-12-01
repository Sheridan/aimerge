# Proposal

## Why

Every mutating option aimerge offers promises an undo, and for the `package.*` and patch channels
that promise cannot be kept by anything the operator can run. The consent menu prints
`undo: remove the run's lines (audit marker '# aimerge:') from package.accept_keywords`
(`config_edit.undo_text`), and the repair-loop menu — where the user-patch and overlay-copy levels
are chosen — prints no undo at all. The machinery exists (`config_edit.remove_by_run`,
`config_edit.remove_patches_by_run`, `overlay.remove_package`), but nothing in the interface names
it: this build has no CLI undo command, and none of the three functions has a runtime caller. The
concrete case is a `rest`-tier run: it takes no recovery point at all (the trigger is tier ≤ 4),
and after a successful merge the point of any other run is deleted — so the applied line or patch
stays, while the only stated undo is either a sentence with no command behind it or silence.

The alternative — inventing a `--undo` command — was considered and rejected for this change: it
would add a mutation surface to the CLI that no specification asks for. What is broken here is the
wording, so the wording is what gets fixed: an undo promise must be either a command the operator
can paste, or an honest statement of what is left by hand.

## What Changes

- The undo text of a `package.*` edit, of a user patch and of an overlay copy names the entry point
  that performs the undo together with this run's id, in the form
  `python3 -c "from aimerge.config_edit import remove_by_run; remove_by_run('<run-id>')"`. The
  existing sentence and the file name it carries stay unchanged in front of it — the wording gains a
  command, it does not replace the description (the file-name rule of `repair-actions` holds).
- Where no entry point exists, the wording says so and names the residue: removing an overlay copy
  through `overlay.remove_package` drops the registry entry and the ebuild, while the copied
  `files/` directory and the generated `Manifest` stay, and the text says the operator removes
  those by hand.
- Every option in the repair-loop menu shows its undo line, including "nothing to undo" for the two
  retry levels, so the menu of the agent loop reads like the consent menu (`gate.Variant` gains the
  field, `consent.menu_specs` keeps the run id and passes it down).
- The post-run digest of a run that applied repairs lists those repairs and repeats the undo command
  of every channel it touched: the moment the operator needs the undo is after the run, when the
  recovery point may already be gone.
- README and `DECISIONS.md` stop describing the undo functions as machinery that exists somewhere
  and start describing them as the documented undo path, with the command form and the note that no
  CLI command performs it.

No new own flag, no new exit code, no change to what any action writes: the same lines, the same
patches, the same registry entries. **Non-breaking** — console text changes, exit codes and file
formats do not.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `repair-actions`: the mechanically derived undo text becomes executable — it names the entry point
  that performs it and the run id, or states what no entry point can undo.
- `agent-loop-consent`: the options offered by the repair loop carry the same consequence-and-undo
  wording the consent dialogue already promises.
- `run-reporting`: the post-run digest reports the repairs that were applied and repeats the undo
  command of each channel the run wrote to.

## Impact

- `src/aimerge/config_edit.py` — `undo_text` gains the run id and the command form; a sibling
  wording helper for the patch channel and one for the overlay copy; no change to `remove_by_run`,
  `remove_patches_by_run` or `apply_*`.
- `src/aimerge/gate.py` — `Variant` gains an `undo` field, rendered as one extra menu line.
- `src/aimerge/cli.py` — fills `undo` for each action type in `_incident_flow`; `_apply_action`
  results keep their shape.
- `src/aimerge/consent.py` — `menu_specs` takes the run id and shows the command in the existing
  `undo:` detail line.
- `src/aimerge/digest.py` — the post-run digest gains the applied-repairs line and the undo commands.
- Tests: `test_config_edit.py`, `test_gate.py`, `test_consent.py`, `test_cli_integration.py`,
  `test_digest.py`; documentation: `README.md` (undo section, data layout), `DECISIONS.md`.
- Nothing outside the repository: `remove_by_run`, `remove_patches_by_run` and `remove_package` stay
  importable entry points, which is what makes the named command real.
