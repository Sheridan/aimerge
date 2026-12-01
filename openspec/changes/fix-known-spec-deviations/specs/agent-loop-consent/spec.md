# Spec Delta

## ADDED Requirements

### Requirement: Question-free modes request no input

In a run that is not interactive (`--pretend`, `--noninteractive`, or stdin that is not a
terminal) aimerge SHALL NOT read stdin in any code path, including confirmations that are not
part of the agent's questioning tool. Every such confirmation SHALL instead take a documented
default action, state on stderr that the question was skipped and which action was taken, and
record the decision in the audit of automated decisions.

#### Scenario: etc-config confirmation under noninteractive

- **WHEN** a run with `--noninteractive -a` ends in a `config-protect` incident and the etc-config
  flow has an LLM decision for a file
- **THEN** the process does not read stdin, the decision is applied or skipped according to the
  documented default, stderr names the file and the action taken, and the audit gains a line for
  that decision

#### Scenario: Question-free modes never block

- **WHEN** any question-free mode reaches a step that would otherwise ask the operator (etc-config
  confirmation, protection or recovery confirmation, repair variant selection)
- **THEN** the run finishes without waiting for input, and its exit code is not changed by the
  skipped questioning

#### Scenario: Ask without a terminal does not ask to proceed
- **WHEN** `aimerge -a app-editors/vim` runs with stdin that is not a terminal and without
  `--noninteractive`
- **THEN** nothing is read from stdin, the merge is not started, stderr names the reason and the
  flags that let a run decide on its own, and the exit code is the one a declined merge had before

#### Scenario: Interactive confirmation still asks

- **WHEN** the same etc-config step runs in an interactive run (no `--pretend`, no
  `--noninteractive`, stdin is a terminal)
- **THEN** the operator is asked, an override answer is honoured, and a closed stdin keeps the
  current file instead of failing the run
