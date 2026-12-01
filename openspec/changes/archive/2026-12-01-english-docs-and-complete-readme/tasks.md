# Tasks

## 1. Translate the capability specs to English

- [x] 1.1 Translate these specs in place, keeping every requirement heading, scenario count,
      WHEN/THEN structure and technical token (paths, flags, keys) intact: `cli-compat`,
      `config-prompts`, `console-output`, `consent-dialogue`, `etc-update-llm`,
      `gentoo-packaging`, `llm-streaming`, `overlay-patching`. Verify: `grep -cP "\p{Cyrillic}"`
      returns 0 for each translated file, `openspec list --specs` still reports the same
      requirement count per capability, and `openspec validate --strict` reports no errors.
- [x] 1.2 Translate the remaining specs the same way: `agent-loop-consent`, `plan-triage`,
      `progress-logging`, `repair-actions`, `risk-tiers`, `run-reporting`, `system-rollback`.
      Verify: zero Cyrillic lines per file, 131 requirements still in total across
      `openspec/specs/`, `openspec validate --strict` clean.
- [x] 1.3 Build the old-title to new-title anchor map for all 131 requirements from the spec
      file diffs (write it to `/tmp/opencode/anchor-map.tsv`, outside the repository) and
      verify it has one row per `### Requirement:` heading found in the git HEAD version of
      `openspec/specs/`, with no Russian title unmapped.

## 2. English comments and docstrings in src

- [x] 2.1 Rewrite every `spec: «…»` traceability anchor in `src/aimerge/*.py` using the map
      from 1.3, so each anchor cites the capability path plus the English requirement title.
      Verify: no anchor in `src/aimerge/` contains Cyrillic, and a spot check of five anchors
      (systemd support, config schema, tier source, capped answers, autonomy audit) resolves
      to a requirement that exists in `openspec/specs/`.
- [x] 2.2 Translate the remaining Russian comments and docstrings in `src/aimerge/` —
      heaviest in `tiers.py` (35 lines), `plan.py` (30), `cli.py` (8), `agent.py` (5),
      `enrich.py` (4), `state.py` (4), plus one line each in `compat.py`, `digest.py`,
      `doctor.py`, `etcupdate.py`, `init_check.py`, `llm.py`, `portage_compat.py`,
      `triage.py`, `consent.py`. Do not touch string literals. Verify: a `tokenize`/`ast`
      scan of `src/aimerge/` reports no Cyrillic in COMMENT tokens or docstrings, and
      `python -m pytest -q -m "not integration"` is green.

## 3. English comments and docstrings in tests

- [x] 3.1 Retarget spec anchors and translate docstrings and Russian-language comments in the
      19 test files that carry Cyrillic (`test_cli_integration.py` 37 lines,
      `test_tier_throughput.py` 24, `test_tier_answers.py` 16, `test_tiers.py` 11,
      `test_enrich_doctor.py` 10, and the rest at six lines or fewer), leaving localized
      fixtures and assertions untouched. Verify: the comment/docstring scan is clean for
      `tests/`, `python -m pytest -q -m "not integration"` is green.

## 4. English service strings

- [x] 4.1 Replace the Russian-only truncated-answer banner text in `tiers.ANSWER_BANNER`
      (`tiers.py:1193`) and its mirror in `triage.py:186` with English text that keeps the
      artifact path in the same place, and update `tests/test_tier_answers.py:232` plus any
      other assertion that matches the banner. Verify: `python -m pytest -q tests/test_tier_answers.py`
      and the triage/run-reporting tests are green, and the banner constants contain no Cyrillic.
- [x] 4.2 Rewrite the tier-declaration skip warning (`tiers.py:477-478`) so the accepted atom
      syntax is stated in English, keeping the path, line number and skip behaviour identical.
      Verify: `python -m pytest -q tests/test_tiers.py` is green and the emitted warning text
      captured in that test contains no Cyrillic.

## 5. README rewrite and coverage check

- [x] 5.1 Translate the existing README narrative into English in place (install, usage,
      progress and `-v`, ask/pretend interception, consent dialogue, risk tiers and how a
      level is found, per-run justification file, analysis ceiling, autonomy gate, repair
      loop, whitelisted commands, news digest, decision journal, preflight, colour, operator
      questions, limit exhaustion, rollback, digests), keeping section order and all commands
      and paths verbatim. Verify: `grep -cP "\p{Cyrillic}" README.md` returns 0.
- [x] 5.2 Add a “Command-line reference” section: every entry of `flags.OWN_FLAGS` with the
      alias for the full-responsibility flag marked as an alias, the first-argument-only rule
      for `--version`/`-V`/`--help` and the fact that `-h` belongs to emerge, the intercepted
      or injected emerge flags (`-a/--ask`, `-p/--pretend` including its precedence over `-a`,
      `-v/--verbose`, `--resume`, injected `--color=y`), the parsing caveats (no abbreviations,
      no `--` handling, clusters, idempotent repeats), the exit-code table (0, emerge rc, 3, 4,
      5, 6, 7, 130) and the environment variables (`AIMERGE_CONFIG`, `AIMERGE_RUNS_DIR`,
      `AIMERGE_TIERS_CACHE`, `AIMERGE_TIERS_DIR`, `AIMERGE_PROMPTS_DIR`, `NO_COLOR`, `TERM`,
      `LC_ALL`/`LC_MESSAGES`/`LANG`). Verify: each token is greppable in `README.md`, and the
      section states there is no `--config` option.
- [x] 5.3 Add a “Configuration reference” section: file path and its environment override with
      the precedence rule, JSON format, 0600 expectation and the loose-mode warning, creation
      from `/usr/share/aimerge/aimerge.json.default`, missing-file defaults, every key in
      `config.DEFAULTS` with type, default, allowed values and effect (including `gh_repos`,
      `git_urls`, `news_dir`, `tiers_dir`, `tier_max_calls`, `tier_max_seconds`,
      `tier_concurrency`, `agent.web_access`), the `llm_colors` mapping with every accepted name
      from `ui.COLOR_SGR` and its validation warnings, the deprecated aliases
      (`post_run_digest`, `etc_update_llm`, flat `web_access`) with canonical-key-wins
      precedence, the removed `reasoning_show` and the flag that replaced it, unknown-key
      handling and the numeric-value rules. Verify: every key and colour name greppable in
      `README.md`.
- [x] 5.4 Add a “Data layout” section with one table entry per runtime path:
      `/etc/portage/aimerge.json`, `/etc/portage/aimerge/tiers/`, the `/etc/portage/package.*`
      append channels and `/etc/portage/patches/`, `/etc/portage/repos.conf/aimerge.conf`,
      `/var/lib/aimerge/runs/<run-id>.json` and `<run-id>/plan-output.txt` and
      `tier-answers.json`, `/var/lib/aimerge/tiers.json`, `/var/lib/aimerge/archives/`,
      `/var/lib/aimerge/overlay/`, `/var/lib/aimerge/prompts/`, `/var/log/aimerge/journal.jsonl`
      and `decisions.log`, `/var/cache/aimerge/git`, `/var/cache/portage/glsa/index-cache`,
      `/var/lib/eselect-news/news`, `/usr/share/aimerge/prompts` and
      `/usr/share/aimerge/aimerge.json.default`, `/.snapshots/aimerge/` and its
      `manifest.json`, `/var/lib/portage/world` plus `world.aimerge.<run-id>.bak`, the
      `._cfg*` protected files and `.pre-aimerge` backups, and the sandbox jail roots
      (`/var/tmp/portage`, `/var/log/portage`, `/var/lib/portage`). Each entry states the
      relocating environment variable or config key, whether the program or the operator
      creates it, its contents and its retention, with operator-owned read-only paths
      marked. Verify: the value of every path constant listed in design D4 greppable in
      `README.md`, and the section states which logs are never rotated and which files the
      program never deletes.
- [x] 5.5 Add a short “Development and credits” section stating that the project was developed
      with opencode together with OpenSpec. Verify: `grep -i "opencode" README.md` and
      `grep -i "openspec" README.md` both match inside that section.
- [x] 5.6 Add `tests/test_docs_coverage.py` implementing design D4: README text compared
      against `flags.OWN_FLAGS`, the meta and intercepted flag names, the exit-code set
      (also asserted present in `cli.py`), the environment variable names, `config.DEFAULTS`
      plus alias and removed keys and `agent.web_access`, `ui.LLM_KEYS` and `ui.COLOR_SGR`
      names, and the explicit inventory of path constants defined in `config`, `state`,
      `tiers`, `journal`, `gate`, `rollback`, `overlay`, `prompts`, `changelog`, `whitelist`.
      Verify: the test passes, and deleting one README row makes it fail naming the missing
      token (revert the deletion afterwards).

## 6. Remaining documents and the durable artifact rule

- [x] 6.1 Translate `DECISIONS.md` faithfully (dates, decision text and references to archived
      change paths unchanged) and append one entry recording that the bilingual layer is
      transitional and should move to a language-independent layer, listing the affected
      constants. Verify: zero Cyrillic lines in the file and the new entry names both the
      reason and the intended end state.
- [x] 6.2 Translate `LIVE_CHECKS.md` prose to English, keeping commands, paths, expected
      output tokens and checklist numbering unchanged. Verify: zero Cyrillic lines and the
      step count is unchanged versus git HEAD.
- [x] 6.3 Add a `context` entry to `openspec/config.yaml` stating that OpenSpec artifacts and
      specification files are written in English. Verify: `openspec context --json` still
      resolves the root and `openspec status --change english-docs-and-complete-readme`
      succeeds with the new config in place.

## 7. Integration checks

- [x] 7.1 Add `tests/test_docs_language.py` implementing design D3: documentation paths
      (`README.md`, `DECISIONS.md`, `LIVE_CHECKS.md`, `openspec/specs/**`, `prompts/**`,
      `pyproject.toml`, the ebuild) scanned for Cyrillic with an explicit exemption list, and
      every `*.py` under `src/aimerge` and `tests` scanned through `tokenize`/`ast` so only
      COMMENT tokens and docstrings must be Cyrillic-free. Verify: the test passes on the
      repository, and it fails when a Russian comment is added to any `src/aimerge` module or
      a Russian heading to `README.md` (verify both, then revert).
- [x] 7.2 Run the full verification sweep: `python -m pytest -q -m "not integration"` green;
      `openspec validate --strict` clean; `openspec list --specs` still shows 15 capabilities
      and 131 requirements; `grep -rP "\p{Cyrillic}" README.md DECISIONS.md LIVE_CHECKS.md
      openspec/specs` returns nothing; the only Cyrillic left in `src/` and `tests/` is inside
      string data of the declared localization layer.
- [x] 7.3 Re-read the finished README top to bottom against the inventories in `design.md`
      context and note any surface still undocumented; report the gaps to the user for a
      follow-up change rather than expanding scope silently.

## Workflow follow-up

- Apply this change only after these artifacts are reviewed (`openspec apply` workflow).
- At archive time the delta specs create the `documentation-language` and
  `documentation-completeness` capabilities and merge the added `console-output` requirement;
  the archived copy of this change keeps the English artifacts, while older archives remain
  Russian by design.
