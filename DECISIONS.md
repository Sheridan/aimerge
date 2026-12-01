# DECISIONS

A log of decisions taken in autonomous development sessions for aimerge.
Format: date — decision — context. All entries are written in English; the OpenSpec change
records archived under `openspec/changes/archive/` predate this transition and keep the
language they were written in.

## 2026-11-23

- **Autonomy mode**: work through `openspec/changes/aimerge-foundation/tasks.md` in groups 1→14; commit after every green group (agreed with the user); `[x]` in tasks.md only after the task's check has actually passed.
- **Questions without blocking**: the `question` tool is forbidden while the user is away; anything needing a human decision goes into `OPEN_QUESTIONS.md`, work continues on the safe default.
- **System boundary**: mutations are allowed only inside the project repository, `/tmp`, `/var/db/repos/aimerge-test`, `/etc/portage/repos.conf/aimerge*`. Forbidden to ourselves: live emerge (except `-p/--info/--version`), ebuild merge, etc-update, systemctl, snapshot mutations. `sudo` is available (NOPASSWD verified) — used only for chown and preparing overlay test paths.
- **Test LLM**: the local strata endpoint only, `http://127.0.0.1:8080/v1` (model qwen3.8-flash-next-unsloth-ud-q5_k_xl; tool-calling and reasoning verified with live requests; 204k context).
- **Python environment**: system Python 3.14.7 with portage importable from the system; the `.venv` virtualenv is created with `--system-site-packages` so it sees `portage` and the system `pytest`; runtime dependencies of the project are stdlib only (the HTTP client is urllib).
- **Project version**: `3.0.82` (portage major.minor.build); compatibility is on major.minor, checked at runtime, and a mismatch prints a message and exits non-zero.
- **Package layout**: `src/aimerge/`, tests in `tests/`, pytest `pythonpath=["src"]`.

## 2026-11-30

- **BREAKING for the question-free run**: `-uDN @world` with `--noninteractive` and without the
  full-responsibility flag now refuses with exit code `7`, because the tier of a package set is
  the strictest tier in it and the world set always contains something stricter than `rest`.
  This is not a regression but a consequence of set tiers (spec `agent-loop-consent`); the
  operator needs either an interactive run or
  `--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences`.
  Recorded here because the change is visible and slips through silently.
- **Hierarchy of tier sources**: operator declaration → built-in hints → cache → deterministic
  rule → model → conservative fallback. A declaration, an operator-named tier and a conservative
  tier are never written to the cache: the first because the operator's word lives in
  `/etc/portage/aimerge/tiers`, the second because it is a single session's decision, the third
  because the next run must reach the package again.
- **The rule reads the host, not the endpoint**: the "no client" branch may not stand before the
  rule. A live host without an endpoint lost 183 packages that the rule closed on its own (found
  by check 2.7, not by a test).
- **The heuristic layer only relaxes**, and stays silent on any unverified signal; graphical
  login traces (`/etc/lightdm/`, `xsessions`, `wayland-sessions`, `xgreeters`) are a service
  trace: a greeter is not a daemon, but login happens through it.
- **A package's route is decided before the first model call**, so the traversal order (one
  thread or several) does not change tiers; cache writes are serialized by a separate lock.
- **The classification ceiling does not decide for the operator**: interactively a question with a
  preliminary summary is asked at the bound, in a question-free run a conservative tier is applied
  silently. The defaults `tier_max_calls: 90` / `tier_max_seconds: 600` were kept from live runs:
  on a cold cache the time bound triggers first, and that is exactly where the question is needed.
- **A tier justification is a run artifact, not a paraphrase of a counter**: classification
  answers are collected into one `runs/<run_id>/tier-answers.json` (the same directory as
  `plan-output.txt`, written once), and that document is the only channel through which the
  classifier's words reach the shared context: the consent adviser, the failure analysis (path
  plus a slice of the strict tiers) and the digests read it rather than the request history. The
  classifier is isolated as an invariant with a test of its own: neither the request, nor the
  reasoning, nor the raw answer leaves into the aggregate, the dialogue or the tool loop.
- **An aggregate row says who answered**: `source` is the method of this run
  (`hint`/`declared`/`cache`/`heuristic`/`llm`/`operator`/`fallback`), while `obtained` is the
  origin of the cache record. Without `obtained` a previous run's rule would be read out to the
  operator as a model's opinion; the `deterministic` field and the absence of `answer` make that
  machine-readable.
- **Truncating the aggregate cuts the `rest` tail whole** (the document is sorted from the strictest
  tier), with `dropped` and the banner `[capped; full text: …]` — modelled on the severity slice of
  a degraded plan. Its own budget (`8 KB`) was taken instead of `consent.HISTORY_BUDGET` so that
  justifications cannot push the plan itself out of the round.

## 2026-12-01

- **Documentation language is English**: `README.md`, `DECISIONS.md`, `LIVE_CHECKS.md`, every
  specification under `openspec/specs/` and all code comments and docstrings are English. The
  rule for future artifacts is pinned in the `context` section of `openspec/config.yaml`.
  Archived changes are left in their original language as a historical record, and `metadata.xml`
  keeps the author name as spelled.
- **The bilingual runtime layer is transitional** (kept while the documentation moved to English):
  localized output lives in `plan.BUDGET_PROMPTS`, `plan.RETRY_NOTES` and `tiers.TIER_LABELS`,
  and the ability to understand Russian replies lives in `plan._CONTINUE_WORDS`,
  `plan._STOP_WORDS`, `tiers._LABEL_STEMS`, `tiers._NUMBER_WORDS` with its regexes, and
  `consent.ANSWER_TRIGGERS`. The intended end state is a language-independent layer: code works
  with stable keys (`continue`, `stop`, `boot`, `network`, …) and a single locale resource maps
  keys to display strings and to recognized reply forms per language, so adding or removing a
  language touches no logic and no test. Until then every scan for non-English text in this
  repository exempts exactly those string literals — service console lines are English at any
  `language` setting, and only LLM-authored text follows the configured language.
- **The English transition audited what the README claims, not only its language**, and found
  six places where the implementation lags behind the specifications instead of the
  documentation being merely stale: a question in a question-free mode (the etc-config
  confirmation reads stdin under `--noninteractive -a`), the overlay never registered in
  `/etc/portage/repos.conf`, the user-patch level of the ladder unwired, no writer for
  `/var/lib/aimerge/prompts`, the plan-phase block mirrored to stdout in `-p`/`-a` against the
  stdout contract, and `--changelog` escaping an unreachable endpoint as `LLMError`. The README
  described what the build does and listed these under "Known deviations": they were defects to
  fix in code, each naming the requirement it contradicts, not behaviour to enshrine. The next
  entry records how each was closed and where the section went.

## 2026-12-01 — the six known deviations closed in code

Change `fix-known-spec-deviations`. Each gap was fixed in the implementation, not written into
the specifications; the README's "Known deviations" section is gone because nothing is left for
it to list.

- **A question-free mode asks nothing — the gate answers instead** (`agent-loop-consent`,
  `consent-dialogue`). The etc-config confirmation after a failed merge now takes the same
  route as every other mutation under `--noninteractive`: a `gate.Variant(kind="etc-config")`
  with no tiers, so the autonomy matrix applies the model's decision only under the
  responsibility flag, keeps the current file otherwise, and writes an audit line either way.
  An unwritable audit log degrades to keep-current — fail-closed, never an unrecorded write.
  The rule behind it: a mode that promises no questions must not read stdin even on a TTY,
  because a piped answer is not consent.
- **`-a` without a terminal declines instead of asking** (BREAKING, same requirement). The
  one-shot legacy `Proceed? (queue …) [y/N]` on a pipe is dropped: `aimerge -a` in a script
  no longer reads stdin at all, it declines with the exit code the closed-stdin answer used to
  give, explains itself on stderr and names the scripted path. The decline holds under the
  responsibility flag too — that flag never widened the legacy question's permission, and a
  scripted run reaches the autonomy gate through `--noninteractive`. Anything automating the
  old behaviour moves to `--noninteractive` plus the responsibility flag.
- **The overlay registers itself on first write** (`overlay-patching`). `overlay.add_package`
  calls `ensure_layout` before copying, so the first copy creates `profiles/repo_name`,
  `metadata/layout.conf` and `/etc/portage/repos.conf/aimerge.conf`; an existing operator file
  is never rewritten. Registration failure is one warning plus `"registered": false` in the
  registry entry — the copy survives, portage simply does not see it until the operator fixes
  the path. Chosen over registering in `pkg_postinst`: the ebuild then would touch `/etc` on a
  host that may never use the repair ladder, and a repair that cannot register says so at the
  moment it matters.
- **The user-patch level is reachable, and only upstream patches count** (`overlay-patching`).
  `typed_variants` asks the tree whether `PORTDIR/<cat>/<pn>/files/` carries a `*.patch`/
  `*.diff` and offers that level when it does, offering the overlay copy only when it does
  not. The interpreter re-validates the path against the package's own `files/` directory with
  realpath, so neither a model-authored diff nor a symlink into the rest of the filesystem is
  applied; the bytes come from the tree. Undo mirrors the `package.*` one:
  `config_edit.remove_patches_by_run` deletes only patches carrying the run's marker. Both it
  and `remove_by_run` are library channels — this build has no CLI undo command and neither
  function has a runtime caller.
- **The prompt a run sent is saved, best effort** (`config-prompts`). `IncidentAgent` writes
  the assembled system prompt through `prompts.write_generated` once per process; a tool loop
  rebuilds the prompt per round and the file answers "what did it follow", not "what was sent
  twelve times", so a later run replaces it. `OSError` is one warning: the directory belongs to
  the host, the run to the operator. `AIMERGE_GENERATED_PROMPTS_DIR` relocates it, mirroring
  `AIMERGE_PROMPTS_DIR` for the rules that are read.
- **Own analysis text is stderr-only in every mode** (`console-output`). The plan-phase block
  had honoured the stdout contract on the mutation path and broken it under `-p`/`-a`. Two
  streams are now explicit: emerge's bytes follow the mode (stdout in `-p`/`-a`), everything
  aimerge writes goes to stderr always. The new requirement is stated as an addition rather
  than a modification of the existing stdout contract, which still governs emerge's forwarding.
- **`--changelog` fails soft** (`run-reporting`). An unreachable endpoint or an unreadable feed
  is one `aimerge: changelog failed: …` line and exit 1, matching how the rest of the interface
  reports; the automatic post-run digest keeps swallowing the same failures into warnings,
  because there the merge's own exit code is the answer that matters. The asymmetry is the
  requirement, and the README's exit-code table now says so.

## 2026-12-01 — the undo wording is the undo channel

Change `executable-undo-wording`. Three entry points undo what a run wrote
(`config_edit.remove_by_run`, `config_edit.remove_patches_by_run`, `overlay.remove_package`),
none of them reachable from the interface, while the consent menu promised "remove the run's
lines" and the repair-loop menu promised nothing.

- **The wording was fixed instead of the CLI.** An `--undo` command was the obvious alternative
  and was rejected: it is a new mutation surface, and every question about it — consent, the
  autonomy matrix, the audit, exit codes, what happens with a wrong run id — would need its own
  answer. The defect was that an operator could not act on the promise, and a promise that names
  a runnable command needs no new surface to become actionable. If a CLI channel is ever wanted,
  these three functions are what it would call.
- **The named command is the library entry point, not a shell pipeline.** `sed -i '/# aimerge:
  .*<run-id>/d'` looks friendlier and is wrong: it cannot walk a directory channel, it rewrites
  the file with the invoker's permissions, and it drops the rule "only this run's lines, never the
  file itself". `python3 -c "from aimerge.config_edit import remove_by_run; remove_by_run('…')"`
  runs the code the tests run, and `config_edit`/`overlay` import only the standard library and
  `aimerge.ui`, so it works on a host where portage is not the interpreter's problem.
- **The residue is named.** `overlay.remove_package` deletes the registry entry and the copied
  ebuild; the copied `files/<pv>` tree, the `Manifest` and the ebuild-side extras stay. A wording
  that stops at the command is a smaller lie than a command that undoes half a change, and still a
  lie, so the overlay wording continues past the command into what the operator removes by hand.
- **The command appears only together with a run id.** `undo_text` without `run_id` returns the
  description alone: a placeholder id would advertise a command that removes nothing, which is
  worse than prose.
- **After the run the undo is repeated, and in one case it is unavoidable.** The digest lists the
  applied repairs with the wording of each channel; when a run applied a repair and created no
  recovery point — the `rest` tier never creates one, and a success deletes the point it did
  create — the `undo:` line is printed even with `show_digest` off. Everywhere else the recovery
  point stays the primary undo and the run does not lecture about the second way.
- **One formulation, three places.** `_undo_wording` sits next to `_apply_action`, which already
  interprets the same action types; the menu, the audit line and the digest take their text from
  it. The run report stores the wording per applied repair, so an operator reading a report days
  later reads the same command they were shown.
