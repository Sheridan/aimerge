# Design

## Context

See `proposal.md` for motivation. The state that shapes the approach:

- Language split today: `README.md` (557/686 lines Russian), `DECISIONS.md` (48/56),
  `LIVE_CHECKS.md` (573/1005), all 15 specs in `openspec/specs/` (131 requirements, roughly
  70–78 % Russian lines). English already: `prompts/rules/*.md`, `packaging/**`,
  `pyproject.toml`, `opencode.json`, and the source itself (96 Russian-bearing lines out of
  9 803).
- Most Russian left in `src/` and `tests/` is not prose but **traceability anchors**:
  comments and docstrings of the shape `spec: <capability> «<Russian requirement title>»`,
  plus `spec: «<title>»`. Translating them requires knowing the English requirement titles,
  which do not exist until the specs are translated.
- Cyrillic in `src/` also appears as **data**, in three distinct kinds: the intentional
  bilingual output layer (`plan.BUDGET_PROMPTS`, `plan.RETRY_NOTES`, `tiers.TIER_LABELS`),
  the reply-recognition vocabulary (`plan._CONTINUE_WORDS`/`_STOP_WORDS`,
  `tiers._LABEL_STEMS` and tier/consent regexes, `consent.ANSWER_TRIGGERS`) and two
  Russian-only service strings (`tiers.ANSWER_BANNER`, mirrored in `triage.py:186`, and the
  declaration-skip warning at `tiers.py:477-478`). Only the third kind is translated.
- There is no `docs/` directory, no CI configuration and no path-registry module: paths live
  as module constants (`config.CONFIG_PATH`, `state.RUNS_DIR`, `tiers.CACHE_PATH`,
  `tiers.DECLARED_DIR`, `journal.JOURNAL_PATH`, `gate.AUDIT_PATH`, `rollback.SNAP_BASE`,
  `rollback.ARCHIVE_BASE`, `overlay.OVERLAY_ROOT`, `prompts.GENERATED_DIR`,
  `changelog.NEWS_DIR`, `whitelist.WORLD_FILE`, plus the changelog git cache default).
- Enforcement venue matters: `packaging/app-portage/aimerge/aimerge-9999.ebuild` runs the
  unit-test suite during the build, so a pytest-based check is enforced on every install,
  while a manual script or a hook would not be.

## Goals / Non-Goals

**Goals:**

- One language for everything a reader reads: English in docs, specs and comments, with
  narrowly-listed exemptions.
- README is a complete reference for the observable surface, and its completeness is
  mechanically checked against the source of truth instead of against memory.
- Zero behaviour change except the two Russian-only service strings.
- A durable rule so future OpenSpec artifacts are written in English without repeating the
  instruction.

**Non-Goals:**

- No translation of `openspec/changes/archive/**` (historical record; 54 changes).
- No removal or restructuring of the bilingual layer, and no new locale mechanism — only a
  recorded intent (see the `documentation-language` requirement on the transitional design).
- No change to CLI parsing, config schema, autonomy rules, file layout or exit codes; no new
  runtime module, command or dependency.
- No second README in Russian: one English README is the single source of truth, because
  `pyproject.toml` (`readme = "README.md"`) and the ebuild both ship exactly that file, and
  a translated sibling would re-create the drift this change removes.
- No change to `metadata.xml` (author name stays as spelled) and no new `docs/` tree.

## Decisions

### D1. Translate specs first, comments second, README last
The spec-title anchors in comments can only be finalised once the English requirement titles
exist, and the README reference sections are cheapest to verify after the specs name the
behaviour precisely. Order: `openspec/specs/**` → `src`+`tests` comments and docstrings →
the two service strings → `README.md` rewrite → `DECISIONS.md`/`LIVE_CHECKS.md` → the two
coverage tests. Alternative considered: translating file-by-file across the tree at once —
rejected because it forces a second pass over every anchor.

### D2. Anchor retargeting is derived from the spec diff, not re-invented by hand
For each translated spec, the mapping old-title → new-title is extracted from the file diff
(requirement headings before and after), and comment anchors are rewritten mechanically from
that map. Translation keeps requirement titles as literal translations of the same
behaviour, so the mapping is 1:1 and requirement counts per capability must be unchanged
(131 total, verified with `openspec list --specs`). Alternative: anchor by requirement number
— rejected, numbering shifts when requirements are added.

### D3. Language enforcement uses a comment-aware scan, not a whole-file grep
`tests/test_docs_language.py` checks two things: (a) documentation files
(`README.md`, `DECISIONS.md`, `LIVE_CHECKS.md`, `openspec/specs/**`, `prompts/**`,
`pyproject.toml`, ebuild) contain no Cyrillic outside an explicit exemption list; (b) for
every `*.py` under `src/aimerge` and `tests`, scanned with `tokenize`/`ast`, only COMMENT
tokens and docstring nodes must be free of Cyrillic — string literals are not inspected.
That distinction is exactly the docs-versus-data boundary the specs draw, so the bilingual
layer needs no allowlist and cannot be broken by the check. Alternative: plain
`grep -P "\p{Cyrillic}"` over the tree — rejected: it flags the intentional localized data and
would be satisfied only by deleting the localization layer.

### D4. Coverage enforcement is a pytest test that reads README as text
`tests/test_docs_coverage.py` cross-checks the README against the source of truth:
`flags.OWN_FLAGS` plus the meta and intercepted flags, `config.DEFAULTS` plus alias and
removed keys and the nested `agent` key, `ui.LLM_KEYS` and the color-name whitelist for
`llm_colors`, the exit-code set (asserted to be present in `cli.py` and named in the README),
the environment-variable names collected from source text, and an explicit inventory of path
constants imported from the modules that define them. Matching is a token-presence test over
the README text, so the prose may be organised freely; a missing token fails the test and is
named in the assertion message. Alternatives considered: generating README tables from code
— rejected, the README is operator-facing prose and generation would strip explanation;
a separate lint script — rejected, nothing runs it (see Context). Because the ebuild runs
unit tests, a doc gap fails package build, which is the intended pressure.

### D5. README keeps one file and gains three reference sections
Existing narrative sections are translated in place; three new sections are added —
“Command-line reference” (own/meta/intercepted flags, injected colour flag, parsing caveats,
exit codes, environment variables), “Configuration reference” (path, format, permissions,
creation, precedence, every key, aliases and validation) and “Data layout” (table: path,
relocated by, created by, contents, retention, operator-owned marker) — plus a short
“Development and credits” section naming opencode and OpenSpec. Alternative: split a `docs/`
tree — rejected for the same reason as the sibling-README decision, and because the ebuild
and `pyproject.toml` reference only `README.md`.

### D6. The two service strings become English constants at their existing sites
`tiers.ANSWER_BANNER` and its `triage.py` mirror become English text, and the
declaration-skip warning states the accepted atom syntax in English. Their artifact paths and
JSON keys are untouched, so `tier-answers.json` consumers and the digest wording that points
at the file are unaffected; `tests/test_tier_answers.py:232` is updated in the same commit.
Alternative: make these strings follow `language` — rejected: the console-output requirement
fixes service lines as English, and the language plumbing exists for LLM output only.

### D7. English-only artifacts are pinned in `openspec/config.yaml`
A project `context` entry states that OpenSpec artifacts and specification files are written
in English. Alternative: a note in `DECISIONS.md` only — rejected, context is what the
artifact-generation workflows actually read.

### D8. `DECISIONS.md` is translated and gains one entry
Existing entries are translated faithfully, preserving dates, decision content and the
references to archived change paths (paths are not renamed). One new entry records the
transitional status of the bilingual layer and the intended language-independent end state,
satisfying the `documentation-language` requirement.

## Risks / Trade-offs

- Semantic drift while translating ~2 000 Russian lines of specifications → translate one
  capability per commit, keep requirement and scenario counts identical per file, keep
  WHEN/THEN structure and technical tokens verbatim, then re-run `openspec validate` in
  strict mode and compare `openspec list --specs` counts before and after.
- Anchors silently pointing at non-existent requirement titles → the mapping is generated
  from the spec diff (D2) and the comment scan (D3) fails if any Russian anchor survived,
  so a half-translated anchor cannot pass.
- The coverage test becomes a false-positive machine that blocks the ebuild build → matching
  is token presence over README text (not table structure), exemptions are explicit and
  commented, and the test names the missing token so a fix is a README edit.
- Behaviour regression hidden in a “documentation” change → only two string constants and
  their test change; the full suite (unit subset, `-m "not integration"`) is run before the
  first commit and after the string change.
- README grows large enough that operators lose the narrative → reference material goes into
  tables at the end of the file, the existing tutorial sections stay in their current order,
  and the live-host checklist stays in `LIVE_CHECKS.md`.
- Historical value of untranslated archives → accepted deliberately; a one-line note in the
  translated `DECISIONS.md` says archives predate the English transition.

## Migration Plan

1. Translate `openspec/specs/**` (15 files), verify counts and validation.
2. Rewrite comment/docstring anchors and remaining Russian comments across `src` and
   `tests` from the generated title map; run the unit suite.
3. Change the two service strings and update their test; run the unit suite.
4. Rewrite `README.md` in English with the three reference sections and the credits section.
5. Translate `DECISIONS.md` and `LIVE_CHECKS.md`, add the transitional-design entry.
6. Add `tests/test_docs_language.py` and `tests/test_docs_coverage.py`; add the English
   artifact rule to `openspec/config.yaml`.
7. Rollback strategy: every step is an ordinary git commit with no on-disk or config
   migration, so `git revert` of any step is sufficient; no runtime state is touched.

## Open Questions

- Whether the README's closing live-host verification checklist (currently mirrored from
  `LIVE_CHECKS.md`) should eventually move out of the README entirely. It does not affect
  these requirements and can be decided when `LIVE_CHECKS.md` is next restructured.
