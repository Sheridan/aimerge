# aimerge

An AI-assisted wrapper around Gentoo's `emerge`: it runs `emerge` itself
(passthrough) and has an LLM agent fix the failures in a sandbox, with explicit
human consent for system mutations and a rollback path. The project version is
tied to `sys-apps/portage` (compatibility by major.minor).

**Requirement: systemd.** Mutating runs (an install, `-a` without `-p`) on a
non-systemd host are refused with exit code 6 — `emerge` is not started at all.
Read-only modes (`-p/--pretend`, `--changelog`) work under a different init, with a
warning on stderr; `--version`/`--help` are answered before that check, so no warning. The agent recommends only
`systemctl`/`journalctl`; OpenRC scenarios are not supported.

Exit codes: `0` — success; `3` — portage unavailable; `4` — version
incompatibility; `5` — a merge refused without a restore point, or `--rollback`
with no points / no consent in noninteractive mode; `6` — non-systemd host
(mutation refused); `7` — the autonomy gate forbade the merge before any mutation
(fail-closed, including a non-writable audit log); `130` — the operator interrupted
the consent dialog in a normal interactive run (zero changes; in `-a` a refusal, as
before, ends the run with code `0`); anything else — the exit code of `emerge`.

## Installation (Gentoo, personal overlay)

The ebuild lives in `packaging/app-portage/aimerge/` — a live ebuild (`9999`,
`distutils-r1` + `git-r3`, one `PYTHON_SINGLE_TARGET` from the profile).

1. Copy the category into your personal overlay:

   ```
   mkdir -p <overlay>/app-portage
   cp -r packaging/app-portage/aimerge <overlay>/app-portage/
   ```

2. Generate the Manifest (portage masks local-repository packages without it):
   `ebuild <overlay>/app-portage/aimerge/aimerge-9999.ebuild manifest`

3. Allow the live ebuild (the ebuild carries no KEYWORDS). The broad `**` mask
   accepts the package on every architecture — a deliberate choice for a live
   git-r3 ebuild; for one architecture an explicit `~amd64` is enough:

   ```
   echo "app-portage/aimerge **" | sudo tee /etc/portage/package.accept_keywords/aimerge
   # or only for your own architecture: echo "app-portage/aimerge ~amd64" | sudo tee ...
   ```

4. Install: `sudo emerge -1av app-portage/aimerge`
   (the runtime dependencies `sys-apps/portage` and `sys-apps/util-linux` are
   pulled in automatically; `sys-fs/btrfs-progs`, `app-portage/genlop` and `dev-vcs/git`
   are optional — git is what the git feeds of the changelog digest clone).

   Live warning: HEAD of the `master` branch is installed, not a pinned release;
   the local repository's Manifest is generated on your machine
   (`ebuild manifest`). For reproducibility pin a commit — `EGIT_COMMIT="<hash>"`
   in a copy of the ebuild (or an overlay patch). Known packaging question:
   `EGIT_BRANCH="master"` must match the upstream default branch (in this
   repository — `master`; when moving to `main` the ebuild has to be edited).

After installation:

- the config `/etc/portage/aimerge.json` (`chmod 0600`, root) is created
  automatically on the first install if it is missing (updates never touch your
  file; the template is `/usr/share/aimerge/aimerge.json.default`); set `"endpoint"`
  (an OpenAI-compatible base URL) and `"model"` in it; without endpoint every LLM
  call fails explicitly, while passthrough `emerge` keeps working;
- prompt rules are read from `/usr/share/aimerge/prompts` (in a dev checkout —
  `./prompts` relative to CWD; override — the env `AIMERGE_PROMPTS_DIR`).

## Running it

```
aimerge <any emerge flags>
aimerge --version     # the aimerge version next to the Portage version
```

## Own flags

Every other argument is passed to `emerge` verbatim. The complete reference — meta flags,
intercepted and injected emerge flags, parsing rules, exit codes and environment variables —
is in "Command-line reference" at the end of this file.

| Flag | Action |
| --- | --- |
| `--noninteractive` | no questions in a TTY; autonomous actions only when the whole package set belongs to the `rest` tier, everything else fails closed (log + non-zero exit) |
| `--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences` | full autonomy, including executing the rollback; short alias — `--i-understand-the-risks` (the same mode, idempotent with the long form) |
| `--changelog` | a digest of news/GLESA/GitHub/git instead of a build |
| `--rollback` | recovery mode: list the points, choose one, roll back after confirmation; emerge is not started (in noninteractive mode the responsibility flag is required) |

A fully autonomous run (CI, nightly world):

```bash
aimerge --noninteractive --i-understand-the-risks -uDN @world
```

## Run progress and `-v`

By default a run does not stay silent: before every meaningful action aimerge prints
a short `aimerge: ...` line to stderr — starting an external command with the full
argv (emerge, emaint, btrfs), calling the LLM (model, number of messages, presence of
tools), the agent's tool-call with its arguments (cut to 200 characters, 160 in the
consent channel), a web
request with its URL, an edit to `package.*` or a patch. Activity lines go to stderr, and
stdout stays emerge's own output in **every** mode, `-p` and `-a` included: the plan-phase
block is aimerge's own text and goes to stderr (see "Output streams"). Exit codes do not
change;
trivial read-only probes (`findmnt`, `/proc`) produce no lines.

`-v`/`--verbose` (an emerge flag, passed to it unchanged) additionally prints the
body of every request to the endpoint as a human-readable block — not serialized
JSON: the first line `request:` carries the model, the temperature, the number of
messages and tools and the body size, then each message on its own line as
`aimerge:   [n] role · N chars · preview`, the assistant's tool-calls as a name with
`key=value` arguments, tool results as `key=value` pairs, the tool list as one line
per tool with its description; nested and unknown fields are printed as indented
`key=value` pairs, and no JSON syntax appears in the dump. Two caps with explicit
banners: `…[capped, N chars total]` on a text field (400 characters) and
`dump truncated: shown X of Y lines` on the block as a whole (4000 characters). The
duration of the call is printed as before, as an `LLM answered in ...` line. The API
key never reaches the dumps (the value is masked, the `Authorization` header is not
dumped). `-v` also turns on printing the model's reasoning (the agent, the digest
summary, news, consent analysis, the comparison of config files, the changelog) and a
live view of the answer: with `-v` the request to the endpoint is sent as a stream
(`stream`), reasoning fragments are printed to stderr as they arrive (the block
starts with `[reasoning] ...`), and the main text is printed whole lines as they are
generated, under the same `QUESTION:` coloring rule; the line about the call
finishing is printed once and after all the shown text, and each model turn is shown
exactly once (the `agent proposal:` block does not duplicate text already shown). If
the endpoint does not serve a stream (a different `Content-Type`, a break before the
first shown character), aimerge repeats the same request once without streaming —
under `-v` with one warning — and keeps working as usual; once an endpoint has refused a
stream the client stops trying for the rest of the process a break after text has been
shown is an error without a retry, so that nothing is doubled. Without `-v` requests
stay single-shot, reasoning and dumps are off, output is as before. Note: verbose
dumps contain the log and config text that was sent to the model — they are printed
to stderr only and never written to disk. In old configs the key `reasoning_show` is
ignored with a warning.

## Intercepting `-a/--ask` and `-p/--pretend`

- `-p`/`--pretend`: the plan is executed by `emerge`, its output is printed verbatim,
  then aimerge adds LLM enrichment of the plan: a deterministic digest
  (the distribution over risk tiers, a genlop estimate) plus an LLM summary of "what
  matters" when an `endpoint` is configured; without endpoint or on an LLM failure —
  the digest only.
- `-a`/`--ask`: first the plan is shown (as `-p`), then the enrichment, then the
  **aimerge consent dialog** (see "Consent dialog"): "merge as-is"
  (`y`) is equivalent to the old `Proceed? [y/N]`-"y", abort/EOF — to the old "n"
  (exit code `0`, no merge started). The merge after confirmation is started without
  `-a`/`-p`. In the combination `-a -p` (any order, including the cluster `-ap`)
  `--pretend` dominates: only the plan is shown, no question is asked, a merge is
  never started. Without a TTY on stdin (pipe, cron, CI) there is no dialogue: nothing is
  read from stdin, the merge is declined with exit code `0` — the answer the old
  `Proceed? [y/N]` gave on a closed stdin — and stderr names the scripted path:
  `--noninteractive` with the responsibility flag.
- `--noninteractive -a`: there is no question; before the merge the autonomy gate
  applies (see "The autonomy gate"), the decision is logged to the gate's audit log.

## Consent dialog

An interactive mutating run (the normal one and `-a`) asks **one** consent question
before any mutation — it replaced both the silent creation of a restore point in a
normal run (BREAKING) and the binary `Proceed?` of `-a`. Without a terminal on stdin the
dialogue does not run and is not simulated by a question: see the bullet on declining:

- nothing exists before the answer: first the restore-point contract is printed (the
  kind, the path, the exclusions `/home/` and the like, the honest rollback text for a
  snapshot vs an archive, auto-deletion after success), then a numbered list;
- every entry is an executable whitelist scenario: for a clean plan that is only the
  merge, for a degraded plan — repairs from the plan's findings
  (`package.accept_keywords`, etc-update, `emaint --fix world`, `emerge --deselect` —
  removes one world-file entry of a world member) plus "merge as is" with the number
  of unresolved findings; each option's wording carries the mechanical undo text — a
  copy of world, `emerge --noreplace`, or the command that deletes the lines this run
  marked with `# aimerge:` (see "Undoing a repair"); an inexecutable piece of advice is
  printed as a line outside the list, the model does not make up commands;
- the menu shows at most 6 options: the merge entry is never cut, so on a heavily degraded
  plan the least specific repairs fall off the list first;
- a number selects a scenario (the autonomy matrix + audit, as in the gate), `y` —
  the merge, `q`/`n`/empty/EOF/ctrl-c — abort without a single change (normal run:
  code `130` and a `--resume` hint; `-a`: the old `0`);
- no terminal (a pipe, cron, CI) — the same decline, without reading stdin: an answer
  piped into a run is not consent. Exit code `0`, no restore point, no merge, even under
  the responsibility flag, which the legacy `Proceed?` blocked all the same; the scripted
  path is `--noninteractive` with the responsibility flag, where the autonomy gate decides
  and every decision is audited (see "The autonomy gate");
- free text goes to the model to be parsed for consequences (an `endpoint` is
  required; without it — the note "LLM analysis unavailable" and the menu again),
  after an applied repair the plan is re-read and the menu rebuilt; rounds are
  unlimited — only the operator ends the dialog;
- order: consent → creating the point → the merge; on abort no point is created.

## Risk tiers

Every package in the queue belongs to one of five tiers; a tier has a canonical
name — it is the name aimerge uses for the tier when talking to the operator and when
asking the model:

| number | name | Russian label | what breaks |
|---|---|---|---|
| 1 | `boot` | "загрузочный" | the system does not come up |
| 2 | `shell` | "вход в shell" | shell login is impossible |
| 3 | `network` | "сеть и ssh" | the network and ssh login are unavailable |
| 4 | `display` | "графический вход" | the X/Wayland session does not start |
| 5 | `rest` | "остальное" | only the application itself |

The vocabulary lives in one place — `aimerge.tiers`: it also provides the console
labels, it is substituted into the agent's rule texts (`prompts/rules/*.md` hold the
token `{{tier_vocabulary}}`) and into the classification prompt, where the name
carries its ordinal number, because the model's answer is a number. The strict meaning
of the names is in the `risk-tiers` spec; operator input understands both the name and
the number (`rest`, "сетевой", "тир 1"), and the color gradient of lines is tied to
the tier, not to the label. Thresholds in the rules (`tier ≤ 4` for a restore point,
`rest` for autonomy) are defined by the tier number: the number stays the machine
contract (the tier cache, `run.plan`, the audit log), outward aimerge prints only
names. The tier of a package set — a queue or a repair action — is the strictest
number in it: a queue with `boot` and `rest` is a `boot` queue, and a set without
computed tiers does not count as `rest`.

A tier is computed like this: first the deterministic hints (`DEFAULT_HINTS` — 18
packages where the tier is beyond doubt: the bootloader and the kernel tree,
`sys-libs/glibc`/`pam`/`shadow`, `app-shells/bash` and coreutils,
`sys-apps/systemd`/`openrc`, `net-misc/openssh`, `x11-base/xorg-server`), otherwise —
the model, on deterministic evidence about the host: reverse dependencies among the
installed packages (`vdb`), the package's effective flag state (`setcpv` + `USE`) and
the intersections of the dependents with `@system`/`@world` and with already known
tiers. The full spectrum is always available to the model — five tiers with their
boundaries, no "candidates" and no hint about what its request was for. Evidence is
collected at the plan stage and does not get into the digest: the digest computes its
metrics from the `emerge` output. The answer is cached in
`/var/lib/aimerge/tiers.json` — per package atom, keyed by the signed state of its
flags (editing a flag in `package.use` recomputes the package, a flag outside its set
— does not) and by membership in `@system`; the write is atomic. Older records without
flag state are not dropped: they live in the `prior` section and enter a new request
as "previously classified as: N".

## How a tier is found (order)

1. **Declared by the operator** (`declared`) — the directory
   `/etc/portage/aimerge/tiers/<tier>/`, an analogue of `package.mask`: a subdirectory
   named after the tier (or its number), inside it files with any names, one package
   per line. A declared package is not researched at all — no host snapshot, no call
   to the model; the cache is not touched either, and after the line is removed the
   previously researched tier is valid again.
   Line forms: `category/name` (all versions) and `=category/name-version` (one
   version); empty lines and `#` are free. Everything else — slots, use-dependencies,
   blocks, `@set`, a typo in a tier name, a package in two tiers at once — is not
   guessed, it is printed as a warning with the path (for a line — with the line
   number); a package in two tiers is taken at the strictest one. For aimerge this
   directory is **read-only**: no run ever writes into it. The directory is overridden
   by `tiers_dir` and `AIMERGE_TIERS_DIR`.
2. **Deterministic hint** (`hint`) — `DEFAULT_HINTS`, where the tier is beyond doubt.
3. **Cache** (`cache`) — a tier measured earlier for this package under the current
   flag state and `@system` membership.
4. **Heuristic** (`heuristic`) — the leaf rule: the package has no installed reverse
   dependents, it is not in `@system`, and its installed files carry no service traces
   (`/etc/init.d`, `/etc/conf.d`, unit files, `sysusers.d`, `tmpfiles.d`, `pam.d`,
   firmware, kernel modules, `xorg` modules, `dri`, bootloader files) and no
   graphical-login traces (`xsessions`, `wayland-sessions`, `xgreeters`, `lightdm`) —
   otherwise this is no longer `rest` but `display`. The rule's source is strictly
   `rest`: it can only weaken, and it stays silent on any unread signal (no portage, an
   unreadable `CONTENTS`, the package is not installed yet). On a real plan this is
   40 % of packages at zero false positives over 19 known tiers.
5. **The model** (`llm`) — on host evidence, see above.
6. **Conservative default** (`fallback`) — `boot`, when the model is missing or the
   analysis did not finish in time; not written to the cache, so the next run analyses
   the package again.

Who answered is visible: the plan digest prints the `levels by source: ...` line whenever
more than one source took part, and the run report keeps the same counters. `declared` and `operator` are not written to
the cache — that is a person's word, not a measurement.

## Tier justifications — the run file

The classification answer does not scatter over the run: when the cycle finishes the
tiers are folded into one document —
`/var/lib/aimerge/runs/<run_id>/tier-answers.json`. One line per package:

```json
{"cpv": "dev-libs/glib-2.84.0", "cp": "dev-libs/glib", "tier": 3, "tier_name": "network",
 "source": "llm", "evidence": "collected", "reason": "…", "answer": {"tier": 3, "reason": "…"},
 "why": {"dependents": 165, "in_system": ["sys-apps/systemd"], "enabled_flags": 12}}
```

`reason` — the text of whoever answered: the model's justification where the model
answered (including a cache hit from an earlier run — the cache record keeps both the
`reason` and the parsed `answer`, and who obtained it: `obtained`), and a
deterministic justification where there was no model. That is why for `hint`,
`declared`, `heuristic`, `operator` and `fallback` the line is marked
`"deterministic": true` and contains no `answer` field: the heuristic and the
conservative default do not pretend to be the model's opinion, and in the answer to
"why does this package have this tier" the way it was obtained is named directly.

Sorting — from the strictest tier toward `rest`, and the document is handed to the
general context with a budget: when space runs short, whole packages are dropped from
the `rest` side, the keys `"truncated": true` and `"dropped": N` plus the banner
`[capped; full text: <path>]` pointing at the full file. Nothing is chosen as "the first
few packages": the strict side is never truncated.

Where the document is read: the consent advisor answers "why is `app-editors/vim`
`rest` on your host" from this file instead of paraphrasing a counter; the post-merge
failure analysis gets the path and a short slice of tiers stricter than `rest`; the
post-run digest and the changelog name the path without rewriting the content.
Classification itself stays isolated: the classifier's request, the model's reasoning
and its raw answer get into neither the aggregate, nor the consent-dialog history, nor
the agent's tool cycle — `-v` prints them to stderr only.

A missing file is a normal state, not a broken run: without an endpoint and without a
queue there is nothing to reason about and nothing to write, and runs recorded before
the file existed are read as they always were (the field in the run state is
optional).

## The classification cap and the operator question

One plan cannot spend the model without bound: `tier_max_calls` (90) and
`tier_max_seconds` (600) limit calls to the classifier, zero removes the bound. The
estimate before the first call says what is already closed without the model
(`closed before the model: 1 declared, 2 hint, 1 cache`) and what will be left beyond
the cap. At the boundary stderr prints a preliminary summary — the tier names, how
many were analysed in time, how many are left and what the next stretch costs — and in
an interactive run it is asked one question: continue or stop.

- "continue" moves the boundary by one more stretch, the question will come again
  later;
- EOF and ctrl-c mean "stop"; in `--noninteractive` and in `--pretend` there are no
  questions, what was not analysed gets `fallback` — and the plan does not become a
  `rest` plan because of it: the autonomy gate still refuses;
- free text is understood as a tier (`rest`, "остальное rest", `boot`, "тир 3`) — and
  then the packages named in the reply get that tier with the source `operator`, and
  if no package is named — the whole still-unanalysed remainder. It works until the end
  of the run and is not written to the cache; with it the ready-made declaration line
  and the path of the file to write it into are printed, so the intent outlives the
  run. A reply without a tier or with two different tiers assigns nothing — the
  question is repeated with a hint about the shape of the answer; after five unreadable
replies in a row the question is dropped and what is left stays at the conservative level.

An under-researched plan does not pretend to be analysed: the digest prints
`N pkg(s) were not researched and sit at the conservative level`, and the doctor report
names by name only the analysed packages of a critical tier — the rest are collapsed
into one line with their count, because a conservative tier means "nobody looked", not
"this is dangerous".

`tier_concurrency` (1 by default) runs several calls at once. On a live endpoint this
gives nothing (wall 7.6 s against 7.3 s), so the setting exists for endpoints that
really are parallel; the traversal must also not affect the result: routes are computed
before the first call, writes to the cache are serialized, and batch answers from the
model (one object for several packages) are rejected outright — a measured batch cost
two tier disagreements in the dangerous direction.

## The autonomy gate

Before every real (not pretend) merge — after the consent dialog or, in question-less
runs, on its own — the autonomy matrix issues a verdict on the plan's tier, and the
verdict is printed with a justification (`autonomy gate: ...` on stderr):

- the tier of a package set is the strictest tier in it (`boot` is stricter than
  `rest`, so a queue of `boot` and `rest` is a `boot` queue); a set without computed
  tiers is "unknown" and is not equated with `rest`;
- `rest` — continue even in `--noninteractive`;
- `boot`/`shell`/`network`/`display` in `--noninteractive` — refusal before any
  mutation starts, exit code `7`, an already created restore point is cleaned up. A
  mixed queue lands here too: a question-less world update with an uninstallable
  package in the list is refused; a question-less run needs the full-responsibility
  flag;
- the full-responsibility flag — continue at any tier with a justification;
- the verdicts AUTO/DENY are written to the gate's audit log
  (`/var/log/aimerge/decisions.log`); if the line could not be written, in
  `--noninteractive` that is a refusal (fail-closed), interactively — a warning;
- tiers were not computed (no plan) in `--noninteractive` — refusal.

## The repair loop after a failure

When emerge fails (a plan-phase resolve or a merge, in any mode) the agent's proposal
is printed, and the loop "apply → retry" starts: through the consent gate executable
options are offered — a strict whitelist that aimerge builds deterministically from the
incident class (retry unchanged; retry with an environment, e.g. `ACCEPT_KEYWORDS`;
appending lines to `package.unmask`/`package.accept_keywords`; applying a patch the tree
already carries (`/etc/portage/patches`); copying a package into your own overlay;
commands from a closed registry — see "Whitelisted commands"). The
model's text is advice to the operator only: a command from LLM output is never
executed.

- Every option that changes the system shows an `undo:` line under its consequences —
  the same wording the audit line of the apply records, so the operator reads the undo
  before giving consent; a question-free apply, which shows no menu, still records it.
- Interactive: numbered options, the chosen one is applied and the original failing
  emerge call is retried; `[q]`/refusal — the system untouched, the proposal stayed in
  the output, the exit code is emerge's failure code (as in advisory mode); more than six
  unreadable rounds in a row are read as "the operator is absent" and end the loop the
  same way.
- Noninteractive: only the autonomy matrix decides — a `rest`-tier option is applied
  without a question with a printed justification (`autonomy matrix: ...`), at tiers
  `boot`…`display` without the responsibility flag — refusal (the old advisory
  behavior).
- Every consent-gate decision is written to `/var/log/aimerge/decisions.log`. In
  `--noninteractive` an unwritable log is fail-closed and nothing is applied; in an
  interactive run it is a warning only, and the chosen scenario is applied even when the
  log cannot be written.
- There are at most 2 "apply → retry" cycles per run: after the second unsuccessful
  retry — a final report and the code of the last emerge failure. Applied cycles are
  saved in the run report (`repair`), the restore point before the merge lives until
  success — any applied option is undone through the rollback channel.
- Without a configured agent (no endpoint) the loop does not start at all: output and
  codes do not differ from advisory mode.
- A fix confirmed by a successful emerge retry is written to the decision journal
  (see "Decision journal").

## Whitelisted commands

A third kind of executable action (alongside `package.*` edits, user patches and overlay
copies) is the closed command registry with fixed argv templates (`whitelist.py`); the
model and the findings may only fill validated slots, a free-form command/argv is never
executed.

The second level of the intervention ladder sits between those two kinds: a **user
patch** applies a patch upstream already ships instead of editing a local copy of the
ebuild. The candidate appears for a `compile`/`sandbox` incident only when the package's
own `files/` directory in the portage tree carries a `*.patch`/`*.diff`
(`ladder.user_patch_feasible`); the model only names it, and the interpreter re-checks
the path with realpath against `PORTDIR/<cat>/<pn>/files/` — a symlink out of the tree or
any other path is refused with one stderr line and no write — before handing the bytes to
the audited patch channel at `/etc/portage/patches/<cat>/<pn>/20-aimerge-<run-id>.diff`.
Model-authored patch content is never applied. When the patch level is feasible, the
overlay level is not offered (see the ladder in `overlay-patching`); the undo removes
only the patches whose audit header names the run, exactly as `package.*` lines do.
The emitted actions run real binaries through subprocess — aimerge does not reinvent
anything:

- `emaint --check world` — read-only; available to the agent as the sandbox tool
  `check_world` (read-only emaint commands are not added to the allowlist — `--fix`
  mutates);
- `emaint --fix world` — before the modification a copy
  `/var/lib/portage/world.aimerge.<run-id>.bak` is created (once per run, not
  overwritten); the copy's path and the undo text go into the audit line;
- `emerge --deselect <entry>` — the slot = the verbatim world-file line, not the CPV of
  the finding (a candidate's version turns the command into
  `is not a valid package atom`, and `=cat/pkg-ver`/a foreign slot portage does not
  find silently and exits with code 0); the membership validator looks for this line
  among the world lines by exact match (not by `cat/pkg`), and the effect is checked by
  re-reading the world file: if the entry stayed (`no-effect`) — this is not a repair,
  the option does not get into repairs and is not offered again; the undo is
  `emerge --noreplace <entry>`.

Order of execution: validating the slots again (TOCTOU — a parallel run could have
changed world: refusal with the message `stale`, without a single write), the backup,
the decision line in the audit (`command-execute` with argv, slots, the backup path and
the undo text) — and only then subprocess; a command action without an audit record is
fail-closed. All three actions obey the autonomy matrix: under `--noninteractive` (and
without a terminal) a `rest`-tier action — a deselect of a `rest` package, a `rest`-tier
`package.accept_keywords` edit — is executed and audited without a question, while
anything stricter, and `emaint --fix world` which always counts as `boot`, stays advice in
the report.

Budgets the tool loop runs under: at most 8 tool rounds and 14 tool calls per analysis, a
tool result is cut to 4000 characters, and the "narrow the analysis" answer to a limit
question divides those windows and the result caps by four. The sandbox reads only
`/var/tmp/portage`, `/var/log/portage` and `/var/lib/portage` (plus the run's artifact
directory while a plan is analysed), executes a closed list of read-only binaries (`rg`,
`portageq`, `genlop`, `journalctl`, `emaint`, `btrfs`, …), passes only whitelisted
environment overrides and emerge flags, reads at most 128 KB per file or page over https
with a 30 s timeout, gives a whitelisted command 600 s and `emaint --check world` 120 s.

A `package.*` edit picks the file by the actual layout of `/etc/portage`: if
`package.<kind>` is a directory (the standard Gentoo layout — files per category), the
line is appended to `package.<kind>/<category>` by the category of the atom in the line
(`=dev-libs/jemalloc-5.4.0-r2 ~amd64` → `package.accept_keywords/dev-libs`); if it is a
file or is missing — the line is appended to `package.<kind>`. The host's layout is
never rewritten: a directory is not replaced by a file or the other way round. The file
name comes not from the kind's name but from what portage reads: a license-acceptance
edit (`accept_license`) is written to `package.license`, not to
`package.accept_license`, which portage does not open. If the category cannot be derived
from the line (a wildcard `*/*`, a set atom `@world`), the line goes to the reserved
file `package.<kind>/aimerge` of the same directory. An unreachable target (not a
regular file on the path, no permissions) is a printed refusal
`package-edit refused: cannot write <path>: <reason>`, not an exception: in
noninteractive mode such a cycle counts against the repair limit, interactively the menu
is shown again (the way out is `q`).

### Undoing a repair

The undo for `package.*` edits: the added lines carry the audit marker
`# aimerge: <date> <run-id> <reason>`, the function `remove_by_run` removes a run's
lines idempotently, walking `package.*` recursively — including the files inside
directories — and never removes the files themselves; the line overview
(`get_package_edit_lines`) sees the same files. The user-patch level has the file-level
mirror of the same rule, `remove_patches_by_run`: it deletes only the patch files whose
audit header names the run and leaves what a human put there.

This build has **no CLI undo command**: `--rollback` restores the recovery point rather
than replaying individual edits, and a `rest`-tier run creates no point at all. The undo is
therefore performed through the library entry points, and the wording of every option names
the command that does it, with the id of the run that wrote the lines:

```
undo: remove the run's lines (audit marker '# aimerge:') from package.accept_keywords/dev-libs
      — as root: python3 -c "from aimerge.config_edit import remove_by_run; remove_by_run('7d4d5285')"
undo: remove the patches this run wrote under /etc/portage/patches (audit header '# aimerge:')
      — as root: python3 -c "from aimerge.config_edit import remove_patches_by_run; remove_patches_by_run('7d4d5285')"
undo: drop app-misc/foo-1.0 from the overlay registry and delete its copied ebuild
      — as root: python3 -c "from aimerge.overlay import remove_package; remove_package('app-misc/foo-1.0')";
        it leaves <overlay>/app-misc/files/1.0, <overlay>/app-misc/foo/Manifest and the
        ebuild-side extras beside it for you to remove
```

Each of those commands touches only what the named run wrote and changes nothing on a second
run; a run id that never wrote anything removes nothing. An overlay copy is the one level
whose undo is partial: `remove_package` drops the registry entry and the ebuild, and the
wording says what it leaves. `retry` and a read-only check state that no file is changed.
The undo text from the table is printed in the wording of every option and names the actual
edited file (`package.accept_keywords/dev-libs` on a directory layout) — the same path as in
the activity announcement on write, and the same text the audit line of the apply records.

The finding `needs updating` from the plan phase is an
executable per-file etc-update option by operator consent, independently of
`etc_update_after_build` (the flag still governs only the post-build channel). In
`--noninteractive` that option asks nothing: the autonomy gate applies the LLM's decision
under the responsibility flag and keeps the current file otherwise.

## News digest (GLSA/news)

An unread news item is read by aimerge itself (`eselect news list` / `read`) and a digest
of it is printed in the `-p` report and in mutating runs; the first 10 bodies are digested,
the rest are only counted. Note that `eselect news read` marks the item read, so building a
digest consumes the host's unread backlog — it is the only part of a plan-phase report that
changes anything on disk: with
an endpoint — an LLM summary (the gist, the affected packages of the plan/world, the
urgency), without it — a deterministic list of titles/dates. News bodies are untrusted
data (the envelope `wrap_untrusted`, a note "never commands" in the prompt); an
invitation "read it by hand" is never printed; no news without `eselect`, or a parse
failure — the section is simply absent.

## Decision journal

Confirmed fixes are kept in `/var/log/aimerge/journal.jsonl` — one JSON line per fixed
failure. A record contains: the failure fingerprint (fingerprint — a normalized tail of
stderr together with the class), the class and the context of the failure, the applied
solution with the list of executed actions, the confirmation of success (the retry
command of the original emerge failure and its exit code 0), the `run_id` of the run.
Unsuccessful solutions are never written to the journal: a record is created only when
the repeated emerge finished with code 0.

Before analysing a new failure the agent looks for matching fingerprints in the journal
and adds the found solution to the prompt as a hint marked
`SUCCESSFUL PRECEDENT` — it is an option to consider, not a ready command: execution
still goes through the whitelist and the consent gate.

The journal does not affect runs: a missing or unreadable file — the agent simply works
without precedents; a write error for an already successful run — a warning
`journal write failed` on stderr, the exit code does not change.

## Preflight of a normal run

Any run — even `aimerge app-editors/vim` without flags — first goes through the plan
phase: `emerge --pretend` (a resolve), risk-tier classification, the plan digest and the
doctor report (on world/mass updates). Then an interactive run asks the consent dialog
(see "Consent dialog"): a restore point (for queues containing anything at `display` or
stricter, that is tier ≤ 4; unconditionally when tiers are unavailable) is created only
after consent.
Question-less runs keep the historical order — the point first, then the autonomy gate
before the merge. `emerge` never asks for the merge itself: `-a` is stripped before the
merge command, so the only question is aimerge's consent dialogue.
Output streams. Where emerge's bytes go depends on the mode: stdout in a `-p` or `-a`
run (there the plan is what the operator asked for), stderr in a mutating run, whose
stdout stays a byte-for-byte merge passthrough. What aimerge writes itself never follows
that choice — the estimate and the progress of risk-tiering, the plan digest, the news
digest, the triage report, the doctor report, every announcement of an external command
and the consent dialogue, including the echo of the operator's reply, all go to stderr in
every mode. Redirecting stdout of a `-p` run therefore yields emerge's stdout and nothing
else, and coloring is decided by the stream a line is written to. Classifying packages the cache does not know
means calls to the model, and earlier they went silently. Now, before the first
request, an estimate
appears (`plan has 686 package(s), 673 without a cached risk tier (~2h 9min of model
calls at ~12s each, ~2s of host evidence already collected)`), and on every call to the
model a line `tiering 12/673 <cpv>`. The cache closed the whole plan — no lines; the LLM
is unavailable — the estimate does not promise what the run will not do.
The side effect is a double resolve (plan + merge); it is fixed separately
(`avoid-double-resolve-in-plan`).

## Configuration

`/etc/portage/aimerge.json` is a JSON object; the file may contain an API key,
permissions 0600 (wider ones produce a warning). Without `endpoint` — an explicit error
before any call to a model. Every accepted key, its default and the deprecated aliases are
tabulated in "Configuration reference" at the end of this file.

```json
{
  "endpoint": "http://127.0.0.1:8080/v1",
  "model": "qwen3.8-flash-next-unsloth-ud-q5_k_xl",
  "api_key": null,
  "language": "auto",
  "show_digest": true,
  "etc_update_after_build": true,
  "changelog_digest": false,
  "agent": {"web_access": true},
  "llm_colors": {"content": "cyan", "reasoning": "dim", "question": "yellow"}
}
```

- `endpoint` — an OpenAI-compatible base URL (`/v1/chat/completions`).
- `model` — the model's name at the provider.
- `language` — `auto` (from `LC_ALL`/`LC_MESSAGES`/`LANG`) or explicit: a code (`ru`,
  `en`, `uk`, `de`, `fr`, `es`) or a full name (`russian`, `english`, ...); the value is
  normalized to a full name (`ru`/`ru_RU.UTF-8` → `Russian`), an unknown one is used as
  it is. The language directive goes into every LLM call with user-facing output:
  incident analysis (the agent), the plan digest summary, news/GLSA, consent-menu
  analysis, the LLM comparison of config files, the changelog digest. In structural
  JSON answers only human fields are translated — JSON keys and action codes stay
  English. Interactively, the agent's questions to the operator also come in the
  configured language (`ask_operator`: `question`, `label`, `consequences`) — the
  language is fixed right in the tool description; service interface lines
  (announcements, the choice line, errors) stay English, and with English the prompts
  and tool specs are byte-identical to the previous ones.
- `agent.web_access` — whether the agent is allowed web search while diagnosing (on by
  default). For an etc-config repair the documentation really is fetched: for paths
  `package.use*`, `package.accept_keywords*`, `package.mask*` or `package.unmask*` naming a
  `<cat>/<pn>` — the `packages.gentoo.org` page, for every other file — a search of
  `wiki.gentoo.org`; an unavailable network = an empty context with a warning, the
  LLM still returns a decision.
- `show_digest` — print the digest after a successful merge (default true).
- `etc_update_after_build` — analyse protected config files through the LLM (default
  true).
- `changelog_digest` — automatically build the changelog digest after a successful run
  with built packages (default false; the sources reach out to the network, without an
  `endpoint` — a raw list; the manual command `--changelog` always works).
- `llm_colors` — colors of LLM output blocks (see "Output color"); the names of the
  16 basic colors are allowed plus `dim`/`bold`, and also `off`/`null` (turn off); an
  invalid name — a warning and that field's default.
- `tiers_dir` — the directory of operator-declared tiers, by default
  `/etc/portage/aimerge/tiers` (env `AIMERGE_TIERS_DIR`). Read-only; broken lines and
  unknown tier names are reported with the path (see "How a tier is found"). The tier
  cache lives in `/var/lib/aimerge/tiers.json` (env `AIMERGE_TIERS_CACHE`).
- `tier_max_calls` / `tier_max_seconds` — the cap on classifier calls for one plan
  (90 / 600; zero removes the bound). Beyond it the plan stays conservative, and
  interactively it asks the operator first (see "The classification cap and the operator
  question").
- `tier_concurrency` — how many classifier calls to run at once (default 1). It does not
  affect tier assignment: routes are computed before the first call, writes to the cache
  are serialized.

Unknown keys are ignored with a warning. Old names are read as aliases with a
`deprecated` warning: `post_run_digest` → `show_digest`, `etc_update_llm` →
`etc_update_after_build`, flat `web_access` → `agent.web_access`; on a conflict the
canonical name wins.

## Output color

- Color is enabled only when the target stream is a TTY, `NO_COLOR` is unset or empty and
  `TERM != dumb`; into a pipe/file/CI aimerge's own output is fully plain, there is no
  override by configuration. emerge's own coloring is passed through as it is — codes
  are neither added nor removed. Since emerge is started with captured output (and its
  auto mode would not see a TTY), aimerge inserts `--color=y` for it when color is
  enabled and the user did not set `--color` themselves.
- A fixed palette for own messages (not configurable): errors — red, warnings — yellow,
  a successful summary — green; risk-tier lines in the plan digest and the doctor report
  — a gradient from red (`boot`) to muted (`rest`), the line itself is labeled with the
  tier name; diff lines `+`/`-` — green/red; a confirmation question — highlighted.
- Decision blocks (the consent/gate option menus, the numbered options of agent
  questions) are explicitly separated from the text by empty lines and the banner
  `── decisions ──…`: the body of the block is yellow, the choice digits green, the
  banner — bold yellow. The finding-type tags in the triage report and the kind tokens of
  the digest are colored on an importance scale: red `severity`, `dep-conflict`,
  `conflict`, `empty-update`; yellow `masked`, `dep-required`, `config-updating`,
  `world-file`; cyan `important`, `warning`; other types are uncolored. The banner, the
  block colors and the scale are fixed: `llm_colors` does not override them (only the
  question line obeys a name `off`). In a pipe/`NO_COLOR` the block stays separated by
  the banner and empty lines, but without escape codes.
- LLM blocks (the model's answers under `-v`, the agent's proposal, the `--changelog`
  digest) are colored with the `llm_colors` palette (defaults: `content` cyan,
  `reasoning` dim, `question` yellow). Lines starting with `QUESTION:` get the
  question color — a leftover of the old textual question convention; the agent now asks
  only through the interactive channel (see "Operator questions"), and `-v` still
  governs showing reasoning and has nothing to do with color.
- Prompts explicitly require plain text without markdown from the model; aimerge does
  not render markdown and does not clean it out of answers after the fact.

## Operator questions

If a diagnosis is missing a fact only the operator knows (whether a package is needed,
which of two causes to fix), the agent asks a question — but only in an interactive run:
without `-p/--pretend`, without `--noninteractive` and with a TTY on stdin. In every
other mode the model has no question tool at all (it is not in the tools list), and the
prompt requires substituting a reasonable assumption and listing them in the
`ASSUMPTIONS:` section of the summary.

- One question at a time: 1–6 numbered options, each with consequences and already
  checked by `pretend_emerge`; a second question in the same model turn is rejected
  without spending the budget.
- Survey rounds are unlimited (the question counter was removed): the guarantee of an
  exit is the operator, not a limit. `[q]`, an empty answer or EOF close the survey for
  the rest of the run — after that the agent must finish with a proposal carrying
  `ASSUMPTIONS:`, hanging on input is impossible.
- An executable option (from the consent-dialog whitelist) is marked with a whitelist
  key: choosing a number returns that key to the model, execution still belongs only to
  the consent gate, after the proposal; the model makes up neither keys nor commands.
- The question, the options, the choice line and the echo of the answer are written to
  stderr together with all agent output; color — the question from the `llm_colors`
  palette, the options — the fixed decisions block (yellow body, green digits, banner),
  in a pipe everything is plain. The survey changes nothing in the system: neither
  emerge, nor a merge, nor a state write happens while asking.
- The operator's answer (a choice or own text via `c`) is returned to the model as it is
  — this is trusted human input, not the output of an external command.

## Agent limit exhaustion

The analysis can hit a limit: the model's generation is cut by the token/context limit
(`finish_reason == "length"`) or the round budget of the tool loop is exhausted. This is
not treated as a broken agent: a truncated fragment is never published as finished
output, and truncated tool calls are not executed.

- Interactive: the agent asks a question through the regular survey channel (see
  "Operator questions") with the options "continue the analysis / narrow the analysis /
  finish the analysis". "Continue" resumes the analysis from the stopping point (the
  same message state, a larger round budget) — at most once per analysis; "narrow" —
  shorter log windows and a smaller tool-result limit; "finish" (like an unrecognized
  answer, EOF or `[q]`) — a summary from the collected facts. A second time during the
  same analysis the question is never asked.
- Noninteractive (the flag `--noninteractive`, non-TTY, `-p`): no questions — the
  analysis finishes from the collected facts, `/var/log/aimerge/decisions.log` gets an
  audit record (`kind: agent-limit`: the reason, the incident class, `run_id`), on stderr
  a detailed line `agent limit exhausted (...)`. emerge's exit codes do not change.
- Other agent failures (an unavailable endpoint and the like) are separated from the
  limit and behave as before: `agent unavailable` / `agent stopped: ...`, advisory mode,
  emerge's failure code untouched.

## Recovery (rollback)

Before merging a queue that has a tier stricter than `display` (tier number ≤4),
aimerge creates a single restore point for the run — in any mode, including a normal
run without `-a`/`-p`; in interactive mode the point is created only after the consent
dialog (see "Consent dialog"), in question-less modes — before the gate's questions, as
before (the point lives until the first merge anyway): a read-only btrfs snapshot
(`/.snapshots/aimerge/<run-id>`) or, if a snapshot is impossible, a tar archive of the
CONTENTS files of the replaced packages in `/var/lib/aimerge/archives/<run-id>/` (user
data `/home`, `/root`, caches do not get into the archive). After a successful merge the
points are deleted; if the merge did not happen (an operator refusal), the point is
deleted right away — with an interactive abort of the consent dialog it is not created
at all. If creating the point failed and the queue has a tier stricter than `display`
(number ≤4) (or the tiers were not computed), the merge is blocked (exit 5), unless
consent is given explicitly against that.

The rollback channel: analyzing the consequences → confirmation → online restoration
(the tar archive is unpacked into place); with root inside a btrfs subvolume a
step-by-step instruction is issued instead, keeping the snapshot/archive (the system is
left unchanged).
`--i-understand-the-risks` confirms the rollback in advance.

After a failed merge with a saved rollback point, the rollback is offered right away:
with the responsibility flag it executes autonomously (and is written to the run log),
interactively — a question with an analysis of the consequences (a refusal touches
nothing), in `--noninteractive` — a hint only, the artifacts are kept.

A separate recovery mode is the own flag `--rollback` (emerge is never started, even
with atoms): it shows the restore points from the registry
(`/.snapshots/aimerge/manifest.json` + a directory walk, desynchronizations are marked),
a choice (the last one by default), then the rollback channel. Without a TTY and without
the responsibility flag — a refusal with a manual instruction (exit 5); with the
responsibility flag — an autonomous restore of the last point.

## Digests

- After a successful merge a run digest is printed to stderr (built packages + the
  agent's actions + the repairs the loop applied with the undo of each of them). Config
  option: `show_digest` (default true). One exception: when a run applied a repair and
  created no recovery point, its `undo:` line is printed even with the option off —
  there is then nothing else to undo the change with.
- `aimerge --changelog` — a digest of changes: local news, the GLESA index,
  GitHub releases (`gh_repos`), shallow clones (`git_urls`, cache `/var/cache/aimerge/git`);
  with an `endpoint` an LLM cuts the list down to "the most important", without it — a raw
  list. With `changelog_digest` on, the same digest (focused on the packages built in the
  run) is printed automatically after a successful run and saved into the run report
  (`RunState.changelog`).

## Manual verification checklist on a live host (14.2, performed by the user)

The full commands are in `LIVE_CHECKS.md`; briefly:

- [ ] a full cycle without a snapshot on a `rest`-tier queue: `sudo aimerge --ask app-misc/<small-pkg>`
      → plan+digest → confirmation → merge rc=0 → the run digest, no snapshot was created
      (`btrfs subvolume list /.snapshots | grep aimerge` is empty).
- [ ] a critical package on btrfs: `sudo aimerge --ask sys-apps/<critical-pkg>`
      → the snapshot `/.snapshots/aimerge/<run-id>` was created; after success — deleted;
      in a rollback scenario (`Ctrl+C` before it finishes) the instruction is restored, the snapshot is alive.
- [ ] config-protect: a package with a config → the diff is shown, an LLM decision with
      quoted lines, .pre-aimerge backup, ._cfg0000_ is deleted only after "y".
- [ ] `--noninteractive`: a queue of only `rest` fixes itself; a stricter tier and a
      mixed queue (`boot` + `rest`) — refusal with exit 7 (the autonomy gate before
      mutations; the live scenario — `LIVE_CHECKS.md`, "Autonomy refusal on a mixed queue").
- [ ] The repair loop: a merge failure on a live host interactively → choosing option `[1]`
      → "applied repair variant" on stderr → an emerge retry; `q` → "consent gate:
      quit — system untouched" and the failure code; `--i-understand-the-risks` — applying
      without a question and a line in decisions.log.
- [ ] `aimerge --changelog` — a digest without crashing when GitHub/git are unavailable.
- [ ] Preflight of a normal run: `sudo aimerge sys-apps/<critical-pkg>` → a snapshot
      created before emerge's question; `aimerge app-misc/<small-pkg>` → the digest/doctor on
      stderr, stdout — emerge's output only.

## Command-line reference

The complete list of everything the command line accepts. `aimerge` has no subcommands:
modes are chosen by flags, and every argument that is not listed here goes to `emerge`
unchanged.

### Own flags

Recognized at any position, matched exactly, take no value, idempotent when repeated.

| Flag | Effect |
| --- | --- |
| `--noninteractive` | No consent dialogue and no repair menu: stdin is never read, not even on a TTY — the config-file confirmation after a failed merge goes through the autonomy gate here too, applying the LLM's decision only under the responsibility flag and otherwise keeping the current file. Mutations are decided by the autonomy matrix, and in this mode an unwritable decision log blocks them. No recovery point means the run aborts instead of asking; a failed merge only prints a hint about `aimerge --rollback`. |
| `--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences` | Full autonomy at every risk tier, including executing a rollback: a failed merge is restored automatically, and a noninteractive `--rollback` is allowed. Verification of the recovery point is still required. |
| `--i-understand-the-risks` | Short alias of the flag above — the same mode, the same effect; using both is fine. |
| `--changelog` | Print the changelog digest (Gentoo news, GLSA, configured GitHub and git feeds) instead of emerging anything. Works without an LLM endpoint (then it is a raw list, no summary) and bypasses both the portage version check and the systemd check. Exits 0; a digest that cannot be built — an unreachable endpoint, an unreadable feed — is one `aimerge: changelog failed: …` line on stderr and exit code `1`, never a traceback. |
| `--rollback` | Recovery mode: list the recorded recovery points, ask which one to restore (`[N]` is the newest), confirm, restore. `emerge` is never started. The version and init checks still apply, so this mode can also return 3, 4 or 6. `--noninteractive` without the responsibility flag is refused with exit 5, as is the case with no usable point. |

### Meta flags

Recognized **only as the first argument**. Anywhere else they are ordinary `emerge`
arguments, which is what lets `emerge --help`-style usage keep working.

| Flag | Effect |
| --- | --- |
| `--version`, `-V` | Prints `aimerge <version>` and the Portage version next to it; exits 0, or 3 when the Portage Python API is not importable. |
| `--help` | Prints the list of own flags and the note that any other argument is `emerge`'s own; exits 0. `-h` is **not** an aimerge flag — it goes to `emerge`, so `aimerge -h` is `emerge` help. |

Both work even when the portage version check would otherwise stop the run.

### emerge flags that aimerge reads or rewrites

| Flag | What happens to it |
| --- | --- |
| `-a`, `--ask` | Detected, then **removed** from every `emerge` invocation, so portage never prompts. In an interactive run it is replaced by the consent dialogue; without a TTY nothing is read from stdin and the merge is declined with exit code `0`, stderr naming `--noninteractive` and the responsibility flag as the scripted path. |
| `-p`, `--pretend` | Passed through to the plan phase, which is where the plan is built; the run then stops with exit 0 and asks nothing. `--pretend` dominates `--ask`: with both, the message `--pretend takes precedence over --ask` is printed and no merge starts. |
| `-v`, `--verbose` | Read by aimerge and passed through unchanged. It switches on the request dumps, the streamed reasoning and the detailed progress lines (see "Run progress and `-v`"). |
| `--resume` | Consumed by aimerge when an incomplete run of aimerge exists — the newest one is taken whatever its argv was, and the plan is rebuilt from the **current** arguments; only the recovery point of that run is reused, with the note `reusing recovery point from earlier attempt`. Otherwise a notice is printed and `--resume` is handed to `emerge` unchanged. The interrupt hint prints the exact command to continue: `aimerge --resume <run-id>`. |

Every run that is not `--pretend` first performs a hidden plan pass,
`emerge <your arguments minus -a> --pretend`, before anything is merged.

### emerge flags that change what aimerge reports

These are ordinary emerge flags that aimerge does not rewrite, but reads to decide what to
say about the plan: `-u`, `-D`, `-N`, `--update`, `--deep`, `--newuse`. When one of them is
present and emerge still answers `Total: 0 packages`, the exit code alone is not trusted: the
run reports `plan DEGRADED despite exit code 0`, and the finding is colored as a failure (see
"Output color" for the finding types: `severity`, `dep-conflict`, `masked`, `dep-required`,
`config-updating`, `world-file`, `important`, `warning`).

### Injected arguments

`run_emerge_capturing` prefixes `--color=y` to every `emerge` invocation, unless the user
already passed `--color` in any form or color is off — and the decision is always
taken from aimerge's stdout (`NO_COLOR`, `TERM=dumb`, not a TTY), never from the stream
a run mirrors emerge's output to. Each launch is announced on stderr as `running: <argv>`.

### Parsing rules

- Own flags are matched by exact string: no abbreviation (`--noninteractiv` is not a flag),
  no `=value` form, no clustering of long options.
- Short clusters are understood for the emerge flags aimerge reads: `-av` counts as `-a` and
  is rewritten to `-v`; a cluster emptied by that rewrite disappears.
- `--` has no special meaning to aimerge — it is passed to `emerge`, and own flags written
  after it are still stripped. Long forms with a value (`--pretend=y`) are not detected as
  pretend.
- Unknown flags are never rejected by aimerge; `emerge` reports them and its exit code wins.
- There is no `--config`/`-c` option; the config file is relocated by the environment only.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success, or the `emerge` return code passed through after a merge; also `--help`, `--version`, a finished `--pretend` run, a declined consent dialogue in a run that had `-a` — including a declined one because stdin is not a terminal —, `--changelog` when the feeds answer, and a `--rollback` that completed, was refused at its own confirmation or was answered with manual instructions. |
| emerge's code | Passed through when the plan phase or the merge fails and no repair (or no further repair) applies. |
| 1 | `--changelog` could not build its digest (an endpoint that does not answer, an unreadable feed): one error line on stderr. |
| 3 | The Portage Python API is not importable. |
| 4 | Version incompatibility: aimerge's `major.minor` differs from portage's. |
| 5 | Recovery-point trouble: the snapshot failed and the run aborted; or `--rollback` found no usable point, or ran `--noninteractive` without the responsibility flag. |
| 6 | The init system is not systemd and the run would mutate (`--pretend` only warns). |
| 7 | The autonomy gate refused the merge; the unused recovery point is cleaned up first. |
Every mode turns its own failures into a message plus one of the codes above: there is no
path left that exits with a traceback.

| 130 | The consent dialogue was aborted or declined in a run **without** `-a`; the run stays resumable with `--resume`. A `Ctrl+C` during the merge is re-raised, so the interpreter's conventional 130 applies as well. |

### Environment variables

| Variable | Effect |
| --- | --- |
| `AIMERGE_CONFIG` | Path of the config file. It replaces the built-in `/etc/portage/aimerge.json` only while that default is in effect. |
| `AIMERGE_RUNS_DIR` | Directory of run state and artifacts instead of `/var/lib/aimerge/runs`. |
| `AIMERGE_TIERS_CACHE` | Risk-tier cache file instead of `/var/lib/aimerge/tiers.json`. |
| `AIMERGE_TIERS_DIR` | Directory of operator-declared tiers; wins over the `tiers_dir` config key. |
| `AIMERGE_PROMPTS_DIR` | The only prompt-rules directory to use — no fallbacks, so a wrong value fails loudly with the checked path. |
| `AIMERGE_GENERATED_PROMPTS_DIR` | Where to save the prompt a run sent, instead of `/var/lib/aimerge/prompts`. The counterpart of `AIMERGE_PROMPTS_DIR`, which relocates the rules that are read. |
| `NO_COLOR` | Any non-empty value: no ANSI in aimerge's output and no `--color=y` injected into emerge. |
| `TERM` | `dumb` suppresses color the same way. |
| `LC_ALL`, `LC_MESSAGES`, `LANG` | Consulted in this order only when `language` is `auto`; the first non-empty value decides the language of LLM output, unknown means English. |

## Configuration reference

`/etc/portage/aimerge.json` is a single JSON **object** — no user-level file, no drop-in
directory, no key file. It is installed by the ebuild from
`/usr/share/aimerge/aimerge.json.default` with mode `0600 root:root`, and only when absent:
updating the package never rewrites your file. A missing file is not an error, every key
then keeps its built-in default. A file that is not an object, or is not valid JSON, raises
a config error naming the path — and that is where it stops: the step that needed the file
reports it (`plan enrichment skipped: aimerge: cannot parse …`) and continues on built-in
defaults, so a broken file quietly costs you the endpoint, the declared tiers and the
digests instead of failing the run. A mode that grants group or other any access produces a warning
(`chmod 600 recommended`), because the file can hold `api_key`.

Lookup order: an explicitly chosen path (API only), else `AIMERGE_CONFIG`, else
`/etc/portage/aimerge.json`. Unknown keys are ignored with
`aimerge: config: ignoring unknown key '…'`.

Warnings are part of the interface: a key that is not understood is
`aimerge: config: ignoring unknown key '<key>'`, an unknown key inside the agent section adds
the prefix (`ignoring unknown key 'agent.<sub>'`), a non-object section is
`'agent' must be a JSON object; ignoring`, a non-object color map is
`llm_colors must be a JSON object; using defaults` and a bad color name is
`llm_colors.<key>: unknown color <value>; using default <default>`. Every one of them leaves
the run going on the default for that key. A tier cache that cannot be read or parsed is
reported the same way, including `N record(s) lost`, and simply starts empty.

### Keys

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `endpoint` | string | `null` | OpenAI-compatible base URL; `/chat/completions` is appended. Without it any LLM use fails with `no LLM endpoint configured`, and features that only decorate output are skipped silently. |
| `model` | string | `null` | Provider model name sent in every request; empty becomes the literal `default`. |
| `api_key` | string | `null` | Bearer token for `Authorization`; masked in `-v` dumps. |
| `language` | string | `"auto"` | Language of LLM output. `auto` reads `LC_ALL`, `LC_MESSAGES`, `LANG`; a code (`ru`, `en`, `uk`, `de`, `fr`, `es`) or a full name also works, region suffixes are stripped (`ru_RU.UTF-8` → `Russian`), an unknown value is passed through as it is. |
| `show_digest` | bool | `true` | Print the run digest (`aimerge: run digest:` — built and installed packages, the tier picture, the path of the justifications) after a successful merge. The plan digest of the plan phase is not governed by this key. |
| `etc_update_after_build` | bool | `true` | Resolve protected `._cfg*` config files with the model after a build. Off means diffs only, no actions. The plan-phase note `IMPORTANT: config file … needs updating` is independent of this key. |
| `changelog_digest` | bool | `false` | Build the changelog digest automatically after a run that built something. Off by default because the feeds reach the network; failures never change the exit code. |
| `gh_repos` | list of strings | `[]` | `owner/repo` entries whose GitHub releases feed the changelog digest (`api.github.com`, 15 s timeout). |
| `git_urls` | list of strings | `[]` | Git URLs shallow-cloned and incrementally fetched into `/var/cache/aimerge/git` for the changelog digest. |
| `news_dir` | string | `/var/lib/eselect-news/news` | Directory of `*.news` files; the 5 newest by mtime feed the news digest. |
| `llm_colors` | object | `{"content":"cyan","reasoning":"dim","question":"yellow"}` | Colors of the three LLM output slots. A partial object is merged over the defaults; `null` or `"off"` disables a slot. |
| `tiers_dir` | string | `/etc/portage/aimerge/tiers` | Operator-declared risk tiers, one atom per line (`cat/pkg` or `=cat/pkg-version`) in a file inside a directory named by tier (`boot`…`rest` or `1`…`5`). Read-only for aimerge; every skipped line is reported with `path:line`. `AIMERGE_TIERS_DIR` wins over this key. |
| `tier_max_calls` | int ≥ 0 | `90` | Ceiling of classifier calls per plan. `0` removes that axis; if both axes are 0 the model work is unbounded and the boundary question is never asked at all. |
| `tier_max_seconds` | int ≥ 0 | `600` | Wall-clock ceiling of classifier work per plan; `0` removes that axis. |
| `tier_concurrency` | int ≥ 1 | `1` | Parallel classifier requests. Never changes a tier: routes are computed before the first call and cache writes are serialized. |
| `agent.web_access` | bool | `true` | Whether the agent may fetch web documentation while diagnosing (packages.gentoo.org, wiki.gentoo.org; https only, 128 KB cap). |

Numeric keys are validated: a bool, a non-number, a numeric **string** (`"90"`) or a value
below the floor is replaced by the default with a warning naming the key, the value and the
floor; a float is truncated. Other types are not validated — a truthy string in a boolean
key counts as true.

Accepted `llm_colors` names (anything else is rejected with a warning and the default for
that slot): `off`, `bold`, `dim`, `black`, `red`, `green`, `yellow`, `blue`, `magenta`,
`cyan`, `white`, `bright-black`, `bright-red`, `bright-green`, `bright-yellow`,
`bright-blue`, `bright-magenta`, `bright-cyan`, `bright-white`. Whether color is emitted at
all is decided by the stream being a TTY and by `NO_COLOR`/`TERM`, never by configuration.

### Deprecated and removed keys

| Old key | Now | Behaviour |
| --- | --- | --- |
| `post_run_digest` | `show_digest` | Read as an alias with a `deprecated` warning; if `show_digest` is also set the canonical key wins and the alias is ignored. |
| `etc_update_llm` | `etc_update_after_build` | Same alias rules. |
| `web_access` (flat) | `agent.web_access` | Read as an alias with a `deprecated` warning. `agent.web_access` wins over it, reported as `flat 'web_access' ignored: 'agent.web_access' wins`; the override only happens when `agent` is an object that actually contains `web_access`, so `"agent": {}` together with a flat key lets the flat key through and prints no deprecation warning. |
| `reasoning_show` | — (removed) | Ignored with a warning pointing at `-v`/`--verbose`, which is what now controls reasoning output. |

## Data layout

Everything aimerge keeps on disk, with the variable or key that relocates it, who creates
it, and what happens to it over time.

| Path | Relocated by | Created by | Contents |
| --- | --- | --- | --- |
| `/etc/portage/aimerge.json` | `AIMERGE_CONFIG` | the ebuild (mode `0600`), the operator edits it | the configuration |
| `/etc/portage/aimerge/tiers/<tier>/…` | `tiers_dir`, `AIMERGE_TIERS_DIR` | **the operator** | declared risk tiers, one atom per line; aimerge only reads it and reports every skipped line |
| `/var/lib/aimerge/tiers.json` | `AIMERGE_TIERS_CACHE` | aimerge, atomically (temp file + `os.replace`, ownership mirrored from the file it replaces) | the risk-tier cache: per package and flag-state the tier, its source, the reason, evidence and the model answer |
| `/var/lib/aimerge/runs/<run-id>.json` | `AIMERGE_RUNS_DIR` | aimerge | run state machine: argv, mode, plan, incident, protection, agent proposal, repair cycles, triage verdict, classification statistics, the changelog text, the rollback outcome and the path of the answers file. Overwritten in place; `--resume` reads the newest incomplete one |
| `/var/lib/aimerge/runs/<run-id>/plan-output.txt` | `AIMERGE_RUNS_DIR` | aimerge | the full plan-phase output with escapes stripped — the file the degraded-plan slices and the `[capped; full text: …]` banner point at |
| `/var/lib/aimerge/runs/<run-id>/tier-answers.json` | `AIMERGE_RUNS_DIR` | aimerge, once per run, and only when an endpoint answered at least one classification (a hint/declared/heuristic-only run leaves no file) | the tier justifications: per package the tier, its source, the reason, the evidence and the raw answer |
| `/var/log/aimerge/journal.jsonl` | — | aimerge (directory created on demand) | append-only journal of **verified successes only**: error fingerprint, class, cpv, context excerpt, solution, actions, run id, timestamp, what verified it and the overlay reference. Used as precedents |
| `/var/log/aimerge/decisions.log` | — | aimerge | append-only audit of every automated decision (apply/deny/decline, tier set, reason, argv, backup, undo). Written before the mutation; unwritable in noninteractive mode means no mutation |
| `/.snapshots/aimerge/<run-id>` | — | `btrfs subvolume snapshot -r /` | read-only snapshot of `/`, created when the plan contains anything at tier `≤ 4` |
| `/.snapshots/aimerge/manifest.json` | — | aimerge | registry of recovery points (run id, kind, path, packages with tiers, notes); best-effort, never fatal |
| `/var/lib/aimerge/archives/<run_id>/files.tar` + `manifest.json` | — | aimerge | fallback content archive when btrfs is unavailable or the snapshot failed: system files and configs only, `/home`, `/root`, `/var/cache`, `/var/tmp`, `/tmp` excluded |
| `/var/lib/aimerge/overlay/…` | — | aimerge | the local overlay written by the repair ladder: `<cat>/<pn>/<pn>-<pv>.ebuild`, `<cat>/files/<pv>/`, a `Manifest` whose digests aimerge computes itself, plus `registry.json` with the reason and journal reference for every copied package; `overlay.remove_package('<cpv>')` drops the entry and the ebuild and leaves `<cat>/files/<pv>`, the `Manifest` and the ebuild-side extras |
| `/etc/portage/repos.conf/aimerge.conf` | — | aimerge, on the first overlay copy | registers the overlay with portage (`location=/var/lib/aimerge/overlay`, `priority=99`, `auto-sync=false`), written together with `profiles/repo_name` and `metadata/layout.conf` before the package is copied; an existing operator file is left alone, an unwritable one is one warning plus `"registered": false` in the registry entry — the copy survives and portage does not see it until the operator registers it |
| `/var/lib/aimerge/prompts/system.json` | `AIMERGE_GENERATED_PROMPTS_DIR` | aimerge, once per process that consulted the model | the system prompt that run actually sent — the rules, the machine context and the incident-dialogue directive as assembled; one file replaced by the next run rather than one file per request, and an unwritable directory is a warning, never a failed run |
| `/usr/share/aimerge/prompts/rules/*.md` | `AIMERGE_PROMPTS_DIR` | the ebuild | the prompt rules; in a checkout `./prompts` relative to the working directory is preferred |
| `/usr/share/aimerge/aimerge.json.default` | — | the ebuild | the config template copied on first install |
| `/etc/portage/package.use`, `package.accept_keywords`, `package.mask`, `package.unmask`, `package.env`, `package.license` (or `package.<kind>/<category>` when the channel is a directory) | — | portage; aimerge appends | one line per applied action plus the audit comment `# aimerge: <date> <run-id> <reason>`; the undo of a run removes exactly those marked lines and leaves the file itself — `python3 -c "from aimerge.config_edit import remove_by_run; remove_by_run('<run-id>')"`, the command the option's wording names |
| `/etc/portage/patches/<cat>/<pn>/20-aimerge-<run-id>.diff` | — | aimerge, when the patch level of the ladder is applied | the user-patch level of the repair ladder: a patch taken from the package's own `files/` directory in the tree, with the standard audit header `# aimerge: <date> <run-id> <reason>`; the undo removes exactly the files that carry this run's header and nothing a human put there — `python3 -c "from aimerge.config_edit import remove_patches_by_run; remove_patches_by_run('<run-id>')"` |
| `/etc/portage/…/<file>` + `<file>.pre-aimerge` | — | aimerge when applying a config-file decision | the merged config file written atomically, with the previous content kept as `<file>.pre-aimerge`; the handled `._cfgNNNNN_…` file is unlinked |
| `/var/lib/portage/world` | — | portage | read repeatedly (validation, effect checks); never written directly |
| `/var/lib/portage/world.aimerge.<run-id>.bak` | — | aimerge before `emaint --fix world` | the copy the world-file repair can be undone from |
| `/var/cache/aimerge/git/<repo>` | — | aimerge | shallow clones fetched incrementally for the changelog digest |
| `/var/lib/eselect-news/news` | `news_dir` | `eselect news` | `*.news` files behind the **changelog** digest (the news digest of a run comes from `eselect news`); the files are read-only for aimerge |
| `/var/cache/portage/glsa/index-cache` | — | `glsa-check` | GLSA index; only file names are read |
| `/var/tmp/portage/<cpv>/temp/*.log`, `/var/log/portage`, `/var/lib/portage` | — | portage | build logs and state, read through the tool sandbox (its jail roots, plus the run's artifact directory while a plan is analyzed) |
| `/run/systemd/system`, `/proc/1/comm` | — | the system | the init-system check and the machine context of the prompt |
| `/usr/share/doc`, `/usr/share/man` | — | the system | local documentation read while resolving a protected config file (at most 4 files, 4000 characters each) |

Retention and ownership:

- **Never pruned by the program**: the run directory with its artifacts, the journal, the
  decision log, the tier cache, `/var/cache/aimerge/git`, the world backups and every
  `.pre-aimerge` file. Cleanup is a deliberate operator action.
- **Deleted after a successful merge**: the recovery point of that run (snapshot or
  archive) and its registry entry. On a failure or an interrupt the point is kept and its
  path is printed; `aimerge --rollback` lists what is on disk, including points whose
  registry entry is missing, and restores them.
- **Operator-owned, read-only for aimerge**: `/etc/portage/aimerge/tiers`, the news
  directory, the GLSA index cache and the installed prompt rules. aimerge writes nothing
  there and complains out loud when it cannot read them.
- **Written only through the consent and audit path**: the `package.*` channels, user
  patches under `/etc/portage/patches`, the overlay (and its registration in
  `/etc/portage/repos.conf`), protected config files and the world-file repair. Every one
  of them is announced before execution and recorded in the decision log.

## Development and credits

This project was developed with **opencode** together with **OpenSpec**: the specifications
under `openspec/specs/` are the behavior contract, `openspec/changes/` holds the change
proposals that produced the code, and `DECISIONS.md` records the decisions taken in those
development sessions. The current documentation, specifications and code comments are written in
English; the only localized runtime strings are the deliberate bilingual layer described in
`DECISIONS.md`, and service console lines stay English at any `language` setting.
Released under GPL-3.0-or-later.
