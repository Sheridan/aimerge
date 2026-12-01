# repair-actions Specification

## Purpose
A closed whitelist of executable repairs: the "white command" family with fixed argv
templates, a backup, audit and mechanical undo; executable options per plan-triage finding
class; the GLSA/news digest as a read-only action.

## Requirements

### Requirement: Closed whitelist of executable repairs

Every executable aimerge action SHALL belong to a closed enumerated whitelist: family,
target, parameters, idempotency or a mandatory backup before execution, an audit record and
a mechanically derivable undo text. The model SHALL only fill validated template slots
(cpv, atom, keyword string); arbitrary argv, paths or commands from the model are never
executed. Every action is applied only through the existing apply channel
(consent/matrix, audit, the single mutation point).

#### Scenario: No free-form command

- **WHEN** the model proposes to "execute" a string that is not an instance of a whitelist
  template
- **THEN** the action is not executed; the suggestion may only be printed as text outside
  the executable options

#### Scenario: Undo in the consent wording

- **WHEN** the consent wording of an option editing `package.accept_keywords` is shown to
  the operator
- **THEN** it states the undo method, determined from the kind mechanically (removing the
  line with the aimerge audit marker)

### Requirement: The "white command" action family

The whitelist SHALL support the "execute a white command" family: a fixed argv template
with validated slots, idempotency or a mandatory backup, audit before execution. Family
composition: `emaint --check world` — read-only diagnostics; `emaint --fix world` — with a
backup of the world file and undo by restoring the copy; `emerge --deselect <atom>` — the
slot is validated as a **verbatim world-file line** (not a CPV and not a package version),
undo — `emerge --noreplace <atom>`. The deselect effect SHALL be checked against the world
file: a zero exit code with the entry still left in place is not a repair.

#### Scenario: The world file is repaired with a backup

- **WHEN** the option "repair the world file (emaint --fix world)" is chosen
- **THEN** a copy of the world file with a name containing `aimerge` and the run identifier
  is created before the modification and is not overwritten on a re-run of this run, the
  command is executed with a fixed argv, the decision log record contains the copy's path

#### Scenario: Deselect only a world member

- **WHEN** the option's atom is absent from world (e.g. it was removed by a parallel run)
  or does not match the world line verbatim — it is a CPV, a version or an atom with a
  different slot
- **THEN** the action is rejected by the slot validator before execution, emerge is not
  started, the system is unchanged, the option is marked stale

#### Scenario: A deselect without effect is not counted as a repair

- **WHEN** `emerge --deselect` finished with exit code 0 while the re-read world still
  contains the entry (portage printed `No matching atoms found in "world"`)
- **THEN** the option is not counted by the run as an executed repair, the audit carries a
  no-effect marker, the operator is printed a message with the exact manual deselect command

#### Scenario: World check is a tool, not a mutation

- **WHEN** the agent calls `emaint --check world` during analysis
- **THEN** the output is returned as a tool result, the file system is unchanged, consent
  is not required

#### Scenario: Undoing a deselect returns the entry to world

- **WHEN** the operator undoes an executed deselect with the shown undo
  `emerge --noreplace <atom>` and the package is already installed (no merge is needed)
- **THEN** the same line that was removed returns to the world file; the shown undo differs
  from the actually applicable command only by the `--noreplace` flag and is recorded in
  the audit entry of the executed deselect

### Requirement: Executable repairs per plan-triage finding class

For each plan-triage finding class the whitelist SHALL have at least one executable option:
a dependency mask of a skipped package — an `accept_keywords` edit with an exact atom and
keyword; a conflict with an installed package — an `accept_keywords`/`use` edit or a
deselect of the culprit atom; world-file problems — `emaint --fix world`;
`config file needs updating` — applying etcupdate to the specific file (spec
etc-update-llm). The report and the consent dialog SHALL NOT print "the system does not
execute this yet" for findings covered by these options.

#### Scenario: A live case is fully covered

- **WHEN** a run is processed with findings edk2-bin/qemu (conflict), yazi/jemalloc (mask),
  the world file, `package.env/lto needs updating`
- **THEN** each finding has an executable menu option; none is marked "not executable"

### Requirement: News digest as a read-only action

When there are unread GLSA/news items aimerge SHALL perform the reading itself (listing and
reading the unread bodies is read-only) and include an LLM digest (substance, affected
packages from the plan/world, urgency) in the report; a "read it manually" text without
content SHALL NOT count as handling. When the LLM is unavailable, a deterministic list is
printed (title, date, id).

#### Scenario: A digest instead of a prompt

- **WHEN** the run has unread news, the endpoint is configured
- **THEN** the report contains a digest of each unread news item; the command
  `eselect news read` is not offered to the operator

### Requirement: Edit-channel file names are what portage reads

The `package.*` edit channel SHALL name the edited file the way portage names it,
not after the internal kind name; the license-acceptance edit is written to
`package.license`, the other kinds — to the kind's file. Files that portage does
not read, the channel SHALL NOT create; a directory with a readable name is
treated as a directory layout. The same name SHALL be used by the write, the
undo of the run's lines, the review of lines, the undo text and the activity
announcement.

#### Scenario: The other kinds write to the kind's file

- **WHEN** an edit of kind `use`, `accept_keywords`, `mask`, `unmask`
  or `env` is executed on a host with a file layout
- **THEN** the line is appended to `package.use`, `package.accept_keywords`,
  `package.mask`, `package.unmask` or `package.env` respectively — the names
  of all kinds are fixed and checked against the list of names portage reads

#### Scenario: The license edit lands in a readable file

- **WHEN** an edit of kind `accept_license` is chosen with a line like
  `www-servers/nginx *NEEDED-licence` and `/etc/portage` stores files
- **THEN** the line with the audit comment `# aimerge:` is appended to `package.license`,
  the file `package.accept_license` is not created and not modified, a restarted emerge no
  longer reports an unaccepted license

#### Scenario: The license directory — a category file

- **WHEN** `package.license` is a directory (directory layout) and a license edit is chosen
  for `dev-libs/foo`
- **THEN** the line is appended to `package.license/dev-libs`, no file `package.license` is
  created next to the directory, the other files of the directory are unchanged

#### Scenario: The shown and promised name matches the written one

- **WHEN** the consent wording of a license edit shows the operator an "edit: …" line and
  an undo method, and then the edit is executed
- **THEN** the wording, the activity announcement and the actual path all record
  `package.license` (or `package.license/<category>` on a directory layout), not the kind
  name

#### Scenario: Undo and review work with the readable name

- **WHEN** a run appended a license line and its edits were undone, or a review of license
  edit lines is requested
- **THEN** only this run's lines with the audit marker are removed from `package.license`
  (including files inside it, if it is a directory), the review shows this file's lines, no
  file with a name portage does not read is created

#### Scenario: Every kind has a readable file name

- **WHEN** a new kind is added to the closed list of edit kinds
- **THEN** a file name that portage reads is defined for it, and a test checks the whole
  list against the set of readable names — a kind with no defined name or leading to an
  unreadable file fails the check

### Requirement: Directory instead of file in the package.* edit channel

The `package.*` edit channel SHALL choose the target by the actual `/etc/portage` file system: if
`package.<kind>` is a directory, the line with the audit marker is written to
`package.<kind>/<category>`, `<category>` being the atom's category from the line; if it is a file
or missing — appended into `package.<kind>`. The host's layout SHALL NOT be rewritten, edits
outside `/etc/portage` are impossible, and the path named to the operator before execution SHALL
match the written one.

#### Scenario: A directory with per-category files

- **WHEN** `/etc/portage/package.accept_keywords` is a directory and the chosen option
  adds `=dev-libs/jemalloc-5.4.0-r2 ~amd64`
- **THEN** the line with the audit comment `# aimerge:` is appended to
  `package.accept_keywords/dev-libs` (the file is created if it was missing), the file
  `package.accept_keywords` is not created, the other files of the directory are
  unchanged, the run continued with a restarted emerge

#### Scenario: A file stays a file

- **WHEN** `package.use` is a regular file and a `use` edit is chosen
- **THEN** the line is appended to `package.use`, no directory is created

#### Scenario: No target — a file is created

- **WHEN** `package.accept_keywords` is missing from `/etc/portage`
- **THEN** a regular file `package.accept_keywords` is created with this line (the
  directory layout is not imposed)

#### Scenario: A line without a category

- **WHEN** `package.mask` is a directory and the edit line contains no atom with a category
  (`*/* cuda`, a set atom, parser garbage)
- **THEN** the line is appended to the reserved file `package.mask/aimerge` of the same
  directory (append, existing lines intact), nothing is written to a name that is not a
  file inside `/etc/portage`

#### Scenario: The target is unavailable as a file — no silent refusal

- **WHEN** the target inside the directory exists but is not a regular file (e.g. a
  subdirectory named after the category) or writing is impossible
- **THEN** no file is modified, the operator is printed a message naming the target and the
  reason, the run does not end with a traceback

#### Scenario: Shown path = written path

- **WHEN** the consent wording of a `package.*` edit option shows the operator an
  "edit: …" line and an undo method
- **THEN** they name the same path as the file the line is actually written to (e.g.
  `package.accept_keywords/dev-libs`), and the same line in the activity announcement

### Requirement: Undo and review of edits traverse package.* directories

The undo of a run's edits and the review of `package.*` lines SHALL traverse
these targets recursively, including files inside directories: only lines with
the audit marker `# aimerge:` of this run may be changed, a repeated undo
changes nothing, emptied files and directories are not deleted.

#### Scenario: Undo of a line in a category file

- **WHEN** a run appended a line to `package.accept_keywords/dev-libs` and its edits were
  undone
- **THEN** only this run's lines are removed from this file, the user's lines are intact,
  the file remains on disk (empty if it had no lines of its own), a repeated undo changed
  no file

#### Scenario: Reviewing a directory

- **WHEN** `package.use` is a directory with category files and a review of edit lines is
  requested
- **THEN** lines from all files of the directory are shown, distinguishing an "aimerge
  line" from a "user line"

### Requirement: Deselect option built from world entries, not the finding's CPV

The executable `emerge --deselect` option for a conflict finding SHALL be built from the
actual world-file content: the atom is taken verbatim from the world entry, the CPV from
emerge output is not substituted into the slot. A package with several world entries SHALL
give a separate option per entry; an atom without a slot, for which portage removes all of
the package's entries at once, SHALL appear only when there is exactly one such entry.

#### Scenario: The candidate version does not reach the command

- **WHEN** the `conflict` finding names `sys-firmware/edk2-bin-202608_p1` and the world
  file contains the line `sys-firmware/edk2-bin`
- **THEN** the option offers `emerge --deselect sys-firmware/edk2-bin` (the same verbatim
  line in the header, the detail and the atom slot), not a line with the candidate version

#### Scenario: Several slotted entries — separate options

- **WHEN** a package is present in world by the entries `sys-devel/gcc`, `sys-devel/gcc:14`
  and `sys-devel/gcc:15` and there is a conflict finding about it
- **THEN** the menu has two executable options — `sys-devel/gcc:14` and `sys-devel/gcc:15`,
  each naming its own entry and removing only it; the entry without a slot `sys-devel/gcc`
  is not offered as executable (it removes all three) and stays a manual line. An option
  without a slot is executable exactly when it is the package's only entry in world

#### Scenario: The package is not in world — the option is not executable

- **WHEN** a conflict finding names a package with no entries in world
- **THEN** there is no executable deselect option, the finding stays advice with manual
  commands (as now), not a menu item

#### Scenario: Unreadable world — nothing is offered

- **WHEN** the world file is not readable
- **THEN** there are no executable deselect options in the menu (not "offered and rejected
  at execution"), the advice to print the exact manual commands for reviewing the conflict
  is shown

#### Scenario: An option without effect is not offered again

- **WHEN** in one run the chosen deselect option executed without effect (the entry stayed
  in world) and the menu was rebuilt after a restarted plan
- **THEN** this option no longer appears in the menu, the operator is printed the advice to
  run the command manually; the other options and the merge remain available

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
