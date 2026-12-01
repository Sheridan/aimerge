# etc-update-llm Specification

## Purpose
Handling of protected configuration files (config-protect) after a build: the LLM prepares a decision for each file based on the package's documentation, the user confirms, application is atomic one package at a time.

## Requirements

### Requirement: Config-protect handling after build
When the "etc-update after build" option is enabled, aimerge SHALL, after installing packages, detect all protected modified configs and pass them to the agent for analysis; with the option disabled — show a list of changes without actions.

#### Scenario: Option disabled
- **WHEN** `etc_update_after_build` is disabled in the config and config-protect files appeared
- **THEN** aimerge showed the list, nothing changed on disk

### Requirement: LLM decision for each config file

For each protected file the agent SHALL prepare a "keep / discard / merge" decision with a
rationale and a reference to the source of the package's documentation (man, info, files in
`/usr/share`, web search when web access is enabled). The web context SHALL be loaded actually —
the packages catalog page for `<category>/<package>`, or a Gentoo wiki search; with no network the
web context SHALL be empty with a stderr warning and the decision is prepared as usual.

#### Scenario: A new option in the config

- **WHEN** upstream added a parameter to the config that is missing from the local file
- **THEN** the agent proposes merging the parameter with a quotation from the documentation

#### Scenario: Web access disabled

- **WHEN** `agent.web_access` is disabled in the config
- **THEN** no web requests are made at all, the decision is prepared from local sources

#### Scenario: The web is unavailable

- **WHEN** `agent.web_access` is enabled, but a catalog/wiki request failed with an error
  (network unavailable, page not found, timeout expired)
- **THEN** a warning is written to stderr, the web context is empty, the file's LLM decision
  is made and shown to the user as usual

#### Scenario: A web-phase error does not replace the LLM error

- **WHEN** the web load failed with any error
- **THEN** the LLM error message (`etc LLM unavailable`) is NOT printed, the package is
  not silently skipped

### Requirement: Confirmation and atomic application per package
Each decision SHALL be confirmed by the user before application; application SHALL be atomic — one package at a time, the next package is not processed until the current one is finished.

#### Scenario: Declining one package
- **WHEN** the user rejected the proposed decision for package A of three
- **THEN** package A's configs are unchanged, processing moved to package B

#### Scenario: Reverting a decision at confirmation
- **WHEN** the user changed the proposed decision (e.g. chose "keep" instead of "merge")
- **THEN** the user's decision is applied, the agent showed the resulting effect

### Requirement: Rationale language

Config decision rationales SHALL be given in the language configured for agent replies.
That language's directive SHALL be passed both to the system part and to the config-merge
prompt, not only to the main agent's prompt; the machine part of the decision (reply
format, action codes) stays unchanged.

#### Scenario: Russian language

- **WHEN** the reply language in the config is `ru`
- **THEN** the config analysis is output in Russian

#### Scenario: German language

- **WHEN** the reply language in the config is `de`
- **THEN** the LLM decision rationale for the config file is output in German, the action
  and decision application work as usual

#### Scenario: Auto-detection from the locale

- **WHEN** the language is not pinned in the config (`auto`) and the system locale is `ru_RU.UTF-8`
- **THEN** the config analysis is output in Russian

### Requirement: Config file needs updating handling from the plan phase

When plan triage finds `IMPORTANT: config file ... needs updating` aimerge SHALL propose execution through the existing etcupdate channel: analysis of the specific file (keep/discard/merge with a rationale) and atomic per-file application with etcupdate backups. Application SHALL require consent in an interactive run (consent dialogue/gate) and SHALL NOT run automatically when non-interactive — there the finding is printed in the report without actions. The `etc_update_after_build` setting does not affect this branch: it governs post-build config-protect handling.

#### Scenario: An executable option from the plan phase

- **WHEN** the plan phase showed `IMPORTANT: config file '/etc/portage/package.env/lto' needs updating`, the run is interactive
- **THEN** among the executable options is applying this file's update with a rationale and a backup; before consent the file is untouched

#### Scenario: Non-interactive does not apply

- **WHEN** the same finding was obtained with `--noninteractive`
- **THEN** the file is unchanged, the finding is reflected in the run report

#### Scenario: Separate from the post-build option

- **WHEN** `etc_update_after_build` is disabled and the plan phase has a needs updating finding
- **THEN** the executable plan-phase option is available (in interactive mode by consent) — the option does not block it
