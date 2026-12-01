# overlay-patching Specification

## Purpose
The intervention ladder for fixes: the least invasive level (config/use/masks → user patches → an ebuild in the aimerge's own overlay) with audit trails and the lifecycle of overlay entries.

## Requirements

### Requirement: Minimal-intervention ladder
The agent SHALL apply the least invasive level capable of solving the problem: changes to `/etc/portage/package.*`; then user patches `/etc/portage/patches/<cat>/<pn>` for source patches; then a copy of the ebuild in the aimerge overlay. The own overlay SHALL be created only when a successful build is possible only after patching the ebuild or the sources.

#### Scenario: Source patch
- **WHEN** the build is fixed by editing the source code
- **THEN** the patch is placed in `/etc/portage/patches` without creating an overlay ebuild

#### Scenario: An ebuild edit is needed
- **WHEN** the build is impossible without editing the ebuild
- **THEN** a copy of the ebuild with the edit is created in the aimerge overlay

### Requirement: Audit comments for configuration edits
Every edit of `/etc/portage/package.*` made by the agent SHALL contain a `# aimerge: <date> <journal-id> <reason>` comment.

#### Scenario: A package.use edit
- **WHEN** the agent added a USE flag per an agreed decision
- **THEN** an audit comment with the journal-id stands next to the entry

### Requirement: Overlay registry
The aimerge overlay SHALL be registered in `/etc/portage/repos.conf` and carry for each entry metadata: the source ebuild, the reason, a reference to the journal-id; the entries SHALL be visible as higher priority than the main tree.

#### Scenario: Overlay priority
- **WHEN** the overlay contains a modified ebuild of a package
- **THEN** emerge uses the version from the aimerge overlay

### Requirement: Removal suggestion after an upstream fix
When portage has been updated and the original ebuild contains the fix, aimerge SHALL detect this and propose removing the overlay entry; removal without user confirmation SHALL NOT be performed.

#### Scenario: The fix arrived in portage
- **WHEN** after `--sync` the tree contains the fixed ebuild
- **THEN** aimerge shows a proposal to remove the duplicate overlay entry
