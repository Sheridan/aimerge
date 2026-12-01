# progress-logging Specification

## Purpose

Defines how aimerge makes the application's current activity visible: which activity lines
are printed by default, what `-v`/`--verbose` adds, and how these lines are compatible with
emerge streams, console-output and the secret requirements.

## Requirements

### Requirement: Announcement of significant actions by default

Before each significant action aimerge SHALL write one line to stderr with the prefix
`aimerge: ` describing what is happening: launching an external command with the full argv;
a call to the LLM (model, number of messages, presence of tools); agent-loop tool-calls
with arguments; a web request with URL. Activity lines SHALL not touch stdout or exit codes.

#### Scenario: Live run is visible

- **WHEN** `aimerge -a app-editors/vim` is run without `-v` with a configured endpoint
- **THEN** stderr shows lines about launching emerge with argv and about sending the request to the LLM before its result appeared

#### Scenario: Tool-call is visible

- **WHEN** during agent analysis the model invokes `pretend_emerge` or `grep_log`
- **THEN** before the tool executes, a line with its name and arguments is printed to stderr

#### Scenario: stdout is unaffected

- **WHEN** a regular merge run with activity writes its stdout to a file
- **THEN** the file contains only emerge's output unchanged, all activity lines are in stderr

#### Scenario: Quiet modes are not silent

- **WHEN** the run is executed in `--pretend` or `--noninteractive` mode
- **THEN** activity lines are printed to stderr as usual

### Requirement: Detailed logs with -v

With `-v`/`--verbose` (including short-option clusters) aimerge SHALL additionally print to stderr
the body of each request to the endpoint as a human-readable block (see "Human-readable request
dump") rather than serialized JSON, with the call duration. The block SHALL be printed before the
call result, each truncation marked with a badge stating the original size (a per-field cap and a
whole-block cap). The flag SHALL reach emerge unchanged; without `-v` the body SHALL NOT be
printed.

#### Scenario: Request is shown

- **WHEN** `aimerge -av ...` is run with a configured endpoint
- **THEN** before the result of each LLM call a human-readable request block is printed to
  stderr (with a truncation badge on overflow), without errors or warnings

#### Scenario: Raw JSON absent from the dump

- **WHEN** a dump of any request is printed with `-v`
- **THEN** no dump line is a serialized JSON object or array and the text contains no escaped
  quotes of the form `\"`

#### Scenario: Truncation is visible

- **WHEN** a long message field or the whole block exceed their cap
- **THEN** the truncated place is marked with a badge stating the original number of
  characters, the cut-off does not look like the full text

#### Scenario: No bodies without -v

- **WHEN** `aimerge -a ...` is run without `-v`
- **THEN** stderr contains only short announcement lines, no request dumps

### Requirement: Secret and noise discipline

Activity lines and verbose dumps SHALL NOT contain the API key, the `Authorization` header
or other authentication material; values overlapping with the key SHALL be masked. Trivial
read-only environment probes (`findmnt`, reading `/proc`) SHALL NOT produce activity lines.
The styling of activity lines SHALL follow console-output: informational style without a
color accent, fully plain in a pipe.

#### Scenario: The key does not leak

- **WHEN** `-v` is run with `api_key` in the config
- **THEN** no stderr dump contains the key value or the Authorization header

#### Scenario: Environment probes are silent

- **WHEN** machine-context collection runs `findmnt` and reads `/proc/1/comm`
- **THEN** there are no activity lines about those commands

#### Scenario: Pipe without escape codes

- **WHEN** the run's stderr is redirected to a file
- **THEN** activity lines contain no ANSI escape codes

### Requirement: Human-readable request dump

Each request dump line SHALL go to stderr with the prefix `aimerge: ` and SHALL describe the
content in words: a header with the call parameters, then one block per message (ordinal
number, role, size, text preview), assistant tool-calls — by name and arguments, tool
results — as a separate block, tools — as a list with descriptions. Nested and unknown
payload fields SHALL be printed as indented `key=value` pairs; JSON syntax is not used in
dump lines.

#### Scenario: Call header

- **WHEN** a request dump is printed with `-v`
- **THEN** the first line of the block states the model, temperature, number of messages and
  number of tools, plus the total size of the request body

#### Scenario: One block per message

- **WHEN** the request contains a system prompt, user text and history
- **THEN** each message occupies its own line of the form "№ · role · N characters ·
  preview", multi-line content is collapsed into one line without losing the volume indicator

#### Scenario: Tool-call is visible as a command

- **WHEN** the request history contains an assistant reply with tool-calls
- **THEN** each is shown as a line with the tool name and its arguments as `key=value`,
  without a JSON wrapper and without Base64/escaping

#### Scenario: Tool result is collapsed

- **WHEN** the request contains a tool result thousands of characters long
- **THEN** the line contains the tool name (or the call identifier), the size and a preview
  of the beginning, not the whole result text

#### Scenario: Tools are listed

- **WHEN** the request passes a set of tools
- **THEN** after the messages a tool list is printed, one line per tool: name and description
  (with a truncation badge for a long description)

#### Scenario: Unknown field does not turn into JSON

- **WHEN** a field unknown to the dump formatter appears in the payload (a nested object or array)
- **THEN** it is shown as indented `key=value` pairs (for an array — with the element index)
  and is not printed as serialized JSON

#### Scenario: The dump does not disturb the run environment

- **WHEN** the stderr of a `-v` run is redirected to a file (or `NO_COLOR` is set)
- **THEN** dump lines are fully plain, without ANSI escape codes, emerge stdout and exit
  codes are unaffected

### Requirement: Plan risk-tiering progress
Before the risk-tier classification loop aimerge SHALL print an estimate to stderr: the
number of plan packages, the number of packages without a ready cache entry and an estimated
time to analyse them. For each package analysed by a model call, a progress line with the
position in the loop SHALL be printed; activity lines SHALL not touch emerge stdout or exit
codes. A full cache hit SHALL NOT produce progress lines.

#### Scenario: Long loop is visible from the start
- **WHEN** the plan contains 145 packages, 127 of them without a cache entry, and the endpoint is configured
- **THEN** before the first model call an estimate is printed (145 packages, 127 without cache, a time estimate), then each classification is marked with a position like `3/127` and the package name

#### Scenario: Cache closed the plan silently
- **WHEN** all plan packages are already classified in the cache
- **THEN** there are no classification progress lines, the estimate does not promise model work

#### Scenario: Model unavailable — estimate does not lie
- **WHEN** the endpoint is not configured or classification runs on deterministic hints
- **THEN** the estimate and classification progress lines are not printed, the conservative fallback works as before

#### Scenario: Mutating run stdout is clean
- **WHEN** a regular (non-pretend) run with a long classification loop writes its stdout to a file
- **THEN** the file contains only emerge's output, the estimate and progress are in stderr

### Requirement: Estimate distinguishes analysis methods
The analysis estimate SHALL show how the plan will be closed: how many packages are already
closed by an operator declaration, a hint, the cache and the layer, how many the model will
analyse and how many will not fit within the call ceiling. The promised time SHALL refer only
to the packages the model will actually analyse. If the ceiling triggered, the run summary
SHALL contain the number of packages not analysed by the model.

#### Scenario: Operator-declared is not promised to the model
- **WHEN** 30 of the plan's 674 packages are declared in `/etc/portage/aimerge/tiers`
- **THEN** the estimate assigns them neither to model analysis nor to unanalysed ones: they are closed before the loop, and in the digest their method is `declared`

#### Scenario: Partial analysis is visible in the estimate
- **WHEN** of the plan's 674 packages the layer closes 405, the model analyses 90 and the rest do not fit within the ceiling
- **THEN** the estimate names each part, and the promised time is attributed only to the packages the model will actually analyse

#### Scenario: Unanalysed are visible in the summary
- **WHEN** the call ceiling triggered in the middle of the loop
- **THEN** the run summary contains the number of packages that received a conservative tier instead of analysis, not only the tier distribution

### Requirement: Preliminary analysis summary
When the analysis budget boundary is reached, aimerge SHALL print a preliminary summary to
stderr: the distribution by tiers of what has already been analysed (by tier names), the
number of analysed and remaining packages and the time spent. The summary SHALL be printed
both where the operator is asked a question and where they are not — the operator SHALL NOT
learn about an under-explored plan from a silent conservative tier.

#### Scenario: Under-explored plan is visible without a question
- **WHEN** the budget boundary is reached in `--noninteractive`
- **THEN** the preliminary distribution and the number of unanalysed packages are printed to stderr, there are no questions

#### Scenario: Summary is named by tier names
- **WHEN** of the analysed packages two have tier `boot`, five — `display`, eighty-three — `rest`
- **THEN** the preliminary summary names the levels by their dictionary names, not numbers and not the word "tier"
