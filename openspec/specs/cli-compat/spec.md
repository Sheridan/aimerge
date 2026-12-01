# cli-compat Specification

## Purpose
Defines the compatibility of the aimerge CLI with stock emerge: end-to-end flag and exit-code passthrough, own mode flags, the pretend/ask interception and the binding of the project version to the portage version.

## Requirements

### Requirement: Emerge flag passthrough
aimerge SHALL accept the full set of emerge options, pass them to stock emerge unchanged and exit with the exit code of the emerge it ran.

#### Scenario: Stock run
- **WHEN** the user runs `aimerge -uDN @world` and all builds finish successfully
- **THEN** aimerge passes the emerge flags through, prints its output and exits with code 0

#### Scenario: Invalid flag
- **WHEN** the user passes a flag unknown to emerge
- **THEN** aimerge shows the stock emerge error and exits with its error code

### Requirement: aimerge's own flags
aimerge SHALL recognize its own flags `--noninteractive`, `--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences` (and its short alias `--i-understand-the-risks`) and `--changelog` at any argv position by full exact match (not by prefix), a repeated flag is idempotent, and SHALL NOT pass them to emerge; the remaining arguments are passed unchanged.

#### Scenario: Flags invisible to emerge
- **WHEN** the user runs `aimerge --noninteractive -uDN @world`
- **THEN** emerge receives only `-uDN @world`, and aimerge enables non-interactive mode

#### Scenario: Fully unattended
- **WHEN** both own flags are passed
- **THEN** aimerge runs without asking and applies the agent's decisions on all risk-tiers

#### Scenario: Exact match instead of a prefix
- **WHEN** the user passes the argument `--noninteractiveX`
- **THEN** the flag is not recognized as an own flag and is passed to emerge unchanged

#### Scenario: Responsibility flag alias
- **WHEN** `aimerge --i-understand-the-risks -uDN @world` is run
- **THEN** emerge does not receive this argument, and aimerge runs in full-responsibility mode

#### Scenario: Both names of one flag
- **WHEN** both the long flag and its alias are passed
- **THEN** full-responsibility mode is enabled once, the behaviour does not differ from a single flag

### Requirement: Version and help meta-flags
aimerge SHALL recognize `--version`/`-V` and `--help` only when they are the first argv argument: print the version (aimerge and portage) or its own help and exit, without checking version compatibility and without running emerge. At any other position these strings SHALL be passed to emerge as ordinary arguments.

#### Scenario: Version as the first argument
- **WHEN** `aimerge --version` is run
- **THEN** the aimerge and portage versions are printed, emerge is not run, exit code 0 (non-zero only if portage is unavailable)

#### Scenario: Help as the first argument with incompatible portage
- **WHEN** `aimerge --help` is run and the portage/aimerge versions are incompatible
- **THEN** help for aimerge's own flags is printed, emerge is not run, exit code 0 (the compatibility gate does not block help)

#### Scenario: Meta-flag not in the first position
- **WHEN** `aimerge -p --help` is run
- **THEN** `--help` is passed to stock emerge as an argument, aimerge's own help is not printed

### Requirement: Resumption via --resume
aimerge SHALL recognize `--resume`: when an unfinished aimerge run exists — continue it with the saved context without passing `--resume` to emerge; when no such run exists `--resume` SHALL be kept in the arguments and passed to stock emerge (resuming emerge's own merge), and the run is handled by aimerge as a normal one, without resuming an old run.

#### Scenario: Resuming an aimerge run
- **WHEN** the runs directory contains an unfinished run and `aimerge --resume ...` is run
- **THEN** the run continues from the saved state and incident context, emerge does not receive `--resume`

#### Scenario: No aimerge run — passthrough to emerge
- **WHEN** there are no unfinished aimerge runs and `aimerge --resume` is run
- **THEN** emerge is run with `--resume` as is (stock emerge semantics); the old aimerge run is not resumed, a normal new run is registered instead

### Requirement: Version tied to portage
The aimerge version SHALL equal the version of the portage it runs on. At startup aimerge SHALL check that the `major.minor` of the portage version equals the `major.minor` of the aimerge version; on a mismatch — print a message and exit with a non-zero code without performing any emerge actions. The check SHALL NOT apply to modes that neither run emerge nor use the portage python API: `--version`/`-V`, `--help`, `--changelog`.

#### Scenario: Compatible versions
- **WHEN** aimerge 3.0.82.2 is run with portage 3.0.83
- **THEN** the check passes (3.0 == 3.0) and work continues

#### Scenario: Incompatible versions
- **WHEN** aimerge 3.0.82.2 is run with portage 3.1.0
- **THEN** aimerge prints a python-API incompatibility message and exits with a non-zero code

#### Scenario: Bypassing the check
- **WHEN** portage is incompatible and `aimerge --changelog` is run
- **THEN** the news digest is generated without running emerge, exit code 0

### Requirement: systemd-only support
aimerge SHALL support only systemd systems: agent recommendations and system actions SHALL use systemd tools (systemctl etc.) and SHALL NOT produce scenarios for openrc. Before any system changes aimerge SHALL check the init and, on non-systemd, SHALL refuse without starting emerge; modes without system changes (plan, news digest, meta-flags) work with a warning.

#### Scenario: Service recommendation
- **WHEN** a decision requires restarting a service
- **THEN** the agent proposes an action via systemctl, without mentioning openrc commands

#### Scenario: Host without systemd
- **WHEN** `aimerge app-editors/vim` is run on an OpenRC host
- **THEN** the run ends with a refusal stating that only systemd systems are supported; emerge was not run, the system is unchanged

#### Scenario: Plan on a non-systemd host
- **WHEN** `aimerge -pNuDN @world` is run on an OpenRC host
- **THEN** a warning about the missing systemd is shown, the plan is generated, emerge is run only in pretend mode

#### Scenario: Meta-flags do not require systemd
- **WHEN** `aimerge --version` is run on an OpenRC host
- **THEN** the version is printed, exit code 0

### Requirement: --pretend dominance over --ask
When both `--pretend` (including `-p` and clusters like `-ap`) and `--ask`/`--ask-forever` are present, aimerge SHALL run only the plan phase: stock emerge pretend output with enrichment, without a question about continuing, and SHALL NOT start a merge run; the exit code is the exit code of the pretend run. A merge run is not started for any operator reply.

#### Scenario: The `-a -p` combination does not install
- **WHEN** `aimerge -a -p app-editors/vim` is run and the operator is ready to answer "y" to any question
- **THEN** the enriched pretend output is shown, "Proceed?" is not asked, merge was not run, the exit code is the pretend run's code

#### Scenario: The `-ap` cluster
- **WHEN** `aimerge -ap app-editors/vim` is run
- **THEN** the run behaves like `-a -p`: only the plan phase, without a question and without a merge

#### Scenario: `-a` without `-p` confirms and installs
- **WHEN** `aimerge -a app-editors/vim` is run (without `--pretend`) and the operator answered "y"
- **THEN** after the enriched plan "Proceed?" is asked and on "y" a merge run is performed (previous behaviour)
