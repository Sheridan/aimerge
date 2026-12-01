# gentoo-packaging Specification

## Purpose

Defines installing aimerge by means of the Gentoo package manager: the contents and
dependencies of the ebuild package, prompt-rules discoverability after installation,
build-phase isolation and the administrator post-install briefing.

## Requirements

### Requirement: Package installation via portage
aimerge SHALL be installable as `app-portage/aimerge` from the ebuild shipped in the
`packaging/app-portage/aimerge/` directory of the project repository and placed by the user
in a personal overlay; the package sources SHALL be available for anonymous fetch (no SSH keys).

#### Scenario: Standard installation
- **WHEN** the user added the ebuild to a personal overlay, accepted the live version and ran `emerge app-portage/aimerge`
- **THEN** the installation completes with code 0, the `aimerge` binary appears in PATH

#### Scenario: Version check after installation
- **WHEN** immediately after installation `aimerge --version` is run
- **THEN** the aimerge version is printed next to the portage version and exit code 0

#### Scenario: Fetch without credentials
- **WHEN** portage downloads the package sources on a machine without SSH access to GitHub
- **THEN** the download succeeds (anonymous HTTPS)

### Requirement: Prompt-rules discoverability after installation
The installed package SHALL include the prompt rules from `prompts/` and find them without an
environment variable and without depending on the current directory; when run from the project
checkout the rules SHALL be taken from the checkout.

#### Scenario: Running outside the checkout
- **WHEN** the installed aimerge is run from an arbitrary directory without `AIMERGE_PROMPTS_DIR`
- **THEN** the agent receives the full set of prompt rules and works

#### Scenario: Dev layout not broken
- **WHEN** aimerge is run from the repository checkout (there is `./prompts/`)
- **THEN** the rules are read from the checkout, development behaviour does not change

#### Scenario: Rules are missing
- **WHEN** the rules are found in none of the allowed locations
- **THEN** aimerge exits with an explicit error naming the directories it checked

### Requirement: Package runtime dependencies
The package SHALL declare runtime dependencies sufficient for the CLI to work on a clean
system: portage (the `emerge` binary and the importable python module `portage`) and `findmnt`;
optional tools (snapshots, time estimates, the git digest) SHALL NOT block installation.

#### Scenario: Importing portage with the installed interpreter
- **WHEN** after installation, from the environment chosen by the package, `import portage` is run
- **THEN** the import succeeds and `portage.VERSION` is available

#### Scenario: Missing optional tools
- **WHEN** the system lacks btrfs-progs / genlop / git
- **THEN** package installation and `aimerge --version` do not depend on that

### Requirement: Build-phase isolation from the live host
Building the package SHALL run only unit tests (without the integration marker) that require
no live emerge, LLM endpoint or system changes; integration tests in the build phase
SHALL NOT be run.

#### Scenario: The test phase in the build sandbox
- **WHEN** the build test phase runs in an environment without network access to the LLM endpoint
- **THEN** the test phase completes successfully on the unit tests

### Requirement: Default config on installation
The package SHALL ship a config template and place it as
`/usr/share/aimerge/aimerge.json.default`; if `/etc/portage/aimerge.json`
is missing, installation SHALL create it from the template with mode 0600 root:root. An
existing user config SHALL NOT be changed on installation or update.

#### Scenario: First installation
- **WHEN** `/etc/portage/aimerge.json` was missing on the system and the installation succeeded
- **THEN** the file is created with mode 0600, `aimerge --version` works immediately,
  and an LLM call with an empty `endpoint` fails with an explicit message to configure the config

#### Scenario: Updating over a user config
- **WHEN** the user edited `/etc/portage/aimerge.json` and a reinstall/update runs
- **THEN** the user's file remains unchanged

### Requirement: Post-install briefing
After installation the package SHALL print a short guide: the location and mode of the config
`/etc/portage/aimerge.json` (0600, mandatory `endpoint`), the own flags and the optional
tools for snapshots/estimates/digests.

#### Scenario: The post-install message
- **WHEN** the package installation completed successfully
- **THEN** the emerge output contains an instructions block about the config and optional packages
