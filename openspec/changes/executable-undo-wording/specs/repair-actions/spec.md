# Spec Delta

## ADDED Requirements

### Requirement: Undo wording names a way to undo

The undo wording shown for an executable action SHALL be a way to undo it, not only a description
of one: either the command that performs the undo, naming this run's id, or — where nothing
performs it — the exact path the operator removes or restores by hand. The wording SHALL keep
naming the file portage reads, and SHALL NOT name a file, directory or entry the action did not
touch.

#### Scenario: A package.* edit names its command

- **WHEN** a consent or repair option appends a line to a `package.*` channel of this run
- **THEN** its undo wording names that channel and carries the command that removes this run's
  marked lines, with this run's id in it, and the wording is the same before the apply as in the
  audit line written for it

#### Scenario: A user patch names its command

- **WHEN** a repair option applies a user patch under the patch channel with this run's id
- **THEN** its undo wording carries the command that removes the patch files marked with that id,
  and says nothing about `package.*` files it did not write

#### Scenario: An overlay copy names what stays behind

- **WHEN** a repair option copies an ebuild into the aimerge overlay
- **THEN** its undo wording names the command that drops the registry entry and the copied ebuild,
  and states which of the copied files that command leaves for the operator to remove by hand

#### Scenario: Nothing to undo says so

- **WHEN** an offered option changes nothing (a retry, a read-only check)
- **THEN** its wording states that there is nothing to undo, and no command is shown for it
