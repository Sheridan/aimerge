# overlay-patching Specification

## Purpose
The intervention ladder for fixes: the least invasive level (config/use/masks → user patches → an ebuild in the aimerge's own overlay) with audit trails and the lifecycle of overlay entries.

## Requirements

### Requirement: Minimal-intervention ladder
The agent SHALL apply the least invasive level capable of solving the problem: changes to `/etc/portage/package.*`; then user patches `/etc/portage/patches/<cat>/<pn>` for source patches; then a copy of the ebuild in the aimerge overlay. The own overlay SHALL be created only when a successful build is possible only after patching the ebuild or the sources. Every level SHALL be reachable from the repair loop as a fix candidate applied through an audited channel.

#### Scenario: Source patch
- **WHEN** the build is fixed by editing the source code
- **THEN** the patch is placed in `/etc/portage/patches` without creating an overlay ebuild

#### Scenario: An ebuild edit is needed
- **WHEN** the build is impossible without editing the ebuild
- **THEN** a copy of the ebuild with the edit is created in the aimerge overlay

#### Scenario: A source patch is offered for a build failure
- **WHEN** a compile or sandbox incident names a package and the fix is a change in its sources
- **THEN** the consent menu offers a candidate that writes a patch under
  `/etc/portage/patches/<cat>/<pn>`, and applying it creates that file with an audit comment

#### Scenario: The overlay is not offered while a patch suffices
- **WHEN** a build failure is fixable by a user patch
- **THEN** the candidate list contains the patch level and no overlay copy; the overlay candidate
  appears only when a user patch cannot fix the failure

### Requirement: Audit comments for configuration edits
Every edit of `/etc/portage/package.*` made by the agent SHALL contain a `# aimerge: <date> <journal-id> <reason>` comment.

#### Scenario: A package.use edit
- **WHEN** the agent added a USE flag per an agreed decision
- **THEN** an audit comment with the journal-id stands next to the entry

### Requirement: Overlay registry
The aimerge overlay SHALL be registered in `/etc/portage/repos.conf` and carry for each entry metadata: the source ebuild, the reason, a reference to the journal-id; the entries SHALL be visible as higher priority than the main tree. The registration SHALL happen when the overlay is first written, together with the repository metadata that makes the location readable as a repository.

#### Scenario: Overlay priority
- **WHEN** the overlay contains a modified ebuild of a package
- **THEN** emerge uses the version from the aimerge overlay

#### Scenario: First overlay write registers the repository
- **WHEN** a repair copies the first ebuild into the aimerge overlay
- **THEN** `/etc/portage/repos.conf` contains an entry naming the overlay location with a priority
  above the main tree, and the overlay directory carries the repository metadata

#### Scenario: Repeated writes do not duplicate the registration
- **WHEN** further ebuilds are copied into an already registered overlay, or an operator already
  wrote a configuration file for the overlay
- **THEN** no second entry for the overlay appears and the operator's file is left unchanged

### Requirement: Removal suggestion after an upstream fix
When portage has been updated and the original ebuild contains the fix, aimerge SHALL detect this and propose removing the overlay entry; removal without user confirmation SHALL NOT be performed.

#### Scenario: The fix arrived in portage
- **WHEN** after `--sync` the tree contains the fixed ebuild
- **THEN** aimerge shows a proposal to remove the duplicate overlay entry
