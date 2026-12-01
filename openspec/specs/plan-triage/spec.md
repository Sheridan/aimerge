# plan-triage Specification

## Purpose
Detection of a degraded plan on a successful plan phase, keeping the full output text and slicing
it into the prompt, the triage verdict in the digest call, the advisory report in `--pretend` and
the report in mutating modes.

## Requirements

### Requirement: Degraded plan detection at code 0
After the plan phase (`--pretend`, including the internal pretend for `--ask`) with exit code 0
aimerge SHALL deterministically scan the plan-phase output for degradation signs and issue a
"clean"/"degraded" verdict without any LLM involvement. Signs: emerge severity channel lines
(`!!!`, `WARNING:`, ` * IMPORTANT:`), evidence of problem structure (`conflicts with`,
`required by`, `masked by:` blocks), and form flags — an update request (`-u`/`-D`/`-N`) with zero
plan size. The verdict and the list of findings SHALL be available regardless of LLM availability.

#### Scenario: Empty plan on an update request
- **WHEN** `aimerge @world -uDN ... -av` finishes the plan phase with `Total: 0 packages` and code 0
- **THEN** the verdict is "degraded", the run is not counted as a successful plan without an explanation

#### Scenario: Skips with conflicts and masks
- **WHEN** the plan-phase output contains `WARNING: ... skipped due to a dependency conflict` or `masked by: ~amd64 keyword`
- **THEN** each such line becomes a finding with the offending package and a quote of the evidence

#### Scenario: Clean plan
- **WHEN** the plan phase finished with code 0, and severity markers and form flags are absent
- **THEN** the verdict is "clean", the streams' behaviour does not differ from the current one

#### Scenario: Degradation without an LLM
- **WHEN** the LLM endpoint is not configured or the digest call failed, and the plan is degraded
- **THEN** the "degraded" verdict and the report over the findings still happen, only the LLM summary is missing

### Requirement: Full output text is a run artifact, the prompt gets a slice
The plan phase SHALL save the full output (stdout+stderr, ANSI stripped) as a file in the run
directory. LLM prompts SHALL receive a deterministic severity slice: severity channel lines,
adjacent evidence blocks, plan summary lines; the slice is capped at a fixed volume (on the order
of a few kilobytes) with a truncation banner, and the prompt size does not depend linearly on the
output size. The agent SHALL get access to the full text via sandbox file tools, and a
"degraded plan" class incident — a reference to the full file, not a truncated stderr tail.

#### Scenario: Large USE sheets do not enter the prompt
- **WHEN** the plan-phase output contains hundreds of package blocks with USE flags and a few problem lines
- **THEN** the slice contains the problem lines with evidence and the summary, USE lines outside problem blocks are not in the slice, and the slice is marked as capped on overflow

#### Scenario: The agent reads the original
- **WHEN** the degraded-plan analysis agent looks for context around a `masked by:` line
- **THEN** the file search tool over the run files returns the original lines from the full text, including those that did not make it into the slice

### Requirement: Triage in the digest call
The existing LLM plan-summary call SHALL receive the severity slice together with the digest and
return, alongside the summary, a typed list of findings (problem kind, package/atom, evidence).
The output schema SHALL be validated; on a parse error the summary is considered unavailable, and
the detector and the stream are unaffected. A new separate LLM call for triage is NOT introduced.

#### Scenario: Findings from the slice
- **WHEN** the slice contains an edk2-bin/qemu conflict and a jemalloc mask, and the digest call succeeds
- **THEN** the response contains the summary and findings pointing at `app-container/edk2-bin`/`dev-libs/jemalloc` with quotes

#### Scenario: Uncontrolled model output
- **WHEN** the model returned a response that does not parse against the schema
- **THEN** the summary is omitted as today, and the degradation detector and the printing of findings from the deterministic slice still happened

### Requirement: Advisory report in --pretend
On a "degraded" verdict in `--pretend` mode aimerge SHALL print a report: the gist of each finding,
which packages will NOT enter the merge and why, candidate actions from the whitelist with the
edit texts. The report asks no questions, performs no actions, and does not change the plan-phase
exit code. A deep read-only agent analysis SHALL start only on a "degraded" verdict; on "clean"
the plan-phase cost does not differ from the current one.

#### Scenario: Live yazi/jemalloc case
- **WHEN** `aimerge -uDN @world -av` shows yazi skipped due to `>=dev-libs/jemalloc-5.3.1:=`, masked by `~amd64`
- **THEN** the report names the package, the dependency, the mask and the candidate line `=dev-libs/jemalloc-5.4.0-r2 ~amd64` for `package.accept_keywords` with a note that it "is applied when running without -p"

#### Scenario: Analysis without questions
- **WHEN** a degraded plan is handled in `--pretend`
- **THEN** no question is asked to the operator during the entire run, and system files are unchanged

#### Scenario: No optional promises
- **WHEN** a `--pretend` report includes a fix that the current version's apply channel cannot perform
- **THEN** it is not in the list of executable actions and is described on a separate report line as not executable by the system

### Requirement: Report in mutating modes before questions
In modes without `--pretend` (plain and `--ask`) on a "degraded" verdict aimerge SHALL print the
same report immediately after the plan-phase digest, before any continuation questions and before
the restore point is created. The existing semantics of questions, protect and merge are preserved
unchanged in this change.

#### Scenario: Degradation with --ask
- **WHEN** `aimerge -a @world -uDN` got a degraded plan
- **THEN** the findings report is shown first, then the regular continuation question is asked; "y" still performs the merge without any fixes
