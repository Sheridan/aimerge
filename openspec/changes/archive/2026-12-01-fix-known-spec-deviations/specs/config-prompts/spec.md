# Spec Delta

## MODIFIED Requirements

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
