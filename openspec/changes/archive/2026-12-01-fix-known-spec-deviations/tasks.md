# Tasks

## 1. No input in question-free modes (design D1, spec: agent-loop-consent "Question-free modes
request no input")

- [x] 1.1 `cli._etc_flow(..., interactive: bool = True)`: the per-file question runs only when
      `interactive`; both call sites (`cli.py:1208` plan phase, `cli.py:1379` post-incident) pass
      the value derived from `interactive`/`mode.noninteractive`
- [x] 1.2 Question-free branch: `gate.Variant(key="etc-config", kind="etc-config", tiers=…)` ->
      `gate.autonomy_decision`, `AUTO` applies the LLM decision, `ASK`/`DENY` keep the current
      file; stderr states that no question was asked, the file and the action taken
- [x] 1.3 Audit line in both branches through `gate.audit`; unwritable audit under
      `--noninteractive` degrades to keep-current (fail-closed), never to an unrecorded write
- [x] 1.4 Tests: `--noninteractive -a` with a `config-protect` incident never reads stdin
      (`input_fn` that raises when called), responsibility mode applies, plain noninteractive
      keeps the file, interactive path and its EOF/override rules unchanged
- [x] 1.5 Guard test: no `input(`/`input_fn` call reachable from a question-free run — a
      stdin-reading probe installed for the whole `-p`/`--noninteractive` CLI test set
- [x] 1.6 Drop the one-shot `Proceed?` of `-a` without a terminal (design D1b, BREAKING): decline
      without reading stdin with the exit code the EOF answer gave (0), explain on stderr and name
      the flags a scripted run needs, keep the decline under the responsibility flag too so no
      mutation permission widens; update the tests that drove the fallback through an injected
      reply — they mean an interactive operator, so they fake the terminal instead

## 2. Overlay registration on first write (design D2, spec: overlay-patching "Overlay registry")

- [x] 2.1 `overlay.add_package(..., repos_conf_dir: str | Path | None = REPOS_CONF)` calls
      `ensure_layout(repo_root, repos_conf_dir)` before copying; `None` skips it
- [x] 2.2 Registration failure (`OSError`) is one stderr warning naming the file plus
      `"registered": false` in the registry entry; the copy still happens
- [x] 2.3 `cli._apply_action` passes the real `REPOS_CONF` in production and the sandboxed
      directory in tests; the ebuild's `pkg_postinst` still writes nothing under `/etc`
- [x] 2.4 Tests: first copy creates `profiles/repo_name`, `metadata/layout.conf` and
      `repos.conf/aimerge.conf` with the overlay location and priority above the main tree; a
      second copy adds no duplicate entry; a pre-existing operator file is untouched; unwritable
      repos-conf warns and marks the entry

## 3. User-patch level of the ladder (design D3, spec: overlay-patching "Minimal-intervention
ladder")

- [x] 3.1 `ladder.user_patch_feasible(portage_tree, cat, pn)` — true when the package's `files/`
      directory carries a `*.patch`/`*.diff`
- [x] 3.2 `agent.typed_variants`: compute feasibility once, pass it to `overlay_justified`
      instead of the literal `False`; emit the `user-patch` candidate when feasible, the
      `overlay-copy` candidate only when it is not
- [x] 3.3 `cli._apply_action` handles `{"type": "user-patch", "cpv", "patch_path", "reason"}`:
      containment check against `PORTDIR/<cat>/<pn>/files/`, then
      `config_edit.apply_user_patch(..., name=f"20-aimerge-{run_id}", journal_id=run.run_id)`
- [x] 3.4 Refusal path like `package-edit`: one stderr line, `{"status": "rejected", …}` with
      `retry_cycle`, no traceback; nothing partially written
- [x] 3.5 `config_edit.remove_patches_by_run(run_id, patches_dir=...)` deletes the patch files
      whose audit header names the run — the mirror of `remove_by_run`, and like it a library
      channel: this build has no CLI undo command and `remove_by_run` has no runtime caller, so
      there is no rollback call site to wire it into (found while implementing; design D3 notes
      it, README group 7 documents both)
- [x] 3.6 Tests: consent menu for a compile incident with a tree patch offers the patch and no
      overlay copy; without a patch the overlay is offered; applied patch lands at
      `/etc/portage/patches/<cat>/<pn>/20-aimerge-<run>.diff` with the audit header; a patch path
      outside the package's `files/` is refused; `--rollback` removes the patch and is idempotent
- [x] 3.7 Traceability anchors for the touched requirements are updated in the same files

## 4. Generated prompt writer (design D4, spec: config-prompts "Prompt layout")

- [x] 4.1 `prompts.ENV_GENERATED_DIR = "AIMERGE_GENERATED_PROMPTS_DIR"` resolved in
      `prompts.write_generated`'s default directory selection
- [x] 4.2 `agent.IncidentAgent` writes the assembled system prompt once per process through
      `prompts.write_generated`; `OSError` becomes one `ui.warn` line, the run continues with the
      same prompt and an unchanged exit code
- [x] 4.3 Tests: the file exists after a run that consulted the model and matches the prompt that
      was sent; a second run replaces it (one file per directory); a read-only directory warns once
      and does not fail the run

## 5. Plan-phase block on stderr in every mode (design D5, spec: console-output "Own analysis text
is stderr-only")

- [x] 5.1 `plan_stream` is `sys.stderr` unconditionally (`cli.py:936-938`); the emerge child's
      stdout forwarding is untouched, so `-p` keeps the merge plan on stdout
- [x] 5.2 Replace the comment that blames run-reporting with an anchor to the new requirement;
      check the repair-loop and plan-queue call sites (`cli.py:969`, `cli.py:1219`) for the same
      assumption
- [x] 5.3 Repoint the CLI tests and `LIVE_CHECKS.md` expectations that read the triage report,
      enrichment or tier summary from stdout, and add a test that stdout under `-p` and under `-a`
      contains only emerge stdout lines

## 6. `--changelog` fails soft (design D6, spec: run-reporting "Manual changelog invocation fails
soft")

- [x] 6.1 Wrap the body of `_changelog_mode` after the config load: `(LLMError, OSError,
      ValueError)` -> one `ui.err("changelog failed: …")` on stderr, return 1; no traceback
- [x] 6.2 Success path unchanged (painted digest on stdout, exit 0); the automatic post-run digest
      keeps swallowing errors as warnings
- [x] 6.3 Tests: an endpoint that raises yields the single error line and exit 1; a usable local
      source still exits 0; the post-run digest path still only warns

## 7. Documentation and guards (design D7)

- [x] 7.1 README: delete the closed bullets from "Known deviations" (the section itself once the
      last one closes), fix "Output streams" for `-p`/`-a`, document the repos-conf registration,
      the patch channel and the generated-prompt writer in "Data layout", add
      `AIMERGE_GENERATED_PROMPTS_DIR`, correct the `--changelog` exit-code row, and rewrite the
      consent sections for D1b: no `Proceed?` on a pipe, the scripted path is `--noninteractive`
      with the responsibility flag, exit-code table wording for a declined merge
- [x] 7.2 `DECISIONS.md`: one entry per closed deviation with the decision taken (gate-not-question,
      register-on-write, tree-only patches, best-effort prompt write, stderr-only analysis,
      soft-failing `--changelog`)
- [x] 7.3 Extend `tests/test_docs_coverage.py` with the new channels and env var; keep
      `tests/test_docs_language.py` green (anchors added in 3.7 resolve)
- [x] 7.4 Full sweep `pytest -q -m "not integration"` against the recorded baseline (907 passed,
      the pre-existing live `test_portage_compat` failure excluded); `openspec validate
      fix-known-spec-deviations --strict` before apply and after archive
