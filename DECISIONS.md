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
  now describes what the build does and lists these under "Known deviations": they are defects
  to fix in code, each naming the requirement it contradicts, not behaviour to enshrine.
