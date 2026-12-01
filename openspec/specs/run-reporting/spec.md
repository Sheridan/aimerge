# run-reporting Specification

## Purpose
Informational enrichment of aimerge's work: enrich for the plan phases (`-p`/`-a` with time
estimates and a digest), automatic doctor on world/system, the post-run digest and the
changelog digest of built packages.

## Requirements

### Requirement: Enrich for pretend/ask
With the `--pretend`/`--ask` flags aimerge SHALL print emerge's regular output unchanged and
add enrichment: a deterministic core (genlop estimate, the plan distributed over risk
tiers) and an LLM summary of the plan. Core lines and the LLM summary text SHALL name risk
tiers by the names from the risk-tiers dictionary, not numbers. Core values are printed
unchanged; with an unconfigured endpoint or an LLM failure the summary SHALL be omitted
without interrupting the plan phase. The final continue prompt SHALL be asked by aimerge
only with `--ask` without `--pretend`.

#### Scenario: Pretend with an estimate
- **WHEN** `aimerge -p sys-devel/gcc` is run
- **THEN** after emerge's list, a time estimate and a digest of changes are shown

#### Scenario: Ask with a confirmation
- **WHEN** `aimerge -a @world` is run
- **THEN** after emerge's output with enrichment aimerge asked "Proceed?", on "y" the
  installation continued

#### Scenario: An LLM summary on top of the core
- **WHEN** the LLM endpoint is configured and the plan is built
- **THEN** after the core lines (distribution by tier names, genlop estimate) an LLM summary
  is shown, and the core values are printed unchanged

#### Scenario: Without an endpoint — only the core
- **WHEN** the LLM endpoint is not configured and `aimerge -p app-editors/vim` is run
- **THEN** the deterministic core is shown, the LLM block is absent, there are no warnings,
  the continue prompt is asked as usual

#### Scenario: An LLM failure does not break the plan
- **WHEN** the LLM summary call finished with an error or a timeout
- **THEN** the core lines are shown, the plan phase continues, "Proceed?" is asked

#### Scenario: Ask with pretend does not ask
- **WHEN** `aimerge -a -p @world` is run
- **THEN** the enriched pretend output is shown, no question is asked, no install run was
  performed

#### Scenario: The severity slice reaches the model
- **WHEN** the plan phase left severity lines in its output (spec plan-triage)
- **THEN** they are part of the LLM summary's input, not only of the deterministic core

#### Scenario: A summary of a degraded plan
- **WHEN** the plan phase returned `Total: 0 packages` for an update request with skips
  (conflict, mask)
- **THEN** the LLM summary names the skipped packages and the reason for each skip instead
  of "No packages are listed in the plan"

#### Scenario: Tiers in the digest are named in words
- **WHEN** the plan contains packages of the `boot` and `rest` tiers
- **THEN** the distribution lines are headed by these names, no tier number appears in the
  line

### Requirement: Automatic doctor
When building world/system or doing a bulk world update aimerge SHALL automatically run a
preflight: a resolver dry-run, risk-tiering of the merge list, warnings about critical
packages and a total time estimate; warnings SHALL name the risk tier by name. The preflight
runs in any launch mode — including a plain launch without `--pretend`/`--ask`, before
merges begin; it is not a separate doctor command.

#### Scenario: Doctor on world
- **WHEN** `aimerge -uDN @world` is started with a `boot`-tier package in the plan
- **THEN** before merges begin a doctor report is shown with a warning in which the tier is
  named `boot`

#### Scenario: Plain launch without flags
- **WHEN** `aimerge -uDN @world` is started without `--pretend`/`--ask`
- **THEN** the doctor report is shown before the confirmation and the start of merging,
  stdout contains only emerge's output

#### Scenario: A single rest-tier package
- **WHEN** `aimerge app-editors/vim` is started
- **THEN** the doctor report is not shown

### Requirement: Post-run digest
With the config option enabled aimerge SHALL show a digest after completion: what was
built/installed and what actions the agent performed. The digest SHALL indicate where the
level justifications of analyzed packages are kept, if they were collected in this run.
When the run applied repairs the digest SHALL list them with the undo wording of each channel it
wrote to, and that wording SHALL be shown even with the option disabled when the run left changes
and had no recovery point.

#### Scenario: The digest is shown
- **WHEN** the digest option is enabled and the run changed 5 packages with one agent
  intervention
- **THEN** a digest of 5 packages and a description of the intervention are shown

#### Scenario: Justifications nearby
- **WHEN** the digest shows packages analyzed by tier
- **THEN** it names the path to the file with the justifications of those levels

#### Scenario: Applied repairs are listed with their undo
- **WHEN** a run applied a `package.*` edit and a user patch and the digest option is enabled
- **THEN** the digest names both repairs and repeats the undo wording of each of the two channels,
  with the id of the run that wrote them

#### Scenario: Undo without a safety net
- **WHEN** the digest option is disabled, the run applied a repair and created no recovery point
- **THEN** the undo wording of the channel it wrote to is still shown on stderr, and no other part
  of the digest appears

#### Scenario: A run that changed nothing promises no undo
- **WHEN** a run applied no repair
- **THEN** neither the digest nor any other line names an undo command for it

### Requirement: Changelog digest of built packages

With the option enabled aimerge SHALL, for built packages, extract the changelog from local
sources (news, GLESA, USE diffs) and external ones: release changelogs on GitHub/analogues,
commits and merge records of the project's git repository; the LLM SHALL pick the most
important and notable items. The digest SHALL be printed as plain text and saved in the
report of the corresponding run; the manual invocation `--changelog` SHALL remain
functional.

#### Scenario: Changelog from releases
- **WHEN** a package has GitHub releases and the option is enabled
- **THEN** the changelog digest contains the key changes between the old and the new version

#### Scenario: Source unavailable
- **WHEN** a package has no available changelog source
- **THEN** the digest states the absence of a changelog, no error is raised

#### Scenario: Digest in the run report
- **WHEN** a changelog digest is built during a run
- **THEN** the digest text is saved in that run's report alongside its other data

### Requirement: Automatic changelog digest after a run

After a successful run in which packages were built, with the `changelog_digest` option
enabled, aimerge SHALL automatically build and print the changelog digest of those packages
and save it in the run report; with an unconfigured LLM endpoint the digest SHALL degrade to
a raw list of the collected events; with the option disabled the automatic changelog digest
SHALL NOT run and SHALL NOT create network accesses.

#### Scenario: Automatic invocation after an update
- **WHEN** the `changelog_digest` option is enabled and `aimerge -uDN @world` finished
  successfully
- **THEN** after the run digest a changelog digest is printed, no separate command was
  needed

#### Scenario: Quiet by default
- **WHEN** the `changelog_digest` option is not configured and the run finished
  successfully
- **THEN** no changelog digest is built, there are no external accesses, the run's output
  is unchanged

#### Scenario: Without an endpoint — a raw list
- **WHEN** the option is enabled, the LLM endpoint is not configured and the run built
  successfully
- **THEN** a raw list of available changelog events is printed without LLM selection,
  without an error

#### Scenario: A digest failure does not spoil the run
- **WHEN** an unhandled exception occurred while building the changelog digest
- **THEN** the run's exit code is unchanged, a warning is printed to stderr

### Requirement: Plan queue — packages actually scheduled for merge

aimerge SHALL build the merge queue from `--pretend` output for any status letters in
the ebuild line's bracket (`~`, `*`, `-` and onwards). The fallback resolver SHALL be called
with the same user argv that emerge received (without `--nodeps`), and yield exactly the
packages scheduled for merge — the same list that `emerge -p` would show with those argv. An
empty queue SHALL be recorded only when there is nothing to merge; with an unavailable
resolver the queue is unavailable, not empty.

#### Scenario: Updates with status letters reach the queue

- **WHEN** the pretend output contains
  `[ebuild     U ~] dev-libs/jemalloc-5.4.0-r2  USE=...` and
  `[ebuild     U ~] app-misc/yazi-26.9.1`
- **THEN** the plan queue is exactly these two packages; the digest and consent menu show 2
  packages, not "0 package(s)"

#### Scenario: The fallback resolver yields the same list as pretend

- **WHEN** the pretend output did not parse and the plan is rebuilt by the resolver from the
  same user argv
- **THEN** the queue contains only packages scheduled for merge (already-installed
  dependencies — no); the count matches what `emerge -p` would show with those argv

#### Scenario: An unavailable plan does not pretend to be empty

- **WHEN** the fallback resolver could not build a plan (portage unavailable, resolution
  failed)
- **THEN** the queue is recorded as unavailable (not `0 package(s)`)

### Requirement: Unanalyzed packages do not become doctor warnings
Packages whose tier came only from the conservative fallback (were not analyzed:
call ceiling or an unavailable model) SHALL NOT be listed by name in the doctor report: the
report SHALL state their number and say that this is a default value, not a finding about
each of them. Analyzed packages of a critical tier SHALL still be named, and the total time
estimate SHALL count the whole plan.

#### Scenario: Unanalyzed packages do not cry out one by one
- **WHEN** of 686 plan packages 450 got `boot` as conservative fallback and 7 `boot`-tier
  packages were analyzed
- **THEN** the seven analyzed ones are named individually, the rest are collapsed into one
  line with their count and an explanation that the tier is fail-closed, not a warning about
  each package

#### Scenario: A warning does not disappear silently
- **WHEN** the plan has no analyzed package stricter than `rest`, but there are unanalyzed
  ones
- **THEN** the report is not empty: it names the number of unanalyzed packages and their
  tier — silence would mean a safe plan

### Requirement: Level justifications as a run artifact
The aggregate of classification answers SHALL be saved as a standalone file next to
the other run artifacts and be machine-readable (JSON). The run report and the changelog
digest SHALL reference this file rather than embed it in full. A run without an aggregate
(an old run, a run without classification) SHALL be readable without an error and without
signs of a corrupted report.

#### Scenario: The aggregate survives the run
- **WHEN** a run with classification has finished
- **THEN** the level justifications JSON file lies in the run directory, readable
  independently of the run's state

#### Scenario: The report references, not retells
- **WHEN** the run report and the changelog digest are formed
- **THEN** both point to the path of the justifications file; the full justification text is
  not duplicated in the report

#### Scenario: An old run reads
- **WHEN** the report of a run recorded before the justifications file existed is opened
- **THEN** the report is shown, the missing file is not an error and does not change the
  exit code

### Requirement: Manual changelog invocation fails soft

The manual `--changelog` invocation SHALL report a failed digest as a single error line on stderr
and exit with the generic failure code, without a traceback, when the endpoint is unreachable or
returns an error, or when the local sources cannot be read. A successful digest SHALL be printed
to stdout as before, and the automatic digest after a run SHALL keep degrading to a warning with
the run's own exit code.

#### Scenario: Unreachable endpoint
- **WHEN** `--changelog` is invoked while the configured endpoint does not answer
- **THEN** stderr carries one `aimerge:` error line naming the cause, no traceback is printed, and
  the process exits with the generic failure code

#### Scenario: Digest succeeds
- **WHEN** `--changelog` is invoked with a reachable endpoint or with usable local sources
- **THEN** the digest is printed and the exit code is 0

#### Scenario: Automatic digest still only warns
- **WHEN** a successful run with `changelog_digest` enabled cannot build the digest
- **THEN** stderr gets a warning, the digest is simply absent from the run report, and the exit code
  of the run is the one the merge produced
