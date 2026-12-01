# console-output Specification

## Purpose

Defines how aimerge styles text output in the terminal: when to enable color, with what to color its own messages and LLM blocks, and how it guarantees clean text at the LLM input.

## Requirements

### Requirement: Environment-based color enablement
aimerge SHALL add ANSI codes to its own output only when the target stream is a TTY, the `NO_COLOR` variable is unset and `TERM` is not `dumb`. On redirect into a pipe/file, in CI and under `NO_COLOR` its own output SHALL be fully plain without any escape codes; no configuration override of this rule exists.

#### Scenario: Color terminal
- **WHEN** aimerge writes an error message to a TTY without `NO_COLOR`
- **THEN** the message contains ANSI codes

#### Scenario: Capture in a pipe
- **WHEN** aimerge output is redirected into a file or pipe
- **THEN** the output stream contains not a single ANSI escape code from aimerge

#### Scenario: NO_COLOR
- **WHEN** run in a TTY with the `NO_COLOR` variable set
- **THEN** aimerge's own output is plain

#### Scenario: Emerge's own coloring is untouched
- **WHEN** emerge itself prints colored lines into a captured stream
- **THEN** aimerge passes those lines to stdout unchanged, adding and removing no codes

### Requirement: Fixed palette for own messages
aimerge SHALL color its own messages with a fixed palette that is not configurable:
errors — red, warnings — yellow, a successful summary — green; risk-tier lines in the plan
digest and the doctor report — a gradient from red (tier `boot`) to muted (highest tier
`rest`), the gradient chosen by the tier's ordinal number while the line is labeled with its
name; added and removed lines of config diffs — green and red; the confirmation question —
with emphasis; the styling of decision-choice blocks and finding-type tags — fixed slots of
the corresponding requirements.

#### Scenario: Tier gradient in the digest
- **WHEN** the plan contains packages of tiers `boot` and `rest` and output goes to a TTY
- **THEN** the `boot` line is colored red, the `rest` line muted, the difference distinguishable
  without reading the text

#### Scenario: Error differs from information
- **WHEN** an error message and an informational message are printed to a TTY at the same time
- **THEN** the error message is red, the informational one has no color accent

#### Scenario: Color does not depend on the line label
- **WHEN** the output language is changed and the tier line is labeled with a localized label
- **THEN** the line's color is the same as with the canonical name: the gradient is defined by
  the tier, not by the label text

### Requirement: LLM block coloring with configurable colors
All user-facing LLM output (model replies in the tool loop, the agent proposal, changelog-digest) SHALL be styled uniformly: main text, reasoning and question lines are colored with colors from the `llm_colors` config option (reasoning — dimmer than the main text); when the option is absent — with built-in defaults. Control of reasoning display via the `-v` flag does not change: color neither enables nor hides reasoning.

#### Scenario: Proposal in a TTY
- **WHEN** the agent proposal is printed to a TTY and `llm_colors` is configured
- **THEN** the proposal text is colored with the configured color

#### Scenario: Option not set
- **WHEN** `llm_colors` is absent from the config and output goes to a TTY
- **THEN** LLM blocks are colored with the default palette, no warnings

#### Scenario: Reasoning is dimmer than text
- **WHEN** reasoning and the main reply are printed with `-v` in a TTY
- **THEN** reasoning is visually dimmer than the main text

### Requirement: Highlighting of LLM question lines
aimerge SHALL color lines starting with the `QUESTION:` marker in LLM output blocks with a separate color from `llm_colors`, keeping the marker itself visible. Lines without the marker are not eligible for the question color.

#### Scenario: Question in proposal
- **WHEN** the proposal text contains the line "QUESTION: which init do you use?"
- **THEN** that line is colored with the question color, the rest — with the main text color

### Requirement: ANSI-clean LLM input
aimerge SHALL strip all ANSI escape codes from emerge and journalctl output text before passing it to the LLM: in the incident description and in the results of tools that run external commands. The post-run digest SHALL recognize installed-package lines even in colored emerge output.

#### Scenario: Colored output in the incident
- **WHEN** the failing emerge output contained ANSI codes
- **THEN** the incident JSON sent to the model contains no escape codes

#### Scenario: Digest on live colored emerge
- **WHEN** a successful run produced colored `[ebuild` lines
- **THEN** the post-run digest lists the installed packages, not "nothing"

### Requirement: Plain text in displayed LLM text
All prompts whose reply is shown to the user (agent, changelog-digest, etc decisions) SHALL explicitly require plain text without markdown markup from the model. aimerge SHALL NOT render markdown and SHALL NOT clean it from the reply after the fact.

#### Scenario: Directive in the agent prompt
- **WHEN** the agent or changelog-digest system prompt is assembled
- **THEN** it contains the requirement of a plain-text reply without markdown

#### Scenario: Markdown came back anyway
- **WHEN** the model ignored the directive and returned `**bold**`
- **THEN** the text is printed as is, without escaping and without loss of content

### Requirement: Emerge coloring through output capture
Since emerge is launched with captured stdout and portage in auto mode does not see a TTY, aimerge SHALL insert the `--color=y` flag into the emerge command when its own stdout supports color (TTY, `NO_COLOR` unset, `TERM != dumb`). If the user explicitly set `--color` in emerge arguments, no insertion is made. Emerge's own output is still passed through unchanged.

#### Scenario: Color terminal
- **WHEN** aimerge runs emerge with colored stdout and the user did not set `--color`
- **THEN** the emerge command contains `--color=y`, and emerge's colored lines reach the terminal unchanged

#### Scenario: Pipe and NO_COLOR
- **WHEN** aimerge stdout is a pipe or `NO_COLOR` is set
- **THEN** `--color=y` is not inserted and there are no colored emerge lines in the output

#### Scenario: User --color is not overridden
- **WHEN** the user passed `--color=n` (or another value) in emerge arguments
- **THEN** aimerge passes emerge exactly those arguments without its own insertion

### Requirement: Tolerant decoding of emerge output

When capturing emerge output, aimerge SHALL decode emerge's stdout and stderr bytes with a "replace instead of fail" policy: bytes not decodable to the console encoding are replaced with the replacement character rather than aborting the run with a decoding error. The captured text SHALL contain no surrogate characters and SHALL be usable for writing the report and passing to the LLM without encoding errors; the emerge exit code is returned regardless of the output content.

#### Scenario: Non-UTF-8 in a file name
- **WHEN** emerge writes to the captured stream a message with a byte that is not valid UTF-8
- **THEN** the output continues, the undecodable byte is replaced with the replacement character, the run completes with emerge's regular exit code

#### Scenario: Report survives garbage in the output
- **WHEN** a failing run with undecodable bytes reaches report writing
- **THEN** the report is written completely, writing is not aborted by an encoding error

#### Scenario: Valid output is unaffected
- **WHEN** emerge output fully decodes to the console encoding
- **THEN** the text is passed unchanged, no replacements introduced

#### Scenario: Coloring passthrough is not cancelled
- **WHEN** emerge's ANSI lines fully decode to the console encoding
- **THEN** they are passed unchanged — tolerant decoding is not a reason to filter or escape the output

### Requirement: Separation of emerge stdout and stderr under capture

When running emerge with captured output, aimerge SHALL route emerge's stdout lines to its own stdout and emerge's stderr lines to its own stderr, unchanged byte for byte (including emerge's ANSI codes). aimerge stdout SHALL contain only emerge stdout: emerge stderr lines SHALL NOT appear in it. For incident and enrichment needs aimerge SHALL keep a combined buffer of both sides; the order of lines from different streams in this buffer is not normalized.

#### Scenario: stderr does not leak into stdout
- **WHEN** emerge in a captured run writes distinguishable lines to stdout and stderr, and aimerge stdout is redirected to a file
- **THEN** the file contains only emerge stdout lines; emerge stderr lines are absent

#### Scenario: stderr reaches stderr
- **WHEN** emerge writes a warning to stderr under `aimerge -av 1>/dev/null`
- **THEN** the warning is visible in aimerge stderr unchanged

#### Scenario: Incident buffer is complete
- **WHEN** a failing run printed text to both emerge streams
- **THEN** the incident description and enrichment contain lines from both sides, the emerge exit code is unchanged

#### Scenario: ANSI in stderr is preserved
- **WHEN** colored emerge output contains ANSI codes in stderr lines and output goes to a color TTY
- **THEN** those ANSI codes are passed to aimerge stderr unchanged (coloring is console-output policy regarding non-escaped emerge output)

### Requirement: Highlighting of decision-choice blocks

Each numbered decision-choice block of aimerge (the operator's question to the agent, the consent-
dialog option menu and the gate) SHALL be visually separated: a blank line and a banner before the
block's lines, a blank line after. In a color terminal the block's content SHALL be colored
yellow, the choice digits green. The banner and blank lines are preserved in plain mode without
escape codes. The block colors do not depend on `llm_colors`.

#### Scenario: Consent menu in a TTY
- **WHEN** the consent menu with options is shown in a TTY
- **THEN** the banner and option lines are yellow, the digits `[1]`, `[2]` are green, the block is
  separated by a blank line from the preceding text

#### Scenario: Operator question
- **WHEN** a question with numbered options is printed to the operator in a TTY
- **THEN** the option lines are yellow, the digits `1.`, `2.` are green, the question text itself
  keeps the question color from `llm_colors`

#### Scenario: Pipe without codes
- **WHEN** a decision-choice menu is redirected to a file
- **THEN** the banner and blank separator lines are in place, there are no escape codes in the file

#### Scenario: Config does not override the menu
- **WHEN** the menu is printed in a TTY with `llm_colors` configured with `content=off`
- **THEN** the block stays yellow, the digits — green

### Requirement: Color scale of finding-type importance
Finding-type tags in the plan-triage advisory report (`[{kind}]`) and kind tokens of finding
lines in the post-run digest SHALL be colored with a fixed scale: red — `severity`,
`dep-conflict`, `conflict`, `empty-update`; yellow — `masked`, `dep-required`,
`config-updating`, `world-file`; cyan — `important`, `warning`; other types — without color.
Only the type token is colored, not the finding text. The scale is not configurable.

#### Scenario: Severity is visible at once
- **WHEN** a degraded-plan report with `[severity]` and `[important]` findings is printed in a TTY
- **THEN** the `[severity]` tag is red, the `[important]` tag is cyan, importance is distinguishable without reading the text

#### Scenario: Token in the digest
- **WHEN** a finding of kind `masked` is printed in the post-run digest
- **THEN** its kind token is yellow, the rest of the line keeps the digest color

#### Scenario: Unknown type
- **WHEN** a finding has a type missing from the scale (for example `other`)
- **THEN** its token is printed without color, no errors

#### Scenario: Report in a pipe
- **WHEN** the triage advisory report is redirected to a file
- **THEN** the `[{kind}]` tags are in place, no escape codes

### Requirement: Service console text is English
Every service line aimerge prints itself — run announcements, selection lines, warnings,
banners, error text and path hints — SHALL be English regardless of the configured
`language`. Only LLM-authored text and the declared bilingual layer of prompts, tier labels
and reply vocabulary follow that setting. A service line SHALL NOT mix languages by
embedding a localized fragment in an otherwise English sentence.

#### Scenario: Capped-answer banner under a Russian setting
- **WHEN** a classified answer is truncated in console output while `language: ru`
- **THEN** the banner and the artifact path it names are printed in English

#### Scenario: Skipped declaration warning
- **WHEN** a line in an operator tier-declaration file is skipped and reported while
  `language: ru`
- **THEN** the warning names the accepted atom syntax in English terms and keeps the file
  path and line number unchanged

#### Scenario: LLM text still follows the setting
- **WHEN** `language: ru` and the agent reports an incident analysis
- **THEN** the model-authored text is Russian while the surrounding service lines stay
  English, as they do at `language: en`

### Requirement: Own analysis text is stderr-only

Every line aimerge writes itself during the plan phase — the plan triage report, the enrichment
and the tier summary — SHALL go to stderr in every mode, including `--pretend` and `--ask`, so
that the stdout contract holds without exception: a redirected stdout carries emerge's own output
and nothing else. Coloring of those lines follows the console-output rules for the stream they are
written to, and the exit codes are unaffected by the choice of stream.

#### Scenario: Pretend keeps stdout parseable
- **WHEN** `aimerge -puDN @world 1>/tmp/out 2>/dev/null` analyzes a plan
- **THEN** `/tmp/out` contains only emerge's stdout: the triage report, the enrichment and the tier
  summary are absent from it

#### Scenario: Ask keeps stdout clean too
- **WHEN** a run with `--ask` reaches the plan phase and stdout is redirected to a file
- **THEN** the file holds only emerge's stdout lines, and the analysis text is visible on stderr

#### Scenario: Plain merge run is unchanged
- **WHEN** a plain mutating run without `--pretend` and without `--ask` redirects stdout to a file
- **THEN** the file still contains only emerge's stdout, exactly as before this change
