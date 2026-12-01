# system-rollback Specification

## Purpose
Mechanisms to return the system to a working state after a failed installation: a snapshot-filesystem snapshot (one per run, by the tier trigger) and a fallback archive of the files of the installed version of the package together with the system config.

## Requirements

### Requirement: Protection trigger before installation
aimerge SHALL create a restore point before the first merge only if the merge queue contains at least one tier 1–4 package; for queues of only rest-tier packages no restore points are created. The requirement applies in any run mode — including a plain run without `--pretend`/`--ask`; if the queue composition by tier cannot be determined, aimerge SHALL assume that protected packages are present in the queue.

#### Scenario: Queue with a critical package
- **WHEN** the queue contains a tier 3 package
- **THEN** a restore point is created before the first merge

#### Scenario: Queue of only rest-tier packages
- **WHEN** all queue packages belong to tier 5
- **THEN** no restore point is created

#### Scenario: Plain run of a critical package
- **WHEN** `aimerge sys-libs/glibc` is run without `--pretend` and `--ask` and the operator confirmed the merge via the stock emerge question
- **THEN** the restore point is created before the merge begins

#### Scenario: Tiers unavailable
- **WHEN** plan classification failed, but the mutating run continues
- **THEN** an attempt to create a restore point is made; if it fails the merge is blocked by the rules for a missing restore point

#### Scenario: The merge did not happen
- **WHEN** the restore point is created, but the operator declined the merge (an "N" reply)
- **THEN** the created point is deleted, the system is unchanged

### Requirement: One snapshot per run
When the filesystem supports snapshots (btrfs and similar, auto-detected) aimerge SHALL create exactly one snapshot per aimerge run before the first merge and SHALL delete it after the run completes successfully.

#### Scenario: A successful run deletes the snapshot
- **WHEN** a run with a created snapshot finished successfully
- **THEN** the snapshot is deleted

#### Scenario: Missing snapshot support
- **WHEN** the root filesystem does not support snapshots
- **THEN** the fallback archive is used instead of a snapshot

### Requirement: Fallback archive
Without a snapshot filesystem aimerge SHALL archive the files of the installed (replaced) version of the package according to CONTENTS and the corresponding system configuration files; user data SHALL NOT be archived or restored.

#### Scenario: Archive on ext4
- **WHEN** a tier 1 package is installed onto an ext4 root
- **THEN** the replaced version's files per CONTENTS and its system config are placed into the archive before the merge

### Requirement: Rollback by user decision
Restoring from a snapshot or archive SHALL be performed only by an explicit user decision (or autonomously with the responsibility flag), after showing an analysis of the rollback's consequences. The rollback channel SHALL also be reachable as a separate mode — the own flag `--rollback` without running emerge; a rollback proposal after a failed installation is offered in any run mode with a preserved restore point.

#### Scenario: Failed installation of a critical package
- **WHEN** installing a tier 1 package led to a broken state and a snapshot exists
- **THEN** the user is offered a rollback with an analysis of consequences, performed only after confirmation

#### Scenario: A declined proposal preserves artifacts
- **WHEN** the user declined the rollback proposal
- **THEN** the system is unchanged, the snapshot/archive are preserved

#### Scenario: Recovery mode
- **WHEN** `aimerge --rollback` is run
- **THEN** the available restore points are shown with their time and queue contents; the selected snapshot is restored only after confirmation; emerge was not run

#### Scenario: Non-interactive mode without the responsibility flag
- **WHEN** `aimerge --rollback` is run without a TTY and without the responsibility flag
- **THEN** nothing is restored, a refusal and a manual instruction are shown

#### Scenario: Autonomous rollback with the responsibility flag
- **WHEN** a tier≤4 queue failure with a preserved restore point and the responsibility flag enabled
- **THEN** the rollback is executed autonomously and documented in the run journal

### Requirement: Online rollback unavailable
If a rollback requires a reboot or external media (e.g. a root subvolume), aimerge SHALL preserve the snapshot/archive until the user explicitly confirms and issue a clear recovery instruction — in the same channel (the proposal after a failure, the `--rollback` mode), explicitly stating that the system is unchanged.

#### Scenario: Rolling back the root subvolume
- **WHEN** restoring the snapshot is impossible without a reboot
- **THEN** the snapshot is not deleted, the user is shown a step-by-step recovery instruction

#### Scenario: Offline case from the recovery mode
- **WHEN** `aimerge --rollback` selected a snapshot requiring offline recovery
- **THEN** a step-by-step instruction is shown, the artifacts are preserved, the filesystem is unchanged

### Requirement: Restore point contract in interactive consent
In an interactive run aimerge SHALL show the restore point contract before it is created — as a block inside the consent dialogue (the consent-dialogue spec): the protection mechanism (a snapshot-filesystem snapshot or an archive of files from vdb-CONTENTS), the exact path, directories not preserved, the rollback method for the actual kind of point (for a snapshot — an honest line that online recovery is impossible and `aimerge --rollback` will print rescue-mode steps; for an archive — that `aimerge --rollback` will restore online), and the fact that the point is deleted automatically after a successful merge. The same path and commands (`aimerge --rollback`, `aimerge --resume`) SHALL be printed on successful completion and on an interrupted completion of the run, so the instruction survives the death of the session.

#### Scenario: Btrfs is honest about rollback
- **WHEN** the consent block is printed for a tier≤4 queue on a btrfs root
- **THEN** the block contains the snapshot path, the directories not preserved and wording about a rescue instruction instead of a one-command rollback promise

#### Scenario: The archive restores online
- **WHEN** the contract is printed for an archive-type point
- **THEN** the block states the archive path and that `aimerge --rollback` will restore the files without a reboot

#### Scenario: Auto-deletion disclosed
- **WHEN** the operator reads the contract before consenting
- **THEN** the block states that after a successful merge the point is deleted and cannot be used to roll back a "successful but disliked" outcome

#### Scenario: The instruction survived ctrl-c
- **WHEN** a run with an already created point is interrupted by a signal after consent
- **THEN** the output prints the point path and the `aimerge --rollback` / `aimerge --resume` commands
