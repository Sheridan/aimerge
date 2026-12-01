# Spec Delta

## ADDED Requirements

### Requirement: Manual changelog invocation fails soft

The manual `--changelog` invocation SHALL report a failed digest as a single error line on stderr
and exit with the generic failure code, without a traceback, when the endpoint is unreachable or
returns an error, or when the local sources cannot be read. A successful digest SHALL be printed
to stdout as before, and the automatic digest after a run SHALL keep degrading to a warning with
the run's own exit code.

#### Scenario: Unreachable endpoint
- **WHEN** `--changelog` is invoked while the configured endpoint does not answer
- **THEN** stderr carries one `aimerge:` error line naming the cause, no traceback is printed, and
  the process exits with the generic failure code

#### Scenario: Digest succeeds
- **WHEN** `--changelog` is invoked with a reachable endpoint or with usable local sources
- **THEN** the digest is printed and the exit code is 0

#### Scenario: Automatic digest still only warns
- **WHEN** a successful run with `changelog_digest` enabled cannot build the digest
- **THEN** stderr gets a warning, the digest is simply absent from the run report, and the exit code
  of the run is the one the merge produced
