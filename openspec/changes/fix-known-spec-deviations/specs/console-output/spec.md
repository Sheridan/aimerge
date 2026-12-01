# Spec Delta

## ADDED Requirements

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
