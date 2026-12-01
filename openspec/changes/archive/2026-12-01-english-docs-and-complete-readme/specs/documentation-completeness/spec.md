# documentation-completeness — delta

## Purpose

Requires the project's README to describe the whole observable surface of the utility —
command-line flags, exit codes, environment variables, config-file options and on-disk data
layout — and to credit the tooling used to develop the project.

## ADDED Requirements

### Requirement: README documents the whole command-line surface
The README SHALL list every command-line token the utility treats specially: its own
flags, the meta flags that are recognized only as the first argument, the emerge flags it
intercepts or injects, and the emerge flags it consumes for its own decisions. Each entry
SHALL state the exact spelling, whether a value is taken, the default, and the observable
effect, including parsing caveats (no abbreviations, position rules, short-option
clusters).

#### Scenario: Own flags complete
- **WHEN** the README flag reference is compared with the registry of the utility's own
  flags
- **THEN** every registered flag appears, with its alias for the full-responsibility flag
  marked as an alias

#### Scenario: Meta flags show their position rule
- **WHEN** a reader looks up the version and help flags
- **THEN** the README states they select an aimerge mode only as the first argument and are
  otherwise passed to emerge, and that short help belongs to emerge

#### Scenario: Intercepted and injected emerge flags are named
- **WHEN** a reader looks up pretend, ask, verbose and resume behaviour
- **THEN** the README states that ask is removed before emerge runs and replaced by the
  consent dialogue, that pretend dominates ask and stops after the plan, that verbose is
  both read and passed through, that resume is consumed when an incomplete run exists and
  passed through otherwise, and that a color flag is injected unless the user or the
  environment already fixed it

#### Scenario: Exit codes and environment documented
- **WHEN** a reader looks for exit codes or environment variables
- **THEN** the README lists every code the tool can return with its meaning, and every
  variable it reads with its default and effect, including that the config path is
  overridden only by an environment variable and not by a command-line option

### Requirement: README documents every config-file option
The README SHALL document the config file's location, format, permissions expectation,
creation path from the packaged template, missing-file behaviour and lookup precedence
including the environment override. It SHALL then describe every accepted key with type,
default, allowed values and effect, covering the nested agent section and the color
mapping with its accepted color names, plus deprecated aliases, removed keys, unknown-key
handling and numeric validation.

#### Scenario: Keys complete
- **WHEN** the README configuration reference is compared with the set of accepted config
  keys
- **THEN** every accepted key is documented, including the digest source keys and the
  tier-budget keys

#### Scenario: Migration and validation behaviour documented
- **WHEN** a reader migrates an older config file
- **THEN** the README names each deprecated alias and its replacement, the removed key and
  the flag that replaced it, the precedence when an alias and its canonical key are both
  present, the warning for unknown keys, the numeric-value rules and the warning for a
  group- or world-readable config file

#### Scenario: Colour names are exhaustive
- **WHEN** a reader configures the LLM color mapping
- **THEN** the README lists every accepted color name, states that unknown names fall back
  to the default with a warning, and states that a terminal, `NO_COLOR` and `TERM` still
  decide whether color is emitted at all

### Requirement: README documents the data directories
The README SHALL contain a data-layout reference covering every directory and file the
utility reads or writes at runtime. Each entry SHALL state the path, which environment
variable or config key relocates it, whether the program creates it or expects it to exist,
what it holds, its retention, and whether the tool treats it as operator-owned and
read-only.

#### Scenario: Every path group is represented
- **WHEN** the data-layout reference is read
- **THEN** it covers configuration, operator tier declarations, the tier cache, per-run
  state and artifacts, the decision audit log and journal, recovery snapshots and content
  archives, the local overlay and its repos.conf entry, prompt rules and generated prompts,
  digest caches, the portage world backup and protected-config backups, and the paths read
  only (world file, portage trees and build logs, news and GLSA caches, sandbox jail roots)

#### Scenario: Paths complete
- **WHEN** the README data-layout reference is compared with the path constants defined in
  the source
- **THEN** every runtime path is documented, including the overlay root, the generated
  prompts directory, the news directory and the digest git cache, which are absent from the
  README today

#### Scenario: Retention and ownership stated
- **WHEN** a reader plans disk usage or cleanup
- **THEN** the README states which files are append-only and never rotated, which
  artifacts are never pruned, which recovery points are deleted after a successful merge
  and which are kept, and which files the tool never removes

#### Scenario: Operator-owned paths are distinguishable
- **WHEN** a reader decides what is safe to edit by hand
- **THEN** the README marks the operator-owned, read-only paths the tool never writes
  apart from the state the tool owns

### Requirement: README credits the development tooling
The README SHALL state, in a dedicated section, that the project was developed with
opencode and OpenSpec.

#### Scenario: Credit present
- **WHEN** the README is read from start to finish
- **THEN** a section states that development used opencode together with OpenSpec, and the
  statement is not limited to files outside the README

### Requirement: Documentation coverage is enforced
The project SHALL provide a check that fails when the observable surface grows faster than
the README: a command-line token, an accepted config key, an accepted color name or a
runtime path constant that exists in the source but is not named in the README.

#### Scenario: Drift is caught
- **WHEN** a new own flag, config key or runtime path is added without a README entry
- **THEN** the check fails and names the missing entry

#### Scenario: Documentation catches up
- **WHEN** the missing entry is added to the README
- **THEN** the check passes again without changing program behaviour
