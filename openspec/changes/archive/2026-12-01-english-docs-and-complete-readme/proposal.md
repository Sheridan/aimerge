# Proposal

## Why

The project is written for a public Gentoo audience, but its documentation is Russian-first:
`README.md` (557 of 686 lines in Russian), `DECISIONS.md`, `LIVE_CHECKS.md` and all 15
capability specs under `openspec/specs/` are Russian, while code, prompts, ebuild and
packaging metadata are already English. On top of the language split, the README is
incomplete in ways that block a new operator: `--resume` is not in the flag table, three
config keys (`gh_repos`, `git_urls`, `news_dir`) are undocumented, and there is no
description of the ~20 on-disk paths the tool reads and writes (they exist only as
constants in ten modules). Nothing credits the tooling that produced the project.

## What Changes

- Translate all repository documentation to English: `README.md`, `DECISIONS.md`,
  `LIVE_CHECKS.md`, and every `openspec/specs/**/spec.md` (15 files). Archived changes
  under `openspec/changes/archive/` stay as they are (historical record).
- Translate all remaining Russian in code comments and docstrings across `src/aimerge/**`
  (96 Russian-bearing lines) and `tests/**` (147 lines), including `spec: «…»`
  traceability anchors, which are re-pointed at the English requirement names.
- Translate Russian-only user-visible output strings so service console text is English
  regardless of the `language` setting: the capped-answer banner
  (`tiers.py:1193`, mirrored in `triage.py:186`) and the tier-declaration parse warning
  that prints Russian placeholder conventions (`tiers.py:477-478`).
- Keep the intentional bilingual runtime layer unchanged: `BUDGET_PROMPTS`, `RETRY_NOTES`,
  `TIER_LABELS`, `_LABEL_STEMS` and the Russian reply-matching vocabularies
  (`_CONTINUE_WORDS`, `_STOP_WORDS`, `ANSWER_TRIGGERS`). Record a forward-looking note in
  `DECISIONS.md` that this localization layer should later be extracted so behaviour is
  language-independent.
- Rewrite `README.md` so it is complete, in English, and covers:
  - every own flag (`--noninteractive`, the responsibility flag and its alias,
    `--changelog`, `--rollback`), the position-sensitive meta flags (`--version`/`-V`,
    `--help`), every intercepted emerge flag (`-a/--ask`, `-p/--pretend`, `-v/--verbose`,
    `--resume`), the injected `--color=y`, the absence of argparse abbreviations and of a
    `--config` flag, all exit codes (0, emerge rc, 3, 4, 5, 6, 7, 130) and all
    environment variables (`AIMERGE_CONFIG`, `AIMERGE_RUNS_DIR`, `AIMERGE_TIERS_CACHE`,
    `AIMERGE_TIERS_DIR`, `AIMERGE_PROMPTS_DIR`, `NO_COLOR`, `TERM`, `LC_ALL`/`LC_MESSAGES`/`LANG`);
  - every config key in `config.DEFAULTS` with type, default, allowed values and effect,
    plus the nested `agent.web_access`, the `llm_colors` mapping and its color whitelist,
    the deprecated aliases (`post_run_digest`, `etc_update_llm`, flat `web_access`), the
    removed `reasoning_show`, unknown-key handling and integer validation, and the
    precedence rule for `AIMERGE_CONFIG`;
  - a dedicated data-directory reference for all runtime paths (config, tiers
    declarations and cache, run state and artifacts, logs, archives, overlay, generated
    prompts, git digest cache, prompt rules, recovery points, world backups, `.pre-aimerge`
    backups), each with owner, creator, content and retention;
  - a Development / Credits section stating the project was developed with
    **opencode + OpenSpec**.
- Add a mechanical coverage check (test-level, no runtime change) that fails when a flag,
  config key or path constant present in source is missing from the README, so the
  documentation cannot silently drift again.
- Constrain future OpenSpec artifacts to English via `openspec/config.yaml` project
  context.

## Capabilities

### New Capabilities

- `documentation-language`: the language contract for repository documentation, OpenSpec
  specifications and in-code comments, including the exemptions for the bilingual
  localization layer and for archived change records.
- `documentation-completeness`: the README must fully and verifiably describe the CLI
  surface, the config file options, the on-disk data layout, and the project's development
  tooling credits.

### Modified Capabilities

- `console-output`: service console text (announcements, selection lines, warnings,
  banners) is English irrespective of the configured `language`; only LLM-authored text
  and the declared bilingual layer follow the language setting.

## Impact

- Documentation: `README.md` (rewritten in English and expanded), `DECISIONS.md`,
  `LIVE_CHECKS.md`, `openspec/specs/**` (15 files), `openspec/config.yaml` (project
  context).
- Code, comment-only except two string constants: all `src/aimerge/*.py` docstrings and
  comments, `src/aimerge/tiers.py` (`ANSWER_BANNER`, declaration warning),
  `src/aimerge/triage.py` (mirrored banner), `tests/*.py` docstrings and spec anchors.
- Tests: `tests/test_tier_answers.py:232` asserts the Russian banner text and must be
  updated; a new documentation-coverage test is added (README tables cross-checked against
  `flags.OWN_FLAGS`, `config.DEFAULTS`, `ui.LLM_KEYS` and the path constants in `state`,
  `tiers`, `rollback`, `overlay`, `prompts`, `changelog`, `journal`, `gate`, `config`,
  `whitelist`).
- No change to CLI parsing, config schema, autonomy behaviour, file layout or exit codes.
- Exempt by decision: `openspec/changes/archive/**`, `LICENSE`, `metadata.xml` author
  name, and all bilingual UI pairs and Russian input vocabularies.
