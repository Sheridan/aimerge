# documentation-language — delta

## Purpose

Defines which language the project's documentation, OpenSpec specifications and in-code
comments are written in, and what deliberately localized runtime content is exempt from
that rule.

## ADDED Requirements

### Requirement: Repository documentation is English
All project documentation SHALL be written in English: `README.md`, `DECISIONS.md`,
`LIVE_CHECKS.md`, every specification under `openspec/specs/`, the prompt rules shipped in
`prompts/`, and the descriptions in packaging metadata. Cyrillic text SHALL appear in
these files only as a person's or project's proper name that has no Latin form.

#### Scenario: Documentation scan is clean
- **WHEN** the repository is scanned for Cyrillic characters in `README.md`, `DECISIONS.md`,
  `LIVE_CHECKS.md`, `openspec/specs/**`, `prompts/**` and `packaging/**`
- **THEN** no match is reported, apart from proper names without a Latin form

#### Scenario: Specifications translated in place
- **WHEN** a capability spec under `openspec/specs/` is opened after the change
- **THEN** its purpose, requirement titles and scenario text are English, while capability
  directory names, requirement count and technical tokens (paths, flags, key names) are
  unchanged

#### Scenario: Archived change records stay as they were
- **WHEN** the repository is scanned under `openspec/changes/archive/`
- **THEN** archived proposals, designs, tasks and delta specs are left in their original
  language and are still resolvable by their existing paths

### Requirement: Code comments and docstrings are English
Every comment, docstring and test-name annotation in `src/aimerge/` and `tests/` SHALL be
written in English, including traceability anchors that cite a specification requirement by
title. Such an anchor SHALL name the English requirement title of the translated spec.

#### Scenario: Source scan distinguishes comments from data
- **WHEN** `src/aimerge/` and `tests/` are scanned for Cyrillic after the change
- **THEN** no Cyrillic remains in comments or docstrings, and the only remaining matches
  are string data inside the declared localization layer

#### Scenario: Anchors follow translated requirement titles
- **WHEN** a comment cites a specification requirement, for example a tier-source or
  systemd-support requirement
- **THEN** the cited title is the English title of the corresponding requirement in
  `openspec/specs/`, and no Russian title is cited anywhere

### Requirement: Declared localization layer is exempt and unchanged
Translating documentation and comments SHALL NOT change the deliberately bilingual runtime
layer: localized continue/stop and retry wording, localized risk-tier labels, and the
vocabulary that recognizes Russian operator replies. Their behaviour SHALL stay
byte-identical to the pre-change behaviour.

#### Scenario: Russian replies still recognized
- **WHEN** `language: ru` and the operator answers a budget question with a Russian
  continue-word or stop-word from the accepted reply vocabulary
- **THEN** the answer is accepted exactly as before the change

#### Scenario: English output unaffected
- **WHEN** the language setting is unset or `en`
- **THEN** the localized wording and prompts are byte-identical to the pre-change English
  output

#### Scenario: Russian-only output strings are the exception
- **WHEN** `language: ru` and the tool prints a service line that previously mixed Russian
  into an English message (a truncated-answer banner, a skipped-declaration warning)
- **THEN** that service line is printed in English, and only LLM-authored text stays Russian

### Requirement: Language-independence intent is recorded
The change SHALL record, in `DECISIONS.md`, that the bilingual layer is a transitional
design and that localized wording and reply-matching vocabulary SHALL later move to a
language-independent layer (stable keys resolved at output time), so that the exemptions
above can be removed later.

#### Scenario: Future work is findable
- **WHEN** a contributor reads `DECISIONS.md` after the change
- **THEN** an entry names the bilingual layer, why it was left in place during the English
  documentation transition, and the intended language-independent end state
