# risk-tiers Specification

## Purpose
Classification of packages into five levels of impact on host operability; LLM decisions are
used by the consent gate, the snapshot trigger, autonomy and doctor warnings.

## Requirements

### Requirement: Five risk-tiers
Each package from the merge queue SHALL belong to one of five levels, each level SHALL have a
canonical name: 1 — `boot`, able to make the system unbootable; 2 — `shell`, able to make
shell login impossible; 3 — `network`, able to break the network subsystem and ssh login;
4 — `display`, able to make starting the graphical environment impossible; 5 — `rest`, the
remainder.

#### Scenario: Critical package
- **WHEN** `sys-libs/glibc` is present in the queue
- **THEN** it is assigned level 1 (`boot`)

#### Scenario: Regular application
- **WHEN** `app-editors/vim` is present in the queue
- **THEN** it is assigned level 5 (`rest`)

### Requirement: Classification performed by an LLM with a cache
A package's tier assignment SHALL be determined by an LLM based on the host snapshot of the
package (reverse dependencies against the installed tree and the state of the package's USE
flags), not on its name alone. Decisions SHALL be cached in `/var/lib/aimerge` and reused
without calling the model when the record key matches: package, the package's flag state and
membership in `@system`.

#### Scenario: Cache is reused
- **WHEN** the package is already classified in this cache and its flag layout has not changed
- **THEN** the tier is taken from the cache without an LLM call

#### Scenario: Cache does not stand in for a different flag set
- **WHEN** the cache has a record for the package with the `systemd` flag enabled, while the plan is built with `systemd` disabled
- **THEN** the tier from that record is not issued as the new one; the package is classified anew

#### Scenario: Operator declaration is not sent for resolution
- **WHEN** a package is declared by the operator and at the same time has a cache record and would fall under the heuristic layer
- **THEN** the declaration is applied; neither the cache, nor the heuristic layer, nor the model participated
### Requirement: Conservative default
If the LLM is unavailable or the package could not be classified, aimerge SHALL assume that the package is capable of affecting host operability (maximum caution: snapshot, fail-closed in `--noninteractive`).

#### Scenario: Model unavailable
- **WHEN** the LLM endpoint is unavailable during planning
- **THEN** packages are treated as potentially critical, the fail-closed non-interactive mode is preserved

### Requirement: Tier influence on other subsystems

The assigned tier SHALL be used by: the consent gate (rigor of justification), the
snapshot/archive creation trigger, the autonomy restriction in `--noninteractive` and doctor
warnings. Where a rule speaks of the tier of a package set (a queue, a repair variant action), the
set's tier applies — the strictest tier in it, not the presence of a `rest` package. The
justification SHALL be available machine readably (see "Classification response forms a run
aggregate").

#### Scenario: Tiers quota in the plan report
- **WHEN** a world plan with 300 packages has been formed
- **THEN** aimerge shows the distribution by tiers before the run is confirmed

#### Scenario: Autonomy looks at the strictest tier
- **WHEN** `--noninteractive` decides whether a queue of `shell`
  and `rest` tier packages may be merged
- **THEN** the queue counts as non-rest and autonomy is not applied

#### Scenario: A tier has a justification
- **WHEN** a package is assigned a tier
- **THEN** a justification and the way the tier was obtained are available next to the tier, not only the tier itself

### Requirement: Risk-tier communication goes by name
Any aimerge address to the operator about a risk tier SHALL name the tier by name, not by
number: the plan digest, the doctor report, the autonomy-matrix verdict with its
justification, the consent-dialog options, refusal justifications, the continue question. The
model SHALL receive the name vocabulary in the prompt and SHALL call tiers by name in
summaries and questions; a name outside the vocabulary SHALL be treated as a model response
failure, not as a tier.

#### Scenario: Plan digest names tiers in words
- **WHEN** the plan contains packages of tiers 1 and 5 and the LLM endpoint is configured
- **THEN** in the core lines and in the LLM summary the tiers are named `boot` and `rest`, tier numbers do not appear in those lines

#### Scenario: The model does not invent a tier
- **WHEN** the model's response to a summary request contains a tier missing from the vocabulary (e.g. `tier 7` or `critical`)
- **THEN** the response is treated as a schema failure: enrichment degrades normally, the invented name is not shown to the operator and is not written into machine fields

#### Scenario: Prompts receive the vocabulary from the service
- **WHEN** the agent system prompt and the package classification prompt have been assembled
- **THEN** both contain the tier scale from the risk-tiers vocabulary (the classification prompt also carries the ordinal number, because the model's answer is a number), no rewritten duplicate of the scale remains in the rule texts

#### Scenario: Matrix refusal is explained by name
- **WHEN** a non-interactive run refused a mutation because of a tier 2 package
- **THEN** the refusal justification names the tier `shell`, the tier number is absent from that text

### Requirement: Operator input accepts tier names
aimerge SHALL recognize a tier name in free operator input: the canonical token,
case-insensitive and ignoring hyphens/underscores, plus the localized tier label for the
current output language. A numeric tier reference SHALL continue to be recognized. An
unrecognized word SHALL NOT be treated as a tier.

#### Scenario: The operator named the tier in words
- **WHEN** in the consent dialog the operator typed "keep only rest"
- **THEN** the utterance is parsed as a reference to tier 5, the options are rebuilt without a "please specify the number" prompt

#### Scenario: The localized label is understood
- **WHEN** the output language is `ru` and the operator typed the localized label for the network tier
- **THEN** the utterance is parsed as a reference to tier `network`

#### Scenario: A number is still understood
- **WHEN** the operator typed the numeric tier reference "tier 1"
- **THEN** the utterance is parsed as a reference to tier `boot`, there is no parse failure

#### Scenario: A similar word is not a tier
- **WHEN** the operator typed "restricted packages update" (the word resembles `rest`, but it is a distinct term)
- **THEN** the utterance is passed on for parsing as free text, no tier was extracted from it

### Requirement: Ordinal number remains the machine contract
The tier ordinal number SHALL remain the value of machine contracts: strictness comparison
(`number <= 4` for the snapshot and the autonomy matrix), the color-gradient key, the tier
field in the tier cache and in plan data. The name SHALL be derived from the number by the
single vocabulary source; a custom tier name set via configuration is not provided.

#### Scenario: Snapshot threshold is computed by number
- **WHEN** the queue contains a `display` tier package
- **THEN** a restore point is created (the comparison used tier number 4), even though the texts name the tier by name

#### Scenario: The name cannot be overridden by config
- **WHEN** the configuration contains a key setting a custom tier name
- **THEN** it is not accepted as a valid setting (unknown key — a warning as for other unknown keys)

### Requirement: Package-set tier is the strictest in it
A package set (a merge queue, a repair variant action) SHALL have one tier — the strictest
of the tiers of the set's packages, that is the smallest ordinal number. A set without
computed tiers SHALL count as a set with an unknown tier and SHALL NOT equal tier `rest`.

#### Scenario: Mixed queue
- **WHEN** the queue contains packages of tiers `boot` and `rest`
- **THEN** the queue tier is `boot`

#### Scenario: Queue of only rest
- **WHEN** all packages in the queue belong to `rest`
- **THEN** the queue tier is `rest`

#### Scenario: Tiers were not computed
- **WHEN** no tier is determined for any package in the queue
- **THEN** the queue tier is unknown, and where a rule requires `rest`, the condition is not met

#### Scenario: Action touches packages of different tiers
- **WHEN** a repair variant modifies files of a `boot` tier package and of a `rest` tier package
- **THEN** the variant is attributed tier `boot`, not `rest`

### Requirement: Risk-tier cache key is the package and its flag state
The cache record key SHALL be the pair `category/name` together with a signed flag state of
this package: every flag from the package's flag set recorded as enabled or disabled. Flag
order and the package version are not part of the key. Only a flag belonging to the package
(declared in IUSE or belonging to a USE_EXPAND group the package touches) SHALL count as a
key flag. Deterministic tier hints remain `category/name` tier records and do not depend on
flag state.

#### Scenario: Package version does not re-derive the tier
- **WHEN** the cache has a tier for `dev-libs/glib` under certain flags, while the plan contains another version of the same package with the same flags
- **THEN** the tier is taken from the cache without an LLM call

#### Scenario: The package gained a new flag
- **WHEN** a flag missing from the recorded state was added to the package's IUSE
- **THEN** the key did not match, the package was classified anew, the record was updated with the new state

#### Scenario: The operator toggled a package flag
- **WHEN** the operator disabled a flag belonging to the package's flag set
- **THEN** the key did not match, the tier was re-derived; the previous record is kept and still serves the previous layout

#### Scenario: A flag outside the package's set does not change the key
- **WHEN** the operator toggled a global USE flag that is not in the package's flag set
- **THEN** the key matched, the tier was taken from the cache without an LLM call

#### Scenario: @system membership is part of the key
- **WHEN** the package's tier was obtained while the package was in `@system`, and the same package with the same flag layout ended up outside `@system`
- **THEN** the `@system` classification record is not issued for it; the package was classified anew

#### Scenario: Full snapshot is stored
- **WHEN** a package is classified and the record is written
- **THEN** the record contains a signed state of all effective host USE flags for this package, not only those included in the key

### Requirement: Classification relies on the host snapshot

Before querying the model, aimerge SHALL collect deterministic data about the package: which
packages it depends on and which **installed** packages depend on it. The request SHALL receive a
folded aggregate (counts by category, intersections with `@system`/`@world` and with already known
tiers), not a package listing; the aggregate SHALL have a cap with an explicit truncation marker.
Reverse dependencies on uninstalled tree versions are not passed in.

#### Scenario: Reverse dependencies are counted against the host
- **WHEN** the package has 165 installed packages depending on it, 7 of which are in `@system`
- **THEN** the request carries the dependent count, the distribution by category and the named intersections with `@system`; the full list of 165 CPVs is absent from the request

#### Scenario: Snapshot unavailable — classification is not blocked
- **WHEN** the portage API returned neither the flag state nor the dependency tree (non-Portage environment, read failure)
- **THEN** the package is classified by name, as before, the tier source is marked as obtained without evidence, the run is not interrupted

#### Scenario: Deterministic hint needs no snapshot
- **WHEN** the package is covered by a deterministic tier hint (`sys-libs/glibc`)
- **THEN** the tier is taken from the hint, collecting reverse dependencies and flags for this package was not performed and the LLM was not called

### Requirement: Risk-tier cache does not lose the known
A cache record SHALL be atomic: an interrupted read or an aborted write SHALL NOT leave a
partially written file that would lose known tiers. An unreadable, truncated or
schema-noncompliant cache SHALL produce a warning to the operator, an empty cache for this
run and continued operation. Records of the previous schema (key — only `category/name`)
SHALL be migrated once, the tier stored in them SHALL be used as history for the new
request, and not silently discarded.

#### Scenario: Aborted write does not zero the cache
- **WHEN** the process is killed while writing the cache
- **THEN** the previous complete readable copy remains on disk, the next run reads the known tiers without a loss warning

#### Scenario: Broken cache is visible to the operator
- **WHEN** the cache file is not valid JSON
- **THEN** a warning with the file path is printed to stderr, the cache counts as empty, packages are classified anew, the run is not interrupted

#### Scenario: Old records are not discarded
- **WHEN** the file contains a record of the previous schema (without flag state)
- **THEN** when classifying this package the previous tier is passed to the model as history, and the response is saved under a new-schema key

### Requirement: Risk-tier source is distinguishable
Each assigned tier SHALL carry its way of being obtained: `hint` (deterministic hint),
`declared` (declared by the operator in the directory), `cache` (cache record), `heuristic`
(heuristic layer), `llm` (model response), `operator` (named by the operator in reply to the
classification question), `fallback` (conservative value). The way of obtaining SHALL be
available wherever the tier is: in the plan digest, in the run artifact and in the report.

#### Scenario: A heuristic-layer tier does not look like a model answer
- **WHEN** the plan contains packages covered by a hint, by the cache, by the heuristic layer and by the model
- **THEN** each names its own way of obtaining, and heuristic-layer packages are not counted as resolved by the model

#### Scenario: Conservative value does not look like a resolution
- **WHEN** a package got its tier from the conservative value (model unavailable or call ceiling)
- **THEN** the way `fallback` is printed next to the tier, the distribution is not presented as a model result

#### Scenario: Declared and operator-named do not look like a model opinion
- **WHEN** one package is declared in the directory and the operator named the other in reply to the classification question
- **THEN** the first carries the way `declared`, the second — `operator`, neither is counted as a model response

### Requirement: Heuristic layer closes a distinguishable tail
Before querying the model, aimerge SHALL check whether tier `rest` follows from negative
snapshot signs: the package has no installed reverse dependencies, it is not in `@system`,
and its installed files contain no traces of service startup or critical content. The
heuristic layer SHALL assign only tier `rest` and SHALL stay silent if even one sign could
not be read. The heuristic layer SHALL NOT override hints and the cache.

#### Scenario: Traces of service startup — not a leaf
- **WHEN** the package has no installed dependents, but it installs an init script, `conf.d`, a unit file, `sysusers.d` or `tmpfiles.d`, PAM configuration, `xorg.conf.d`, firmware, a kernel module or an X module
- **THEN** the heuristic layer does not assign a tier, the package is resolved by a model call

#### Scenario: The tail closes without a model call
- **WHEN** the package has no installed dependents, is not in `@system` and such traces are absent from its files
- **THEN** tier `rest` is assigned by the heuristic layer with the way `heuristic`, the LLM was not called

#### Scenario: A package without dependents does not yet mean without danger
- **WHEN** the queue contains a bootloader or a network device firmware — packages that have no dependents by construction
- **THEN** neither of them received `rest` from the heuristic layer

#### Scenario: Heuristic layer does not guess when the snapshot is unavailable
- **WHEN** the installed file contents or the dependency tree could not be read
- **THEN** the heuristic layer stays silent, the package is classified as before — by the model or by the conservative value

#### Scenario: Hint and cache stay higher priority
- **WHEN** a package is covered by a deterministic hint or has a cache record
- **THEN** the tier's way remains `hint` or `cache`, the heuristic layer does not participate

### Requirement: Package tier is defined by the response about that package
A package's tier SHALL be considered only a response obtained by a call that asked about
this very package. A response covering several packages with a single object SHALL be
rejected entirely: no tier from it is accepted or written to the cache.

#### Scenario: Batch response does not become a tier
- **WHEN** the model answered with a single object covering several plan packages at once
- **THEN** no tier was assigned to any of them, they remain unresolved, the cache is unchanged

### Requirement: Model calls are bounded by a run ceiling
The number of model calls per run SHALL be bounded by the `tier_max_calls` and
`tier_max_seconds` settings (zero removes the bound). A package that did not fit into the
ceiling SHALL receive a conservative tier with the way `fallback`, SHALL be counted in the
plan summary and SHALL NOT be written to the cache, so the next run resolves it anew.

#### Scenario: A long plan does not wait for a model answer forever
- **WHEN** the plan requires 673 model calls and the ceiling is 90 calls
- **THEN** after the bound is reached the remaining packages receive a conservative tier, the plan summary prints the number of unresolved packages, the run continues

#### Scenario: Autonomy beyond the ceiling stays fail-closed
- **WHEN** `--noninteractive` received a plan in which part of the packages did not fit into the ceiling
- **THEN** autonomy was not applied: the set's tier is stricter than `rest`, the run exited with a non-zero code and an explanation

#### Scenario: Ceiling does not poison the cache
- **WHEN** a package received a conservative tier because of the ceiling, and the next run reached it
- **THEN** there is no record of this package in the cache, it is resolved by a model call and written under its own key

#### Scenario: The bound can be removed
- **WHEN** `tier_max_calls` and `tier_max_seconds` equal zero
- **THEN** the loop resolves all plan packages with the model, as before the ceiling existed

### Requirement: Classification ceiling asks the operator

In an interactive run, the classification budget bound SHALL not silently apply a conservative
tier, but ask the operator one question: enough or continue. Before the question a preliminary
summary SHALL be printed (spec `progress-logging`: "Preliminary analysis summary"). The answer
"continue" SHALL shift the bound by one more budget segment and later repeat the question; EOF and
interruption SHALL mean "enough". Outside interactive mode there SHALL be no question.

#### Scenario: A lengthy exploration is visible and the operator chooses
- **WHEN** 90 of 673 packages are classified, 10 minutes have passed and the run is interactive
- **THEN** the preliminary distribution by tiers, the number classified and remaining are printed and a continue question is asked; before the answer the unclassified packages are not assigned a conservative tier

#### Scenario: The operator asks to continue
- **WHEN** the operator answered "continue"
- **THEN** model classification continued for the next budget segment, the question was repeated after the new bound, previously obtained tiers were not revised

#### Scenario: The operator said "enough"
- **WHEN** the operator answered against continuing or detached from the console (EOF, ctrl-c)
- **THEN** the remaining packages received a conservative tier with the way `fallback`, the run continued without mutations up to the consent dialog

#### Scenario: Non-interactive does not ask
- **WHEN** the budget bound was reached in a `--noninteractive` run
- **THEN** there are no questions, the unclassified packages received a conservative tier, autonomy stayed fail-closed

#### Scenario: Classification question does not stand in for consent
- **WHEN** the continue-classification question is asked in an interactive run with a later mutation
- **THEN** the single consent question before the mutation is asked separately, and the answer to the classification question does not count as consent

### Requirement: Operator tiers are declared in a directory

The operator SHALL be able to declare a package's tier with a file in
`/etc/portage/aimerge/tiers/<tier>`: a directory named by the tier (or its ordinal number), files
with any names inside, each line holding `category/name` or `=category/name-version`. A declared
tier SHALL apply instead of any exploration — snapshot, heuristic layer, model call — and SHALL
override a hint, a cache record and a model response, without changing cache records.

#### Scenario: Blank lines and comments are free
- **WHEN** a declaration file contains blank lines and lines starting with `#`
- **THEN** they yield neither a tier nor a warning, the remaining lines are applied

#### Scenario: A declared package is not explored
- **WHEN** `app-misc/yazi` is declared in `tiers/rest/` and the plan contains it
- **THEN** the tier is taken from the declaration, no snapshot was gathered for the package, the LLM was not called, the digest shows the tier's way as `declared`

#### Scenario: Declaration overrides an explored tier
- **WHEN** the cache has an explored tier for a package, and the operator added it to `tiers/boot/`
- **THEN** the declared tier `boot` is applied, the cache record is kept unchanged, the tier's way is `declared`

#### Scenario: Declaration removed — earlier exploration is valid again
- **WHEN** the operator removed the package's line from `tiers/boot/`, the cache record under the same key remained
- **THEN** the next run applied the tier from the cache, the way is `cache`

#### Scenario: Declaration is stricter than the built-in hint
- **WHEN** a package has a built-in deterministic tier hint, and the operator declared it in a directory of another tier
- **THEN** the operator's declaration is applied, the way is `declared`

#### Scenario: Declaration does not depend on flags
- **WHEN** the operator declared a package tier `network`, then toggled its USE flags
- **THEN** the declared tier is applied without revision and without a model call

### Requirement: Tier declaration is not read silently
The declarations directory SHALL be read with warnings, not silent ignoring: an unknown tier
directory name, a line of unsupported form, a package declared in several tiers at once, and
an unreadable file or directory SHALL be printed to stderr with the path (for a line — with
the line number). A package declared in several tiers SHALL receive the strictest of them. A
directory read failure SHALL NOT interrupt the run.

#### Scenario: Typo in the tier name is visible
- **WHEN** `/etc/portage/aimerge/tiers/` contains a directory `netowrk`
- **THEN** a warning with that name is printed to stderr, none of the packages from it received any tier

#### Scenario: Unsupported line is skipped and named
- **WHEN** a declaration file contains the line `>=dev-libs/glib-2 slots and use deps`
- **THEN** the line is skipped, the warning names the file and the line number, the remaining lines of the file are applied

#### Scenario: Two tiers of one package resolve toward strictness
- **WHEN** a package is declared both in `tiers/boot/` and in `tiers/rest/`
- **THEN** `boot` is applied, a warning naming both paths is printed

#### Scenario: Unreadable directory does not break the run
- **WHEN** the declarations directory exists, but one of its files cannot be read (permissions, a deleted file)
- **THEN** a warning with the path goes to stderr, this file contributes no declarations, the tiers of the remaining packages are determined as usual

### Requirement: Operator-named tier acts until the end of the run

Free text in reply to the classification continue question SHALL be parsed by the tier-name
recognition rule: canonical token, localized label or numeric reference. Exactly one recognized
tier SHALL be assigned to the packages named in the utterance, otherwise to all still-unclassified
packages, with the way `operator`; such a tier SHALL act until the end of the run and SHALL NOT
enter the cache. An utterance with no tier or several tiers SHALL assign nothing and repeat the
question.

#### Scenario: The operator closed the remainder with one word
- **WHEN** in reply to the classification question the operator typed that the rest is `rest` (output language `ru`), or the same phrasing naming the localized label for the network tier
- **THEN** all still-unclassified packages received a tier with the way `operator`, the loop was not continued with the model, nothing was written to the cache

#### Scenario: The operator fixed a single package
- **WHEN** the utterance names a package and a tier — "`sys-apps/portage` is boot"
- **THEN** the tier is assigned to this package only with the way `operator`, the other classified and unclassified packages are untouched

#### Scenario: Tier not recognized — tier not invented
- **WHEN** the utterance names no tier or names several different tiers
- **THEN** no package received a tier, the question is repeated with a hint about the answer's form

### Requirement: Declarations are read-only for aimerge
The directory `/etc/portage/aimerge/tiers` SHALL be read-only for aimerge: no run, including
a consent-selected scenario, SHALL write into it. A tier named by the operator in reply to
the classification question SHALL act only for this run, and together with it a ready
declaration line and the path of the file to write it into SHALL be printed, so the
intention outlives the run by the operator's own hands.

#### Scenario: What was said in the run is pinned by hand
- **WHEN** the operator named a tier in the classification question
- **THEN** stderr shows a line of the form `dev-libs/glib` and the path `/etc/portage/aimerge/tiers/network/aimerge`, and no file in the directory was changed

#### Scenario: No scenario edits the tiers directory
- **WHEN** the consent dialog selected a repair or merge scenario in a run where the operator had named tiers
- **THEN** `/etc/portage/aimerge/tiers` is unchanged (only those `/etc/portage` files that belong to the selected config-edit channel were changed)

### Requirement: Tier distribution is independent of traversal
The plan's final tier distribution SHALL be determined only by the plan's contents and the
cache's contents: the value of `tier_concurrency` and the package traversal order SHALL NOT
change any assigned tier. With concurrency greater than one, writes to the cache SHALL be
serialized, and the cache file SHALL remain readable after any number of parallel
classifications.

#### Scenario: One queue — one distribution
- **WHEN** the very same plan is classified at `tier_concurrency` 1 and at a larger value, with packages reordered
- **THEN** the tiers and their ways match package by package

#### Scenario: Parallel classification does not corrupt the cache
- **WHEN** several workers finish classification concurrently
- **THEN** the cache file remains valid JSON with all records, and no loss warning is printed

### Requirement: Classification response forms a run aggregate

The classification responses of a run SHALL be collected into one structured document: per plan
package — the tier, how it was obtained, the justification and the evidence used. The
justification SHALL be model text where the tier came from the model (including a hit in a
previous run's cache) and deterministic where there was no model; a justification invented on
behalf of the model SHALL NOT be composed. The document is written once per run and SHALL outlive
it.

#### Scenario: Packages are tiered with justifications at once
- **WHEN** the classification loop is completed for a plan of 145 packages
- **THEN** one document contains the tier, way, justification and compressed evidence of every package, rather than 145 separate inserts into the context

#### Scenario: Answer from a past run's cache is not anonymous
- **WHEN** a package's tier was taken from the cache and the model was not called in this run
- **THEN** the justification from the cache record is present in the aggregate on a par with fresh responses

#### Scenario: Deterministic tier does not pretend to be a model opinion
- **WHEN** a package got its tier from a hint, the heuristic layer or the conservative value
- **THEN** the aggregate names the way, the justification is marked as deterministic and is not attributed to the model

#### Scenario: Operator's word is separated from the model's word
- **WHEN** the operator themselves assigned a package to a tier (a declaration in the directory or in reply to the classification question), while the model answered for the other packages
- **THEN** in the aggregate this package carries the way `declared` or `operator`, and its justification does not look like a model response

### Requirement: Aggregate truncation does not lose the strict
When the budget is short, the shared context SHALL receive the aggregate truncated by whole
packages starting from tier `rest`: the truncation SHALL be marked with the number of cut
packages and the path to the full document, and packages of strict tiers SHALL be kept.

#### Scenario: Long aggregate is truncated honestly
- **WHEN** the document does not fit into the shared-context budget
- **THEN** packages are cut starting from `rest`, the cut count and the path to the full document are printed, packages of strict tiers are kept

### Requirement: Classification is isolated from the shared context
Classification requests, model reasoning and its raw responses SHALL NOT enter the agent's
tool-cycle history, the consent-dialog memory, the rounds' correspondence, or the responses
aggregate. Only structured content (tier, justification, parsed response) SHALL be passed
from a classification response into the shared context. This SHALL hold independently of the
verbose-output flag: `-v` prints a dump to stderr and does not change the shared context's
contents.

#### Scenario: Model reasoning stays outside the context
- **WHEN** the model's response contained reasoning and text around the JSON
- **THEN** those lines did not reach the aggregate, the agent's history or the consent-dialog rounds; the aggregate holds only the parsed response

#### Scenario: Verbose output does not open the floodgate
- **WHEN** the run goes with `-v`
- **THEN** the classification request dump is printed to stderr, the shared context and the aggregate are unchanged compared to a run without `-v`
