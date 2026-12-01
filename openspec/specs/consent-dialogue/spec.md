# consent-dialogue Specification

## Purpose
A single interactive consent dialogue before any mutation: a numbered list of executable whitelist scenarios with a restore point contract, operator free text as the model channel, refusal — zero changes to the system.

## Requirements

### Requirement: Single consent dialogue before mutation
In an interactive run without `--pretend` aimerge SHALL, before any mutation (protect, merge, fix), ask a single consent question — a numbered list of executable scenarios, each with a description of its consequences and the risk tiers it touches, named by their names from the risk-tiers dictionary. It replaces the binary "Proceed? [y/N]" and the silent creation of a restore point. Before an explicit choice nothing SHALL be created: no restore point, no edits, no merge run.

#### Scenario: Clean plan in interactive mode
- **WHEN** an interactive `aimerge -uDN @world` received a clean plan of 12 packages
- **THEN** a list is shown with a single executable merge scenario (12 packages, tiers named by name) and exits; before the operator answers no restore point is created and emerge without pretend has not been run

#### Scenario: Degraded plan
- **WHEN** the plan-triage verdict is "degraded" (a conflict, a mask, a world file)
- **THEN** the list contains one scenario per fix plus "merge as is" with a list of excluded packages; choosing a fix scenario is executed by the system, then the plan is rebuilt and the dialogue continues

#### Scenario: Plain interactive no longer stays silent
- **WHEN** an interactive run without `-a` reaches a mutation
- **THEN** the consent dialogue is asked; an "abort" reply ends the run without a single change to the system and with a non-zero code

#### Scenario: Non-interactive without a dialogue
- **WHEN** a run with `--noninteractive` (or a non-TTY) reaches a mutation
- **THEN** no questions are asked; the autonomy matrix and the audit decide as before, the restore point is created automatically by the tier trigger

### Requirement: All dialogue options are executable
Every numbered consent-dialogue option SHALL be an executable whitelist scenario: the item text is mechanically tied to a typed action of the apply channel (rendered from a typed spec, executed through the single mutation point with auditing). "Do it by hand" options do not exist in the list; advice that the system cannot execute is printed outside the numbered list. The model may order, group and comment on options, but SHALL NOT invent executable actions absent from the whitelist.

#### Scenario: No manual items
- **WHEN** no executable whitelist action exists for a finding
- **THEN** it is not in the numbered list but printed as a separate line "the system cannot execute this yet"

#### Scenario: Item text = action
- **WHEN** the operator selects the item "unmask dep: add … to package.accept_keywords"
- **THEN** exactly the edit action from which the item text was rendered is executed, and it is recorded in the decisions journal

### Requirement: Operator free text is returned to the model
An operator reply that is not a number SHALL be passed to the agent into the same analysis context; tier names in it SHALL be understood as pointing at a tier (`risk-tiers`); the agent SHALL answer/clarify/rebuild the options (still typed only) and ask again. Dialogue rounds (a round = one operator reply) SHALL NOT be limited in number; a round counter is not printed. Guaranteed exits are available in every round: the abort option, EOF, ctrl-c — all mean "execute nothing".

#### Scenario: Clarifying with text
- **WHEN** instead of a number the operator typed "can't jemalloc be worked around without masks?"
- **THEN** the agent parsed the question in the same context and asked a new question with an updated list of options; the system is unchanged

#### Scenario: A tier request is understood without a number
- **WHEN** the operator typed "what here is network tier and can we go without it?"
- **THEN** the reply is understood as pointing at the `network` tier, the agent listed the packages belonging to it and rebuilt the options; there is no counter-question about the tier number

#### Scenario: Fed up — exited
- **WHEN** the operator chose abort on the fifth dialogue round
- **THEN** the run ends without system changes; no earlier round was interrupted by a limit

### Requirement: Restore point is part of the consent contract
The consent-dialogue question SHALL include a restore point contract block (its content and disclosure honesty — the "Restore point contract in interactive consent" requirement of the `system-rollback` spec). The block is printed before the point is created: at the moment the question is shown there SHALL be neither a snapshot nor an archive for this run on disk.

#### Scenario: Block before creation
- **WHEN** the consent dialogue showed a block with a snapshot path for a tier≤4 queue
- **THEN** before the operator answers no snapshot/archive for this run is created; after "y" the restore point is created as the first operation

### Requirement: Merge entry distinguishes unavailable from empty queue

The merge scenario in the consent dialogue SHALL distinguish an unavailable queue from an
empty one: with an unavailable plan the item shows "queue unknown", with a truly empty
queue — "0 package(s)". The restore point contract for an unavailable queue promises a
point as for a queue with protected packages (the `system-rollback` spec).

#### Scenario: An unavailable queue is not an empty one
- **WHEN** the plan could not be built (resolver unavailable) and the consent dialogue shows the merge item
- **THEN** the item reads "queue unknown" (not "0 package(s)"), the restore point contract promises a point as for a queue with protected packages

#### Scenario: A truly empty queue is honest
- **WHEN** the plan is built and there is genuinely nothing to update
- **THEN** the merge item shows "0 package(s)" — a truthful state, not a consequence of a parsing failure

### Requirement: Advisory reply to free text

The free text of the consent dialogue SHALL be conducted as an adviser-dialogue round: operator
replies, model answers and applied fixes accumulate between rounds and, at the context limit, are
compressed into a deterministic digest of earlier rounds. The agent SHALL first answer the
operator (when facts are missing — via read-only analysis tools), then rebuild the options and ask
again. A model-channel failure SHALL NOT abort the run: a note above the menu, the round's exits
are preserved.

#### Scenario: A question gets an answer, not a refusal
- **WHEN** the operator asked "what is edk2-bin for?" and the answer is not among the input menu's facts
- **THEN** the agent answered the question (if needed — via read-only tools: logs, world, web), then showed the menu with options; no action was executed

#### Scenario: Context is remembered between rounds
- **WHEN** in the third round the operator asks "why did you recommend this option first?"
- **THEN** the answer builds on the replies of previous rounds; once a long history accumulates the dialogue continues after earlier rounds are compressed into a digest of applied fixes and the latest replies

#### Scenario: A channel failure does not break the dialogue
- **WHEN** free text caused a model-channel failure (endpoint unavailable, an unexpectedly shaped reply, an internal parsing error)
- **THEN** a note is printed above the menu, the menu is redrawn, the run is not aborted; abort/EOF/ctrl-c remain available

### Requirement: Tier-parsing question does not substitute for consent
The question about continuing risk-tier parsing (the `risk-tiers` spec) SHALL be asked in the
plan phase, before any system change, and SHALL not count as consent to a mutation: the consent
dialogue after it is asked as usual. No consent-dialogue scenario SHALL write to the declared
tier directory `/etc/portage/aimerge/tiers`.

#### Scenario: An answer to the parsing question is not consent yet
- **WHEN** the operator answered with a localized stop word ("enough") to the question about continuing tier parsing and the run implies a mutation
- **THEN** the consent dialogue is asked separately, and nothing is merged or created before a choice is made in it

#### Scenario: A named tier does not turn into a config edit
- **WHEN** the operator named a tier in the parsing question and then chose merge in the consent dialogue
- **THEN** `/etc/portage/aimerge/tiers` is unchanged, the merge is performed, and stderr prints a ready declaration line and the path where the operator can pin the tier themselves

### Requirement: Tier and rationale answer comes from the aggregate
A question from the operator about tiers and tier rationale SHALL be answered from the
classification answer aggregate (see `risk-tiers`: "The classification answer forms the run
aggregate"), not from a retelling of the tier counter: the document is supplied at once, in
full within the context budget.

#### Scenario: "Why this package has this tier" is answered to the point
- **WHEN** the operator asked why `app-editors/vim` is classified as `rest` and `dev-libs/glib` as `network`
- **THEN** the answer is assembled from the aggregate's rationales and evidence for the named packages, stating how each tier was obtained; the operator did not get a counter retelling like "5 packages, rest"

#### Scenario: Rationales are supplied at once and once only
- **WHEN** in one round the operator asked several questions about tiers
- **THEN** the classification document is passed to the model once per round, within the budget; when truncated, the answer names the path to the full document, not "the first few packages"
