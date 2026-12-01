# Tasks

## 1. Undo wording that carries a command (design D1, D2; spec: repair-actions "Undo wording names
a way to undo")

- [ ] 1.1 `config_edit.undo_text(kind, *, line=None, etc_dir=..., run_id="")`: with `run_id` the
      existing sentence gains ` — as root: python3 -c "from aimerge.config_edit import
      remove_by_run; remove_by_run('<run-id>')"`; without it the text stays byte-for-byte as today
- [ ] 1.2 `config_edit.patch_undo_text(run_id, *, patches_dir="/etc/portage/patches")` naming the
      patch channel and the `remove_patches_by_run` command
- [ ] 1.3 `overlay.remove_wording(cpv, *, repo_root=OVERLAY_ROOT)` naming the `remove_package`
      command and the residue it leaves (`<cat>/files/<pv>`, `Manifest`, `<pn>-<pv>.ebuild.*`)
- [ ] 1.4 `cli._undo_wording(action, *, run_id, patches_dir)` dispatching over the action types
      `_apply_action` interprets: `package-edit`, `user-patch`, `overlay-copy`, `command` (via
      `whitelist.undo_text`), everything read-only or retrying → "nothing to undo: …"
- [ ] 1.5 Tests in `test_config_edit.py`/`test_overlay.py`: wording without a run id is unchanged;
      with one it names the entry point and the id; the patch wording names no `package.*` file; the
      overlay wording names the residue; a wording never names a file the action does not touch

## 2. The undo line in both menus (design D3, D4; spec: agent-loop-consent "Every option states its
undo")

- [ ] 2.1 `gate.Variant` gains `undo: str = ""`; `gate.render` prints `      undo: <text>` after the
      risks, only when non-empty, through the same decision-block coloring
- [ ] 2.2 `cli._incident_flow` fills it from `_undo_wording` for every offered variant
- [ ] 2.3 `consent.menu_specs(..., run_id="")` — the keyword-edit option's `undo:` detail line
      carries the command; `cli` passes `run.run_id` at the call site
- [ ] 2.4 The audit line written for an applied variant stores the same wording (no second
      formulation of the undo)
- [ ] 2.5 Tests in `test_gate.py`/`test_consent.py`/`test_cli_integration.py`: a compile incident
      with a tree patch shows `undo:` with the run id and no `package.*` file; the retry option says
      there is nothing to undo; an empty `undo` renders no line; menu text and audit line agree

## 3. The undo after the run (design D5; spec: run-reporting "Post-run digest")

- [ ] 3.1 `digest.post_run_digest` gains `  repairs applied: …` from `run.repair` and one
      `  undo: …` line per distinct channel, deduplicated by command
- [ ] 3.2 `cli` prints the `undo:` line on stderr even with `show_digest` off when a repair was
      applied and `run.protection` records neither a snapshot nor an archive
- [ ] 3.3 A run with no applied repair produces no undo line anywhere
- [ ] 3.4 Tests in `test_digest.py`/`test_cli_integration.py`: two edits of one channel print one
      command; a run of two channels prints two; the no-recovery-point case shows the line with the
      digest disabled and shows nothing else of the digest; the clean run shows no undo line

## 4. Documentation and guards (design D6)

- [ ] 4.1 README: the `package.*` undo paragraph names the command form and states that this build
      has no CLI undo command; the `package.*` and `/etc/portage/patches` rows of "Data layout"
      repeat it; the overlay row says what `remove_package` leaves behind
- [ ] 4.2 `DECISIONS.md`: entry for the decision — wording over command, entry point over shell
      pipeline, the always-on line in the no-recovery-point case
- [ ] 4.3 `LIVE_CHECKS.md`: a live check that the command pasted from the consent menu undoes a
      keyword edit and a user patch on a real host, idempotently, and leaves a human's lines and
      patches alone
- [ ] 4.4 Full sweep `pytest -q -m "not integration"` against the recorded baseline (945 passed, the
      pre-existing live `test_portage_compat` failure excluded); `openspec validate
      executable-undo-wording --strict` with zero warnings before apply and after archive
