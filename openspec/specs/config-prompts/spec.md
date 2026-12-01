# config-prompts Specification

## Purpose
Centralized configuration of aimerge with defaults, an OpenAI-compatible LLM interface with
native tool-calling, and the layout of rule prompts that are mandatory for the agent to
follow.

## Requirements

### Requirement: Configuration file

aimerge SHALL read `/etc/portage/aimerge.json` with the schema: the LLM endpoint and key,
`language` (default: auto from the locale), `show_digest`, `etc_update_after_build`,
`changelog_digest`, `agent.web_access` (default: enabled). The `llm.reasoning_show` option is
EXCLUDED: when it is present aimerge SHALL ignore the key with a warning pointing at
`-v`/`--verbose`. The file SHALL be mode 0600 root (it stores an API key); with wider permissions
aimerge SHALL warn.

#### Scenario: No endpoint
- **WHEN** the config does not set an LLM endpoint
- **THEN** aimerge clearly reported a configuration error

#### Scenario: Wide config permissions
- **WHEN** `/etc/portage/aimerge.json` is readable by everyone
- **THEN** aimerge printed a warning about the key-leak risk

#### Scenario: A removed key in the config
- **WHEN** `reasoning_show` is present in the config
- **THEN** aimerge continued working, ignoring the key, and printed a warning that reasoning
  output is now controlled by `-v`/`--verbose`

### Requirement: OpenAI-compatible interface with tool calling
The agent SHALL communicate with the endpoint through the OpenAI-compatible
`/v1/chat/completions` in native tool-calling mode; support for local and cloud endpoints is
the same.

#### Scenario: Tool call
- **WHEN** the model returned `tool_calls`
- **THEN** aimerge executed the tool (in the sandbox) and continued the dialog with the
  result

### Requirement: Reasoning output
aimerge SHALL output the model's reasoning (the `reasoning_content`/`reasoning` fields of
the endpoint's response) if and only if the command arguments contain the emerge flag `-v`
or `--verbose`, including short-option clusters (`-av`); the flag SHALL be passed to emerge
unchanged. The output obligation SHALL not depend on the kind of LLM call or the number of
responses (each tool-cycle turn is a separate response). Without `-v` reasoning SHALL NOT be
output.

#### Scenario: Reasoning shown
- **WHEN** `aimerge -av ...` is run and the endpoint returns `reasoning_content`
- **THEN** the reasoning text is shown in the console and emerge received `-av` unchanged

#### Scenario: Reasoning of auxiliary calls
- **WHEN** with `-v` an LLM call took place for the digest summary, news, consent-menu
  analysis, config-file analysis or the changelog digest, and the endpoint returned
  `reasoning_content`
- **THEN** the reasoning of this call is shown before or together with its main response

#### Scenario: No duplicates in the tool cycle
- **WHEN** with `-v` the agent loop received several endpoint responses with reasoning
- **THEN** each is shown exactly once, there are no duplicated blocks

#### Scenario: Hidden by default
- **WHEN** `aimerge -a ...` is run (without `-v`) and the endpoint returns `reasoning_content`
- **THEN** reasoning is not shown in the console, the main output is untouched

### Requirement: Response language
The language of LLM responses to the user SHALL come from `language`; `auto` SHALL be
determined from the locale, the setting SHALL override auto; the value SHALL normalize to a
full name (`ru` → Russian; unknown — as is). The language directive SHALL be part of every
LLM call with user-facing output, including LLM questions to the operator; machine fields
of arguments stay as specified. In structural JSON responses the keys and action codes stay
English, human fields are in the target language.

#### Scenario: Auto language
- **WHEN** `language: auto` and LANG=`ru_RU.UTF-8`
- **THEN** the agent answers in Russian

#### Scenario: An explicit language code
- **WHEN** the config has `"language": "ru"`
- **THEN** every user-facing LLM prompt (incident analysis, the digest summary, news,
  consent-menu analysis, config-file analysis, the changelog) contains a directive with the
  full language name, the output of these calls is in Russian

#### Scenario: Structural fields do not move
- **WHEN** config-file analysis or consent-menu analysis runs with `language: ru`
- **THEN** the JSON keys and action codes stayed English, the response's human fields are
  in Russian

#### Scenario: A question to the operator in the configured language
- **WHEN** interactive analysis with `language: ru` asks a question via `ask_operator`
- **THEN** the question text and the option wordings are in Russian, while the `key` values
  of the executable options and the commands are unchanged

#### Scenario: English unchanged
- **WHEN** no language is configured or `en`
- **THEN** the `ask_operator` tool description and the prompts match the previous ones byte
  for byte

### Requirement: Prompt layout
All prompts and rules that are mandatory to follow SHALL be stored in
`/usr/share/aimerge/prompts`; generated system-dependent prompts SHALL be stored in
`/var/lib/aimerge/prompts`; the agent SHALL strictly follow the rules from both directories.
The prompt a run actually sent (mandatory rules plus the collected machine context) SHALL be
saved in the generated location; an unwritable location SHALL warn on stderr and SHALL NOT fail
the run.

#### Scenario: Rules followed
- **WHEN** the rules forbid system changes outside the consent gate
- **THEN** the agent performs no such changes in any information-gathering mode

#### Scenario: The used prompt is inspectable
- **WHEN** a run asks the model and the generated location is writable
- **THEN** the generated directory contains the prompt of that run, matching what was sent, and a
  later run replaces it rather than accumulating one file per run

#### Scenario: An unwritable generated directory is not fatal
- **WHEN** the generated location cannot be created or written (read-only filesystem, missing
  permissions)
- **THEN** the run continues with the same prompt, stderr carries one warning, and the exit code is
  unchanged

### Requirement: LLM output color configuration
The configuration file SHALL support the option `llm_colors` — a palette for the LLM
user-output blocks: separately a color for the main text, the reasoning and the question
lines (`QUESTION:`). Terminal base color names and disabling an element's color are allowed;
values that set arbitrary escape sequences are not allowed. An unrecognized value SHALL fall
back to the default with a warning, work continues.

#### Scenario: A valid palette
- **WHEN** `llm_colors` is set with valid color names in the config
- **THEN** the LLM output blocks are colored with these colors in a TTY

#### Scenario: An invalid color name
- **WHEN** an unrecognized color name is given in `llm_colors`
- **THEN** aimerge warned about the value, used the default and continued working

#### Scenario: The palette does not enable color in a pipe
- **WHEN** `llm_colors` is set but the output goes to a pipe
- **THEN** the LLM block output is plain, there are no warnings

### Requirement: Deprecated config key aliases

The implementation SHALL follow the canonical config schema (`show_digest`,
`etc_update_after_build`, `changelog_digest`, nested `agent.web_access`); digest flags are
enabled by default. Deprecated key names SHALL be read as aliases of the corresponding
canonical keys with a stderr warning naming the new name; when both names are set at once
the canonical one SHALL apply. Unknown keys are still ignored with a warning.

#### Scenario: A deprecated name in the config

- **WHEN** the config sets `post_run_digest: false` and there is no `show_digest`
- **THEN** the post-build digest is off, and aimerge printed a warning that the key is
  deprecated and `show_digest` is used instead

#### Scenario: A conflict of the old and new name

- **WHEN** the config has both `etc_update_after_build: false` and `etc_update_llm: true`
- **THEN** the post-build LLM analysis is off (the canonical key won), the configuration
  warning output is not empty

#### Scenario: Flat web_access

- **WHEN** the config sets a flat `web_access: false` and there is no `agent`
- **THEN** web access is denied to the agent, aimerge warned about moving to
  `agent.web_access`

#### Scenario: Canonical keys accepted silently

- **WHEN** the config uses only `show_digest`, `etc_update_after_build`,
  `changelog_digest`, `agent: {"web_access": true}`
- **THEN** there are no key warnings, the values are applied
