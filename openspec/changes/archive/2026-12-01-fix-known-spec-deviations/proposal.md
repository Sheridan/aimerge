# Proposal

## Why

The documentation audit performed with the English transition of the README (change
`english-docs-and-complete-readme`) found six places where the implementation lags behind the
specifications instead of the documentation being stale. They are recorded in README "Known
deviations" and in `DECISIONS.md`, and each of them is a real defect: a question is asked in a
mode that promises not to ask, the overlay that the ladder treats as its third level is never
registered with portage, the second level of the ladder cannot be reached at all, the generated
prompt directory named by the specification stays empty, own analysis text is written to the
stdout channel reserved for emerge, and one read-only mode dies with a traceback when the LLM
endpoint is unreachable.

## What Changes

- Question-free runs (`--pretend`, `--noninteractive`, non-TTY stdin) stop reading stdin: the
  per-file etc-config confirmation is replaced by the recorded default plus an audit line, so
  `--noninteractive -a` with a `config-protect` incident no longer blocks on input. The one-shot
  `Proceed? [y/N]` that `-a` fell back to when there was no terminal to run the consent dialogue
  on is gone as well: consent that cannot be given is not consent, and only the matrix's fully
  autonomous mode proceeds (**BREAKING** for `echo y | aimerge -a …`; the scripted path is
  `--noninteractive` together with the responsibility flag).
- The first write into the aimerge overlay registers the repository in `/etc/portage/repos.conf`
  (and creates `profiles/repo_name` and `metadata/layout.conf`), so the copied ebuild is actually
  visible to portage at the intended priority.
- The `user-patch` level of the intervention ladder becomes reachable: the repair loop offers a
  source-patch variant for compile/sandbox incidents where a patch is feasible, the interpreter
  writes it through the audited patch channel, and the overlay variant is offered only when a
  user patch is not feasible. Undo of a run removes patches written by that run.
- The assembled system prompt is written to the generated-prompt directory on runs that use the
  agent, so the machine-dependent prompt the agent actually followed is inspectable; a directory
  that cannot be written is a warning, never a failure.
- The stdout contract holds in every mode: the plan-phase analysis block (triage report,
  enrichment, tier summary) goes to stderr also under `-p`/`-a`; stdout keeps only emerge stdout.
- `--changelog` reports a failed digest (unreachable endpoint, broken source) as one error line on
  stderr and exits 1 instead of escaping `LLMError` with a traceback.

No requirement is removed and no exit code changes. The only user-visible behavior changes are
listed above; each is a move towards what the specifications already promised.

## Capabilities

**New Capabilities**: none.

**Modified Capabilities**:

- `agent-loop-consent` — ADDED: question-free modes request no input at all (not only from the
  questioning tool, but from any confirmation, including the etc-config one).
- `overlay-patching` — MODIFIED: "Minimal-intervention ladder" (the offered fix level is the
  least invasive one that is actually wired, user patch before overlay copy), MODIFIED: "Overlay
  registry" (registration happens on the first overlay write).
- `config-prompts` — MODIFIED: "Prompt layout" (the generated system-dependent prompt is written
  to the generated directory; an unwritable directory degrades to a warning).
- `console-output` — ADDED: the plan-phase analysis text that aimerge writes itself is
  stderr-only in every mode, which closes the `-p`/`-a` exception to the existing stdout contract
  (that requirement's text stays as is — the new rule is additive).
- `run-reporting` — ADDED: the manual `--changelog` invocation fails soft.

## Impact

- `src/aimerge/cli.py`: `_etc_flow` (mode-aware question channel), `_apply_action` (new
  `user-patch` action kind, overlay registration on copy), `_changelog_mode` (error handling),
  plan-phase stream selection, agent entry points (writing the generated prompt).
- `src/aimerge/agent.py`: `typed_variants` gains the user-patch candidate and stops justifying an
  overlay copy while a source patch is feasible; `ladder.overlay_justified` gets a real argument.
- `src/aimerge/config_edit.py` / `src/aimerge/overlay.py`: expose the existing audited channels
  (`apply_user_patch`, `ensure_layout`) to the interpreter; run-scoped undo of written patches.
- `src/aimerge/prompts.py`: `write_generated` gains its first runtime caller.
- Tests: consent/CLI/overlay/ladder/prompts/changelog suites; the README "Known deviations"
  section and `DECISIONS.md` are updated as the six bullets close; `tests/test_docs_coverage.py`
  keeps the README honest about the paths and channels involved.
