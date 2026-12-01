# Spec Delta

## MODIFIED Requirements

### Requirement: Post-run digest
With the config option enabled aimerge SHALL show a digest after completion: what was
built/installed and what actions the agent performed. The digest SHALL indicate where the
level justifications of analyzed packages are kept, if they were collected in this run.
When the run applied repairs the digest SHALL list them with the undo wording of each channel it
wrote to, and that wording SHALL be shown even with the option disabled when the run left changes
and had no recovery point.

#### Scenario: The digest is shown
- **WHEN** the digest option is enabled and the run changed 5 packages with one agent
  intervention
- **THEN** a digest of 5 packages and a description of the intervention are shown

#### Scenario: Justifications nearby
- **WHEN** the digest shows packages analyzed by tier
- **THEN** it names the path to the file with the justifications of those levels

#### Scenario: Applied repairs are listed with their undo
- **WHEN** a run applied a `package.*` edit and a user patch and the digest option is enabled
- **THEN** the digest names both repairs and repeats the undo wording of each of the two channels,
  with the id of the run that wrote them

#### Scenario: Undo without a safety net
- **WHEN** the digest option is disabled, the run applied a repair and created no recovery point
- **THEN** the undo wording of the channel it wrote to is still shown on stderr, and no other part
  of the digest appears

#### Scenario: A run that changed nothing promises no undo
- **WHEN** a run applied no repair
- **THEN** neither the digest nor any other line names an undo command for it
