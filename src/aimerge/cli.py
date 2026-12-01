"""CLI: own flags, compat gate, passthrough, -a/-p interception, plan enrichment, run states."""

from __future__ import annotations

import inspect
import json
import os
import re
import sys
import time
from pathlib import Path
from dataclasses import asdict
from urllib.parse import quote

from aimerge import __version__, portage_compat, state
from aimerge.compat import check_version_compat
from aimerge.config import Config, ConfigError, load_config
from aimerge.doctor import doctor_report, is_mass_update
from aimerge.enrich import plan_digest
from aimerge.flags import OWN_FLAG_HELP, parse_own_flags
from aimerge import changelog, config_edit, consent as consent_mod, digest, etcupdate, journal, news as news_mod, triage, whitelist
from aimerge import gate as gate_mod, init_check
from aimerge import overlay as overlay_mod
from aimerge.incident import build_incident, with_tier_answers
from aimerge.llm import LLMClient, LLMError, LimitExhausted
from aimerge.plan import (TierBudget, acquire_context, build_plan,
                          build_plan_from_output, source_counts)
from aimerge import rollback as rollback_mod
from aimerge.rollback import Protection
from aimerge.runner import confirm, drop_flags, flag_present, run_emerge_capturing
from aimerge.tiers import (TierService, answer_document, answers_block, level_phrase,
                           read_declarations, snapshot_required, tier_name,
                           tier_name_or_unknown)
from aimerge import ui

PRETEND_FLAGS = ("-p", "--pretend")
ASK_FLAGS = ("-a", "--ask")
VERBOSE_FLAGS = ("-v", "--verbose")


def _version_text() -> tuple[str, int]:
    try:
        pv = portage_compat.portage_version()
    except portage_compat.PortageUnavailable as exc:
        return f"aimerge {__version__}\nPortage: unavailable ({exc})\n", 3
    return f"aimerge {__version__}\nPortage {pv}\n", 0


def _compat_gate() -> int | None:
    try:
        pv = portage_compat.portage_version()
    except portage_compat.PortageUnavailable as exc:
        print(ui.err(exc), file=sys.stderr)
        return 3
    result = check_version_compat(pv, __version__)
    if not result.ok:
        print(ui.err(result.message), file=sys.stderr)
        return 4
    return None


def _make_tier_service(cfg: Config, cache_path=None, verbose=False, declarations=None):
    client = None
    if cfg.endpoint:
        try:
            client = LLMClient(cfg, verbose=verbose)
        except LLMError as exc:
            print(ui.warn(f"{exc}; tiers fall back to conservative"), file=sys.stderr)
    return TierService(client, cache_path=cache_path, declarations=declarations)


def _budget_question(plan_stream, input_fn=None):
    """The channel of the boundary question (change tier-classification-throughput
    D7). The question goes to the plan stream, like every other plan-phase line;
    the answer is read from the console the way the consent dialog reads it.

    EOF and ctrl-c mean "enough": at that moment nothing has been mutated and
    refusing more research changes nothing on the system."""
    def ask(text: str) -> str | None:
        print(ui.info(text), file=plan_stream)
        try:
            return (input_fn or input)("")
        except (EOFError, KeyboardInterrupt):
            return None
    return ask


def _default_protect(run, plan) -> Protection:
    # D4 (plan-before-plain-merge): with plan=None the tiers are unknown and
    # the spec demands protection exactly then — protect unconditionally
    return rollback_mod.protect(run.run_id, plan, contents_fn=portage_compat.vdb_contents)


def _mutation_gate(mode, plan, *, audit_path=gate_mod.AUDIT_PATH, audit_fn=gate_mod.audit):
    """Autonomy-matrix verdict for the merge about to run (spec: agent-loop-
    consent). AUTO/DENY decisions are audited; under --noninteractive an AUTO
    without a written audit line is void (fail-closed). Interactive ASK needs
    no extra consent because the consent dialog already said merge (spec:
    consent-dialogue D1; legacy Proceed? on question-free -a runs)."""
    mode_dict = asdict(mode)
    tiers = tuple(sorted({e.tier for e in plan.entries})) if plan is not None else ()
    variant = gate_mod.Variant(
        key="merge",
        title=f"merge queue ({level_phrase(tiers)})",
        risks=[f"{tier_name(t)} packages in queue" for t in tiers]
        or ["levels unknown: queue not classifiable"],
        kind="merge",
        tiers=tiers,
    )
    verdict, reason = gate_mod.autonomy_decision(mode_dict, variant)
    if verdict in (gate_mod.AUTO, gate_mod.DENY):
        written = audit_fn(
            {
                "mode": mode_dict,
                "variant": "merge",
                "kind": "merge",
                "tiers": list(tiers),
                # ordinal stays the machine contract, the name is added for readers
                # of the audit log (spec: agent-loop-consent, design D4)
                "tier_names": [tier_name_or_unknown(t) for t in tiers],
                "decision": "apply" if verdict == gate_mod.AUTO else "denied",
                "autonomy": verdict,
                "reason": reason,
            },
            audit_path,
        )
        if not written:
            if mode.noninteractive:
                return False, reason + " (decision audit unwritable: fail-closed)"
            print(ui.warn("decision audit could not be written"), file=sys.stderr)
    if verdict == gate_mod.DENY:
        return False, reason
    return True, reason


def _establish_protection(
    run, plan, mode, *, runs_dir, protect_fn=None, cleanup_fn=None, confirm_fn=confirm
) -> tuple[Protection, int | None]:
    """Recovery point + failure handling (system-rollback D2/D4/D5), shared by
    the question-free paths (protect before any question) and the interactive
    consent flow (protect AFTER consent, spec: consent-dialogue D3). Second
    value is an exit code to return, or None to proceed."""
    if run.state == state.PLAN:
        state.transition(run, state.PROTECT, runs_dir)
    pfn = protect_fn or _default_protect
    if run.protection:
        prot = Protection(
            run_id=run.run_id,
            snapshot=run.protection.get("snapshot"),
            archive_dir=run.protection.get("archive"),
            notes=["reusing recovery point from earlier attempt"],
        )
    elif plan is not None and not snapshot_required(plan.entries):
        # system-rollback: rest-tier-only queue gets no recovery point
        prot = Protection(run_id=run.run_id)
    else:
        prot = pfn(run, plan)
    for note in prot.notes:
        print(ui.info(note), file=sys.stderr)
    run.protection = {
        "snapshot": prot.snapshot,
        "archive": prot.archive_dir,
        "failed": prot.failed,
    }
    state.save_run(run, runs_dir)

    # D4: with an unresolvable plan tiers are unknown, and the spec demands
    # protection exactly then — a failed snapshot aborts either way
    if prot.failed and (plan is None or snapshot_required(plan.entries)):
        queue = "an unresolvable queue" if plan is None else "a queue needing a recovery point"
        print(ui.err(f"FAILED to create a recovery point for {queue}."), file=sys.stderr)
        if mode.noninteractive or not confirm_fn(
            ui.prompt(
                "aimerge: merge without recovery point is unsafe. Proceed anyway? [y/N] "
            )
        ):
            print(ui.err("aborted: no recovery point."), file=sys.stderr)
            for line in (cleanup_fn or rollback_mod.cleanup)(prot):
                print(ui.ok(line), file=sys.stderr)  # D5: leave nothing behind
            state.transition(run, state.DONE, runs_dir)
            return prot, 5
    return prot, None


def _print_survive_hint(run, prot=None) -> None:
    """Task 2.4 (consent-dialogue): an interrupted finish keeps the recovery
    point — tell the operator where it is, how to undo and how to continue."""
    point = None
    if prot is not None and (prot.snapshot or prot.archive_dir):
        point = prot.snapshot or prot.archive_dir
    elif run.protection:
        point = run.protection.get("snapshot") or run.protection.get("archive")
    if point:
        print(ui.warn(f"recovery point kept: {point} — "
                      "'aimerge --rollback' undoes what this run changed"), file=sys.stderr)
    print(ui.info(f"continue this run later: aimerge --resume {run.run_id}"),
          file=sys.stderr)


def _rollback_mode(
    mode,
    *,
    list_fn=None,
    rollback_fn=rollback_mod.rollback,
    executor=None,
    confirm_fn=confirm,
    input_fn=None,
) -> int:
    """--rollback recovery mode: show recovery points, restore the chosen one
    through the guarded channel; emerge is never started here."""
    recs = (list_fn or rollback_mod.list_protections)()
    if not recs:
        print(ui.err("no recovery points found (nothing to restore)."), file=sys.stderr)
        return 5
    print("recovery points:", file=sys.stderr)
    usable = []
    for i, r in enumerate(recs, 1):
        pkgs = ", ".join(p.get("cpv", "?") for p in r.packages[:4]) or "unknown queue"
        flag = " [failed]" if r.failed else " [artifact missing]" if r.missing else ""
        print(
            f"  {i}. {r.run_id}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(r.created))}"
            f"  {r.kind}  {pkgs}{flag}",
            file=sys.stderr,
        )
        if not r.failed and not r.missing:
            usable.append((i, r))
    if not usable:
        print(ui.err("no usable recovery point (all failed or lost)."), file=sys.stderr)
        return 5
    if mode.noninteractive and not mode.responsibility:
        print(
            ui.err(
                "--noninteractive: refusing to restore without "
                "--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences; "
                "nothing was changed. Manual restore: re-run interactively, or restore "
                f"{usable[-1][1].path} yourself (btrfs snapshot swap / tar -x rootfs)."
            ),
            file=sys.stderr,
        )
        return 5
    idx = usable[-1][0]  # newest by default
    if not mode.noninteractive:
        try:
            answer = (input_fn or input)(  # builtins lookup at call time: test-patchable
                ui.prompt(f"Recovery point to restore [{usable[-1][0]}] (1-{usable[-1][0]}): ")
            ).strip()
        except EOFError:
            answer = ""
        if answer.isdigit() and 1 <= int(answer) <= usable[-1][0]:
            wanted = int(answer)
            idx = next((i for i, r in usable if i == wanted), idx)
    rec = next(r for i, r in usable if i == idx)
    prot = Protection(
        run_id=rec.run_id,
        snapshot=rec.path if rec.kind == "snapshot" else None,
        archive_dir=rec.path if rec.kind == "archive" else None,
    )
    outcome = rollback_fn(
        prot,
        responsibility=mode.responsibility,
        confirm_fn=confirm_fn,
        executor=executor or rollback_mod.restore_archive,
        root_subvolume=rec.kind == "snapshot",
    )
    print(outcome.text, file=sys.stderr)
    return 0


def _offer_rollback(
    mode,
    prot: Protection,
    run,
    *,
    confirm_fn=confirm,
    rollback_fn=rollback_mod.rollback,
    executor=None,
) -> None:
    """Offer after a failed merge (spec: system-rollback): responsibility flag
    restores on its own, interactive asks with consequences, plain
    --noninteractive only hints — artifacts are never dropped silently."""
    if not (prot.snapshot or prot.archive_dir):
        return  # rest-tier queue: no recovery point was ever created
    if mode.responsibility:
        run.rollback = (
            rollback_fn(
                prot,
                responsibility=True,
                confirm_fn=confirm_fn,
                executor=executor or rollback_mod.restore_archive,
                root_subvolume=bool(prot.snapshot),
            ).kind
        )
    elif mode.noninteractive:
        run.rollback = "offered-skipped"
        print(
            ui.warn(
                "recovery point saved, nothing restored in --noninteractive; "
                "run `aimerge --rollback` to restore it (artifacts kept)"
            ),
            file=sys.stderr,
        )
    else:
        run.rollback = (
            rollback_fn(
                prot,
                responsibility=False,
                confirm_fn=confirm_fn,
                executor=executor or rollback_mod.restore_archive,
                root_subvolume=bool(prot.snapshot),
            ).kind
        )
    if run.rollback:
        print(ui.info(f"rollback channel: {run.rollback}"), file=sys.stderr)


REPAIR_LIMIT = 2  # apply->retry cycles per run (spec: agent-loop-consent)


def _read_world() -> list | None:
    """Best-effort @world atoms for the first validation pass (task 1.2):
    None when the world file is unreadable — membership-dependent variants
    (deselect) then stay advice, never a stale menu entry."""
    try:
        return portage_compat.world_atoms()
    except portage_compat.PortageUnavailable:
        return None


def _variant_tiers(spec: dict, plan) -> tuple:
    """Levels a whitelist variant touches (spec: risk-tiers, level of a set): the
    whole set of levels of the packages it changes — the matrix picks the strictest
    one and the audit can list them all (design D2). Empty means unknown: no plan,
    or no plan mapping for what the variant edits (design D3: unknown is neither
    `rest` nor an invented `boot`)."""
    from aimerge.plan import package_of

    if plan is None:
        return ()
    action = spec.get("action") or {}
    if action.get("type") == "command":
        # emaint world: whole-set metadata — consent.build_specs scores that as the
        # boot level (the world file is the whole set), so this path says the same;
        # deselect: the named world member, scored through the plan when it is queued
        from aimerge.tiers import package_of as _pk
        name = action.get("name")
        atom = (action.get("slots") or {}).get("atom")
        if name == "emerge-deselect" and atom:
            key = _pk(atom)
            return tuple(sorted({e.tier for e in plan.entries
                                 if package_of(e.cpv) == key}))
        if name == "emaint-fix-world":
            return (1,)
        return ()  # a command with nothing to score against the plan: unknown
    if action.get("type") == "etc-update":
        return ()  # an arbitrary config file: no plan mapping to score it
    keys = set()
    if action.get("type") in ("overlay-copy", "user-patch"):
        # both name the package they touch, so both are scored through the plan
        keys.add(package_of(action["cpv"]))
    for line in action.get("lines", []):
        keys.add(package_of(line))
    return tuple(sorted({e.tier for e in plan.entries
                         if not keys or package_of(e.cpv) in keys}))


def _undo_wording(action: dict, *, run_id: str,
                  patches_dir: str = config_edit.PATCHES_DIR,
                  etc_dir: str = "/etc/portage") -> str:
    """How an action `_apply_action` can execute is undone (spec: repair-actions
    "Undo wording names a way to undo", design D3). One dispatcher next to the
    interpreter of actions: a new action type that forgets its undo wording is
    visible here rather than spread over the two menus and the digest."""
    t = action.get("type")
    if t == "package-edit":
        lines = action.get("lines") or [""]
        return config_edit.undo_text(action["kind"], line=lines[0], run_id=run_id,
                                     etc_dir=etc_dir)
    if t == "user-patch":
        return config_edit.patch_undo_text(run_id, patches_dir=patches_dir)
    if t == "overlay-copy":
        return overlay_mod.remove_wording(action["cpv"])
    if t == "command":
        # the command family already names a real command (whitelist templates)
        return whitelist.undo_text(action["name"], action.get("slots") or {})
    if t == "etc-update":
        path = action["path"]
        return f"restore the kept copy {path}.pre-aimerge over {path}"
    # rendered as `undo: <text>`: an option that changes nothing says so plainly
    # instead of naming a command (spec: repair-actions "Undo wording names a way
    # to undo", scenario "Nothing to undo says so")
    return "no file is changed"


def _apply_action(action: dict, *, run, etc_dir: str = "/etc/portage", overlay_root=None,
                  overlay_repos_conf: str | None = overlay_mod.REPOS_CONF,
                  patches_dir: str = "/etc/portage/patches", portage_tree: str | None = None,
                  emerge_binary: str | None = None, world_file: str | None = None,
                  etc_apply=None) -> dict:
    """Whitelist interpreter — the only code mutating the system in the repair
    loop; model output is never read here, actions are built by typed_variants.
    Command actions run through whitelist.execute: slot re-validation (TOCTOU),
    per-run backup, pre-execution audit, fixed argv (spec: repair-actions)."""
    t = (action or {}).get("type", "retry")
    if t in ("retry", "env-retry"):
        return {"status": "noop"}  # the change happens through the retried emerge call
    if t == "command":
        return whitelist.execute(
            action["name"], action.get("slots") or {}, run_id=run.run_id,
            binaries={"emerge": emerge_binary} if emerge_binary else None,
            world_file=world_file)
    if t == "etc-update":
        if etc_apply is None:
            raise ValueError("etc-update action without an etc channel in this context")
        return etc_apply(action["path"])
    if t == "package-edit":
        # idempotent: existing (commented) line with the same directive is skipped.
        # The scan deliberately reads the WHOLE etc tree (not config_edit's
        # package.* walk): a directive already present anywhere in /etc/portage
        # — any kind, any layout — must not be duplicated (spec: repair-actions).
        written: list[Path] = []
        try:
            for line in action["lines"]:
                want = line.split()
                etc = Path(etc_dir)
                if etc.is_dir():
                    dup = any(
                        ln.strip() and not ln.lstrip().startswith("#") and
                        ln.split()[: len(want)] == want
                        for f in etc.rglob("*") if f.is_file()
                        for ln in f.read_text(errors="ignore").splitlines()
                    )
                    if dup:
                        print(ui.info(f"{config_edit.channel_file(action['kind'])}: "
                                      f"'{line}' already present — skipped"),
                              file=sys.stderr)
                        continue
                written.append(config_edit.apply_package_edit(
                    action["kind"], line, reason=action["reason"],
                    journal_id=run.run_id, etc_dir=etc_dir,
                ))
        except (config_edit.ChannelError, OSError) as exc:
            # the channel cannot write its destination (design D4): the refusal
            # names the file and the reason, and never leaves a traceback where
            # the operator just gave consent. Lines already written stay — they
            # carry this run's audit marker, so they undo with the run.
            already = f"; written before the failure: {', '.join(map(str, written))}" if written else ""
            print(ui.err(f"package-edit refused: {exc}{already}"), file=sys.stderr)
            path = getattr(exc, "path", str(etc_dir))
            reason = getattr(exc, "reason", str(exc))
            # retry_cycle: unlike a stale slot (D2), a channel refusal does not
            # heal itself between rounds, so the repair cycle is counted (D5)
            return {"status": "rejected", "reason": reason, "path": path, "retry_cycle": True}
        return {"status": "applied"}
    if t == "user-patch":
        # the second level of the ladder (design D3): the patch bytes come from
        # the tree, never from the model, so the candidate is accepted only when
        # it lives inside the package's own files/ directory
        cpv = action["cpv"]
        cat, pn, _pv = overlay_mod._split_cpv(cpv)
        # None asks portage; an empty string is the explicit "no tree" of a
        # sandbox, which must not silently fall back to the host's real tree
        tree = portage_compat.tree_root() if portage_tree is None else portage_tree
        if not tree:
            print(ui.err("user-patch refused: no portage tree to check the patch against"),
                  file=sys.stderr)
            return {"status": "rejected", "reason": "no portage tree", "path": "",
                    "retry_cycle": True}
        allowed = (Path(tree) / cat / pn / "files").resolve()
        try:
            want = Path(action["patch_path"]).resolve(strict=True)
            if not want.is_relative_to(allowed) or not want.is_file():
                raise ValueError(f"{action['patch_path']} is not a patch of {cat}/{pn}")
            text = want.read_text(errors="replace")
        except (OSError, ValueError) as exc:
            print(ui.err(f"user-patch refused: {exc}"), file=sys.stderr)
            return {"status": "rejected", "reason": str(exc),
                    "path": str(action.get("patch_path", "")), "retry_cycle": True}
        path = config_edit.apply_user_patch(
            cat, pn, text, name=f"20-aimerge-{run.run_id}",
            reason=action.get("reason", "aimerge repair"), journal_id=run.run_id,
            patches_dir=patches_dir)
        return {"status": "applied", "path": str(path)}
    if t == "overlay-copy":
        cpv = action["cpv"]
        cat, pn, _pv = overlay_mod._split_cpv(cpv)
        import portage  # production-only path: tests inject the seam

        src = Path(portage.settings["PORTDIR"]) / cat / pn
        kwargs = {"reason": "aimerge repair copy", "journal_id": run.run_id}
        if overlay_root:
            kwargs["repo_root"] = overlay_root
        if overlay_repos_conf is not None:
            # the first copy is what registers the repository: an unregistered
            # overlay holds ebuilds portage never resolves (design D2)
            kwargs["repos_conf_dir"] = overlay_repos_conf
        overlay_mod.add_package(cpv, source_dir=src, **kwargs)
        return {"status": "applied"}
    raise ValueError(f"unknown repair action {t!r}")  # fail-closed, never executed


def _incident_flow(
    run,
    mode,
    plan,
    *,
    audit_path,
    etc_dir: str = "/etc/portage",
    overlay_root=None,
    overlay_repos_conf: str | None = overlay_mod.REPOS_CONF,
    patches_dir: str = "/etc/portage/patches",
    portage_tree: str | None = None,
    gate_fn=None,
    confirm_fn=confirm,
    input_fn=None,
    interactive: bool = False,
    emerge_binary: str | None = None,
    world: list | None | bool = True,
) -> dict | None:
    """Typed variants -> consent gate (autonomy matrix when not interactive:
    --noninteractive or no terminal) -> apply one. Returns the applied spec
    (its action["env"] may modify the retry), or None — advisory stays the
    floor in every refusal."""
    if len(run.repair) >= REPAIR_LIMIT:
        print(
            ui.warn(
                f"agent loop: repair limit ({REPAIR_LIMIT} apply->retry cycles) reached; "
                "showing the final report only"
            ),
            file=sys.stderr,
        )
        return None
    from aimerge.agent import typed_variants

    specs = typed_variants(
        run.incident or {}, world=world if world is not True else _read_world(),
        # the tree decides whether the user-patch level exists at all (design D3);
        # "" pins "no tree" for tests and prefix installs
        portage_tree=portage_tree if portage_tree is not None else portage_compat.tree_root(),
    )
    mode_dict = asdict(mode)

    def bound(spec):
        def _go():
            res = _apply_action(spec["action"], run=run, etc_dir=etc_dir,
                                overlay_root=overlay_root, emerge_binary=emerge_binary,
                                overlay_repos_conf=overlay_repos_conf,
                                patches_dir=patches_dir, portage_tree=portage_tree)
            if res.get("status") == "rejected":
                # TOCTOU (D2): the slot validator refused at apply time — the
                # warning was printed, nothing mutated, no cycle counted. A
                # package-edit channel refusal (D4) is different: it does not
                # heal itself between rounds, so the cycle counts against
                # REPAIR_LIMIT (D5) and the retry loop cannot spin on it
                if res.get("retry_cycle"):
                    run.repair.append({"attempt": len(run.repair) + 1,
                                       "variant": spec["key"], "rejected": True})
                    print(ui.warn(f"repair [{spec['key']}] refused: "
                                  f"{res.get('reason')} ({res.get('path')})"),
                          file=sys.stderr)
                return
            run.repair.append({"attempt": len(run.repair) + 1, "variant": spec["key"],
                               # the wording survives the run: the digest repeats it,
                               # and after a success the recovery point that would have
                               # undone this is deleted with the run
                               "undo": _undo_wording(spec["action"], run_id=run.run_id,
                                                     patches_dir=patches_dir,
                                                     etc_dir=etc_dir)})
            print(ui.ok(f"applied repair variant [{spec['key']}], retrying emerge"), file=sys.stderr)

        return _go

    variants = []
    for s in specs:
        tiers = _variant_tiers(s, plan)
        variants.append(
            gate_mod.Variant(
                key=s["key"], title=s["title"], pros=[s.get("rationale", "")], cons=[],
                risks=[f"affects {level_phrase(tiers)}"], kind="fix", tiers=tiers,
                undo=_undo_wording(s["action"], run_id=run.run_id,
                                   patches_dir=patches_dir, etc_dir=etc_dir),
                action=bound(s),
            )
        )
    try:
        if not interactive:
            # matrix path: never blocks on a terminal that isn't there
            autos = [
                (s, v)
                for s, v in zip(specs, variants)
                if gate_mod.autonomy_decision(mode_dict, v)[0] == gate_mod.AUTO
            ]
            if not autos:
                print(
                    ui.info(
                        "consent gate: auto-repair refused at "
                        f"{level_phrase(_variant_tiers(specs[0], plan))} — run interactively or pass "
                        "--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences"
                    ),
                    file=sys.stderr,
                )
                return None  # matrix denies: advisory as before
            spec, v = autos[-1]  # most specific fix (retry is always first)
            verdict, reason = gate_mod.autonomy_decision(mode_dict, v)
            if not gate_mod.audit(
                {"mode": mode_dict, "variant": v.key, "kind": "fix",
                 # the machine contract stays the ordinal, the name is for readers
                 "tiers": list(v.tiers),
                 "tier_names": [tier_name_or_unknown(t) for t in v.tiers],
                 "decision": "apply", "autonomy": verdict, "reason": reason,
                 # the undo the menu would have shown, recorded with the apply
                 **({"undo": v.undo} if v.undo else {})},
                audit_path,
            ):
                print(ui.warn("repair: decision audit unwritable — fail-closed, nothing applied"),
                      file=sys.stderr)
                return None
            v.action()
            print(ui.info(f"autonomy matrix: {reason}"), file=sys.stderr)
            return spec
        decision = (gate_fn or gate_mod.gate)(
            variants, mode=mode_dict, confirm_fn=confirm_fn,
            input_fn=input_fn or (lambda prompt: input(prompt)),  # patchable at call time
            audit_path=audit_path,
        )
        if decision.get("status") != "applied":
            print(ui.info(f"consent gate: {decision.get('status')} — system untouched"),
                  file=sys.stderr)
            return None
        return next(sp for sp in specs if sp["key"] == decision.get("variant"))
    except Exception as exc:  # the loop must never mask the original failure
        print(ui.err(f"repair loop skipped: {exc}"), file=sys.stderr)
        return None


def _journal_verified_fix(run, applied: dict, retry_args: list) -> None:
    """Exactly one journal entry per fix whose retry emerge exited rc=0
    (spec: agent-loop-consent). An unwritable journal must not change the
    run's exit code or output, so any I/O error degrades to a warning."""
    action = (applied or {}).get("action") or {}
    actions = [str(action.get("type", "retry"))]
    actions += [str(x) for x in action.get("lines", [])]
    if action.get("cpv"):
        actions.append(f"overlay copy {action['cpv']}")
    try:
        journal.finalize(
            run_id=run.run_id,
            incident=run.incident or {},
            solution=str(applied.get("title") or applied.get("key") or "repair"),
            actions=actions,
            verified_by=f"retry: emerge {' '.join(retry_args)} exited rc=0",
            success=True,
            path=journal.JOURNAL_PATH,
        )
    except OSError as exc:
        print(ui.warn(f"journal write failed: {exc} — run unaffected"), file=sys.stderr)


def _stdin_is_tty() -> bool:
    """Interactive means a real terminal on stdin; captured or closed stdin is not."""
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _call_agent_fn(agent_fn, incident: dict, interactive: bool):
    """Call the agent seam. Older agent_fn take only the incident; newer ones may
    accept an `interactive` keyword — the signature stays backward compatible."""
    try:
        params = inspect.signature(agent_fn).parameters
    except (TypeError, ValueError):  # builtins, functools wrappers without a signature
        params = {}
    takes_interactive = "interactive" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if takes_interactive:
        return agent_fn(incident, interactive=interactive)
    return agent_fn(incident)


def _maybe_agent(
    run, config_path, agent_fn=None, verbose=False, interactive: bool = False,
    sandbox=None,
) -> str | None:
    if not run.incident:
        return None
    # the limit-exhaustion audit needs the run identity (tasks 2.3)
    run.incident.setdefault("run_id", run.run_id)
    try:
        cfg = load_config(config_path)
    except (ConfigError, FileNotFoundError):
        return
    if not cfg.endpoint:
        print(ui.err("no LLM endpoint configured; agent consultation skipped"), file=sys.stderr)
        return None
    print(ui.info("incident -> consulting agent (proposal is advisory; executable "
                  "whitelist variants follow below)..."), file=sys.stderr)
    try:
        shown_live = False
        if agent_fn is not None:
            proposal = _call_agent_fn(agent_fn, run.incident, interactive)
        else:
            from aimerge.agent import IncidentAgent
            from aimerge.prompts import collect_context

            client = LLMClient(cfg, verbose=verbose)
            info = portage_compat.emerge_info()
            agent = IncidentAgent(
                client,
                sandbox,
                context=collect_context(info, cfg.resolved_language()),
                journal_path=journal.JOURNAL_PATH,
            )
            result = agent.propose(
                run.incident,
                render_to=sys.stderr if verbose else None,
                interactive=interactive,
            )
            proposal = result.proposal
            shown_live = result.displayed
        print(ui.info("agent proposal:"), file=sys.stderr)
        if shown_live:
            # the text was already shown line by line while streaming (spec:
            # llm-streaming "Single display of each model turn") — keep the header,
            # skip the reprint
            print(ui.info("  (the proposal was shown live above)"), file=sys.stderr)
        else:
            ui.paint_llm_block(proposal, cfg.llm_colors, sys.stderr)
        return proposal
    except LimitExhausted as exc:
        # a limit hit is not a broken agent (design D5): an agent_fn that
        # could not settle it itself still finishes the run quietly — never
        # the "agent unavailable" line, never a changed exit code
        print(ui.err(f"agent limit exhausted: {exc}; no proposal was issued"), file=sys.stderr)
        return None
    except Exception as exc:  # agent must never mask the original failure rc
        print(ui.err(f"agent unavailable: {exc}"), file=sys.stderr)
        return None


_PKG_NAME = r"[A-Za-z0-9+_][A-Za-z0-9+._-]*"
_PKG_USE_PATH_RE = re.compile(
    rf"package\.(?:use|accept_keywords|mask|unmask)[^/]*/({_PKG_NAME})/({_PKG_NAME})/?$")
_ETC_SUFFIX_RE = re.compile(r"(\.pre-aimerge|_etc-update-new)$|-r\d+$")


def _pkg_docs(sandbox, path: str) -> list[tuple[str, str]]:
    """Web documentation context for one config file (spec: etc-update-llm).

    A <cat>/<pn> pair under package.use*/package.accept_keywords/package.mask/
    package.unmask resolves to its packages.gentoo.org page; anything else
    falls back to a wiki search on the file's basename. The regex reads paths
    etc-update reports — it is not the package-edit channel, whose destination
    is resolved only by config_edit (spec: repair-actions). Every failure mode
    (fetch error, empty page) yields [] with a warning — never an exception,
    so an unreachable network cannot skip the LLM decision (design D3).
    """
    m = _PKG_USE_PATH_RE.search(path)
    if m:
        url = f"https://packages.gentoo.org/packages/{m.group(1)}/{m.group(2)}"
    else:
        q = _ETC_SUFFIX_RE.sub("", Path(path).name)
        url = f"https://wiki.gentoo.org/index.php?search={quote(q, safe='')}&fulltext=1"
    try:
        r = sandbox.web_fetch(url)
    except Exception as exc:  # web_fetch itself shouldn't raise, belt-and-braces
        r = {"error": str(exc)}
    if "content" not in r or not r["content"].strip():
        reason = r.get("error", "empty response")
        print(ui.warn(f"web docs unavailable for {path}: {reason}"), file=sys.stderr)
        return []
    return [(r["url"], r["content"])]


def _etc_question_free(run, path: str, decision: dict, *, audit_path: str | None = None,
                       audit_fn=gate_mod.audit) -> dict:
    """Stand-in for the per-file question in a question-free run (design D1): the
    autonomy matrix decides instead of asking, the audit line is written either
    way, and an audit that could not be written fail-closes to keep-current under
    --noninteractive. A config file has no queue level, so its tiers are the empty
    set — unknown, never a licence to relax (spec: agent-loop-consent
    "Question-free modes request no input", risk-tiers fail-closed levels)."""
    mode = dict(getattr(run, "mode", None) or {})
    audit_path = audit_path or gate_mod.AUDIT_PATH  # resolved late so tests can redirect it
    variant = gate_mod.Variant(
        key="etc-config",
        title=f"apply the LLM decision ({decision['action']}) to {path}",
        risks=["a config file an update wants to replace"],
        kind="etc-config",
        tiers=(),
    )
    verdict, reason = gate_mod.autonomy_decision(mode, variant)
    apply_it = verdict == gate_mod.AUTO
    if not audit_fn(
        {"mode": mode, "variant": variant.key, "kind": variant.kind, "path": path,
         "llm_action": decision["action"], "decision": "apply" if apply_it else "skipped",
         "autonomy": verdict, "reason": reason},
        audit_path,
    ):
        if mode.get("noninteractive"):
            apply_it, verdict = False, gate_mod.DENY
            reason += " (decision audit unwritable: fail-closed)"
        else:
            print(ui.warn("decision audit could not be written"), file=sys.stderr)
    print(ui.info(f"no question (question-free run): {path} -> "
                  f"{decision['action'] if apply_it else 'keep current'} "
                  f"[{verdict}: {reason}]"), file=sys.stderr)
    if apply_it:
        return decision
    return {"action": "keep-current", "reason": reason, "citations": ["autonomy-gate"]}


def _etc_flow(run, config_path, *, llm=True, input_fn=input, client_factory=None,
              verbose=False, paths=None, require_after_build: bool = True,
              interactive: bool = True, audit_path: str | None = None,
              audit_fn=gate_mod.audit) -> None:
    """config-protect handling. `require_after_build=False` is the plan-phase
    `needs updating` entry: an explicit consented finding, independent of the
    etc_update_after_build policy flag (spec: etc-update-llm). `interactive=False`
    is a question-free run (-p, --noninteractive, no terminal on stdin): nothing
    reads stdin, the autonomy matrix decides and the decision is audited (design
    D1)."""
    try:
        cfg = load_config(config_path)
    except (ConfigError, FileNotFoundError):
        cfg = Config()
    if paths is None:
        if not run.incident or run.incident.get("class") != "config-protect":
            return
        paths = etcupdate.detect(run.incident.get("stderr_tail", ""))
    if not paths:
        return
    print(ui.warn("config-protect detected: " + ", ".join(paths)), file=sys.stderr)
    for newp in paths:
        try:
            print(etcupdate.show_diff(newp, stream=sys.stderr), file=sys.stderr)
        except OSError as exc:
            print(ui.warn(f"no diff for {newp}: {exc}"), file=sys.stderr)
    if not llm or (require_after_build and not cfg.etc_update_after_build):
        reason = ("etc_update_after_build off or raw passthrough" if require_after_build
                  else "no LLM available")
        print(ui.info(f"{reason} — showing diffs only, no actions"),
              file=sys.stderr)
        return
    if client_factory is None:
        client_factory = LLMClient
    sandbox = None
    if cfg.web_access:
        from aimerge.sandbox import Sandbox

        sandbox = Sandbox()  # one sandbox for the whole flow, not per file
    for newp in paths:
        current = etcupdate.original_of(newp)
        if not Path(newp).exists():
            continue
        # web phase never raises: fetch trouble yields [] (spec: network is
        # not a precondition for the LLM decision)
        docs = etcupdate.collect_docs(current, web_fetch=None if sandbox is None else lambda p: _pkg_docs(sandbox, p))
        try:
            decision = etcupdate.llm_decide(client_factory(cfg, verbose=verbose), newp, current, docs, cfg.resolved_language())
        except Exception as exc:  # now genuinely LLM-only (design D4)
            print(ui.err(f"etc LLM unavailable: {exc}"), file=sys.stderr)
            continue
        print(ui.info(f"LLM decision: {decision['action']} — {decision.get('reason', '')}"),
              file=sys.stderr)
        for c in decision.get("citations", []):
            print(ui.info(f"  cite: {c}"), file=sys.stderr)
        if interactive:
            try:
                ans = input_fn(ui.prompt("Apply LLM decision [Y/n/c=override action[:file]]? ")).strip()
                decision = etcupdate.parse_override(ans, decision)
            except EOFError:
                decision = {"action": "keep-current", "reason": "no input", "citations": ["prompt-eof"]}
            except ValueError as exc:
                print(ui.warn(f"bad override ({exc}); keeping current"), file=sys.stderr)
                decision = {"action": "keep-current", "reason": "bad override", "citations": ["user"]}
        else:
            # question-free run: the matrix decides, stdin is never read (design D1)
            decision = _etc_question_free(run, newp, decision,
                                          audit_path=audit_path, audit_fn=audit_fn)
        # deliberate: per-file consent already happened above — via
        # input_fn/parse_override interactively, via the autonomy matrix and its
        # audit line otherwise; apply_decision requires the keyword gate
        res = etcupdate.apply_decision(newp, decision, confirm_fn=lambda _p: True)
        print(ui.info(f"etc-update applied={res['applied']} action={res['action']}"), file=sys.stderr)



def _resolve_resume(emerge_args: list[str], mode, runs_dir) -> tuple[state.RunState, list[str]]:
    """Handle --resume, returning (run, emerge_args).

    An incomplete aimerge run is continued and --resume is stripped from the
    emerge argv. Without such a run the flag stays put: emerge resumes its own
    interrupted merge, aimerge just registers a regular run around it.
    """
    if "--resume" not in emerge_args:
        run = state.new_run(emerge_args, mode)
        state.save_run(run, runs_dir)
        return run, emerge_args
    run = state.latest_incomplete(runs_dir)
    if run is None:
        print(ui.info("--resume: no incomplete aimerge run; passing --resume to emerge"),
              file=sys.stderr)
        run = state.new_run(emerge_args, mode)
        state.save_run(run, runs_dir)
        return run, emerge_args
    print(
        ui.info(
            f"resuming run {run.run_id} (state {run.state}"
            + (f", incident: {run.incident['class']})" if run.incident else ")")
        ),
        file=sys.stderr,
    )
    return run, [a for a in emerge_args if a != "--resume"]


def _post_run_digest(run, output, config_path, runs_dir, verbose: bool = False) -> None:
    try:
        cfg = load_config(config_path)
    except (ConfigError, FileNotFoundError):
        cfg = Config()
    if cfg.show_digest:
        print(digest.post_run_digest(run, output), file=sys.stderr)
    else:
        # the one digest line an operator needs when there is no recovery point to
        # restore instead: the run changed a config channel and nothing else can
        # take the change back (spec: run-reporting "Post-run digest")
        prot = getattr(run, "protection", None) or {}
        if not (prot.get("snapshot") or prot.get("archive")):
            applied = getattr(run, "repair", None) or []
            for wording in dict.fromkeys(r["undo"] for r in applied
                                         if not r.get("rejected") and r.get("undo")):
                print(ui.info(f"undo: {wording}"), file=sys.stderr)
    if cfg.changelog_digest and run.plan:
        # automatic changelog digest after a successful run (spec: run-reporting);
        # source or LLM failures must not touch the run's exit code
        try:
            client = LLMClient(cfg, verbose=verbose) if cfg.endpoint else None
            text = changelog.collect_digest(
                gh_repos=cfg.gh_repos, git_urls=cfg.git_urls, news_dir=cfg.news_dir,
                client=client, packages=[e["cpv"] for e in run.plan],
                language=cfg.resolved_language(),
            )
            if client is not None:
                ui.paint_llm_block(text, cfg.llm_colors, sys.stderr)
            else:
                print(text, file=sys.stderr)
            run.changelog = ui.strip_ansi(text)
            if run.tier_answers:
                # the changelog digest points at the levels' justifications instead of
                # pasting them in (spec: run-reporting — the report references, it
                # does not retell)
                ref = f"risk-level justifications: {run.tier_answers}"
                print(ui.info(ref), file=sys.stderr)
                run.changelog += "\n" + ref
        except Exception as exc:
            print(ui.warn(f"changelog digest skipped: {exc}"), file=sys.stderr)


def _changelog_mode(config_path, verbose=False) -> int:
    """`--changelog`: the digest of the configured feeds. A digest that could not
    be built is one error line and the generic failure code, never a traceback —
    the manual invocation reports the way the automatic one degrades, only with
    the exit code to match (spec: run-reporting "Manual changelog invocation
    fails soft")."""
    try:
        cfg = load_config(config_path)
    except (ConfigError, FileNotFoundError):
        cfg = Config()
    try:
        client = LLMClient(cfg, verbose=verbose) if cfg.endpoint else None
        text = changelog.collect_digest(
            gh_repos=cfg.gh_repos, git_urls=cfg.git_urls, news_dir=cfg.news_dir, client=client,
            language=cfg.resolved_language()
        )
    except (LLMError, OSError, ValueError) as exc:
        print(ui.err(f"changelog failed: {exc}"), file=sys.stderr)
        return 1
    if client is not None:
        ui.paint_llm_block(text, cfg.llm_colors, sys.stdout)
    else:
        print(text)
    return 0


def _meta_command(argv: list[str]) -> int | None:
    """Handle aimerge's own meta commands: --version/-V and --help.

    Rule: only argv[0] selects an aimerge mode; in any other position these
    strings are ordinary emerge arguments and are passed through. Runs before
    the compat gate: help and version must work on any host.
    """
    if argv and argv[0] in ("--version", "-V"):
        text, code = _version_text()
        print(text, end="")
        return code
    if argv and argv[0] == "--help":
        print(OWN_FLAG_HELP)
        print("Run 'aimerge -h' (or any emerge option) for emerge's own help.")
        return 0
    return None


def main(
    argv: list[str] | None = None,
    emerge_binary: str = "emerge",
    *,
    config_path: str = "/etc/portage/aimerge.json",
    runs_dir: str | None = None,
    tiers_cache: str = "/var/lib/aimerge/tiers.json",
    plan_fn=build_plan,
    protect_fn=None,
    cleanup_fn=None,
    agent_fn=None,
    systemd_check=init_check.is_systemd,
    audit_path: str | None = None,  # None -> gate.AUDIT_PATH at call time (test-injectable)
    protection_list_fn=None,
    rollback_fn=None,
    rollback_executor=None,
    gate_fn=None,
    confirm_fn=confirm,
    input_fn=None,
    etc_dir: str = "/etc/portage",
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    runs_dir = runs_dir or os.environ.get("AIMERGE_RUNS_DIR") or state.RUNS_DIR
    tiers_cache = os.environ.get("AIMERGE_TIERS_CACHE") or tiers_cache

    meta = _meta_command(argv)
    if meta is not None:
        return meta

    mode, emerge_args = parse_own_flags(argv)
    verbose = flag_present(emerge_args, VERBOSE_FLAGS)

    if mode.changelog:
        if not systemd_check():
            print(ui.warn(f"no systemd detected (init: {init_check.detected_init()}) — "
                          "changelog digest is read-only and continues"), file=sys.stderr)
        return _changelog_mode(config_path, verbose)

    blocked = _compat_gate()
    if blocked is not None:
        return blocked

    # systemd-only support (spec: cli-compat): refuse before any mutation;
    # read-only (pretend) modes warn and work, unknown init fails closed
    if not systemd_check():
        init_name = init_check.detected_init()
        if flag_present(emerge_args, PRETEND_FLAGS):
            print(ui.warn(f"no systemd detected (init: {init_name}) — "
                          "read-only modes only, plan proceeds without changes"),
                  file=sys.stderr)
        else:
            print(ui.err(
                "aimerge supports systemd hosts only; "
                f"detected init: {init_name}; refusing to mutate this system (emerge not started)"
            ), file=sys.stderr)
            return 6

    if mode.rollback:  # recovery channel (spec: system-rollback): never emerges
        return _rollback_mode(
            mode,
            list_fn=protection_list_fn,
            rollback_fn=rollback_fn or rollback_mod.rollback,
            executor=rollback_executor,
        )

    run, emerge_args = _resolve_resume(emerge_args, mode, runs_dir)

    pretend = flag_present(emerge_args, PRETEND_FLAGS)
    ask = flag_present(emerge_args, ASK_FLAGS)
    # The operator can answer only here: -p and --noninteractive stay question-free.
    interactive = not pretend and not mode.noninteractive and _stdin_is_tty()

    # Common pre-merge block (design D1): every run passes through plan ->
    # tiers -> digest/doctor; mutation runs additionally through protect
    # BEFORE any mode-specific confirmation (D2). -p stops after the plan.
    if run.state == state.VERSION_CHECK:
        state.transition(run, state.PLAN, runs_dir)
    plan_args = drop_flags(list(emerge_args), ASK_FLAGS)
    if not pretend:
        plan_args.append("--pretend")
    # Where emerge's own bytes go: stdout in -p/-a (there the plan is what the
    # operator asked for), stderr in a mutating run, whose stdout stays a
    # byte-for-byte merge passthrough (D3). What aimerge writes itself never
    # follows that choice: `own_stream` is stderr in every mode (spec:
    # console-output "Own analysis text is stderr-only").
    plan_stream = sys.stdout if (pretend or ask) else sys.stderr
    own_stream = sys.stderr
    rc, output = run_emerge_capturing(
        plan_args, emerge_binary=emerge_binary, stdout_stream=plan_stream
    )
    while rc != 0:  # repair loop for the resolve phase (wire-agent-apply-loop)
        incident = build_incident(rc, output, plan_args)
        incident["class"] = "plan-failed"
        run.incident = incident
        if run.state != state.INCIDENT:  # resumed run may already sit in INCIDENT
            state.transition(run, state.INCIDENT, runs_dir)
        else:
            state.save_run(run, runs_dir)
        proposal = _maybe_agent(
            run, config_path, agent_fn, verbose=verbose, interactive=interactive
        )
        run.agent_proposal = proposal
        applied = None
        if proposal is not None:
            # the loop is engaged only when the agent layer took part; with no
            # agent the CLI keeps its pre-loop, purely consultative behaviour
            applied = _incident_flow(
                run, mode, None,
                audit_path=audit_path or gate_mod.AUDIT_PATH,
                etc_dir=etc_dir, gate_fn=gate_fn, input_fn=input_fn,
                confirm_fn=confirm_fn,
                interactive=interactive,
                emerge_binary=emerge_binary,
            )
        if applied is None:
            state.save_run(run, runs_dir)
            return rc
        state.save_run(run, runs_dir)
        rc, output = run_emerge_capturing(
            plan_args, emerge_binary=emerge_binary, stdout_stream=plan_stream,
            env=(applied.get("action") or {}).get("env"),
        )
        run.repair[-1]["retry_rc"] = rc
        if rc == 0:  # fix verified by the retry -> the one journal entry (D1)
            _journal_verified_fix(run, applied, plan_args)

    plan = None
    cfg = None
    tier_service = None
    artifact_path = None
    # the run's level answers (change tier-answer-aggregate): the document on disk
    # and the same document fitted to the context budget
    answers_path = None
    answers_text = None
    answers_doc = None
    severity_slice = ""
    verdict = None
    # plan-triage (spec): the full plan-phase text is a run artifact on every
    # rc == 0 plan phase, clean included; the deterministic verdict exists
    # without an LLM and is stored before any enrichment can fail.
    try:
        artifact_path = state.write_run_artifact(
            run, runs_dir, state.PLAN_ARTIFACT, ui.strip_ansi(output))
        verdict = triage.scan(output, emerge_args)
        run.triage = verdict.to_dict()
        if verdict.degraded:
            severity_slice = triage.build_slice(output, path=artifact_path)
    except OSError as exc:  # an unwritable runs dir must not break emerge's flow
        artifact_path = None
        verdict = None
        print(ui.warn(f"plan triage artifact not written: {exc}"), file=sys.stderr)
    state.save_run(run, runs_dir)
    try:
        cfg = load_config(config_path)
        # levels the operator declared in /etc/portage/aimerge/tiers win over
        # everything the classifier can do, and every trouble reading that
        # directory is said out loud (spec: risk-tiers "Tier declaration is not read
        # silently")
        tiers_dir = os.environ.get("AIMERGE_TIERS_DIR") or cfg.tiers_dir
        declarations = read_declarations(tiers_dir)
        for line in declarations.warnings:
            print(ui.warn(line), file=sys.stderr)
        tier_service = _make_tier_service(cfg, cache_path=tiers_cache, verbose=verbose,
                                          declarations=declarations)
        # one read-only portage read for the run: reverse dependencies and the
        # effective USE of each package give the classifier evidence beyond the
        # name, and the estimate needs the same snapshot (evidence change D1/D8)
        tier_context = acquire_context()
        # what one plan may spend on the model, and who may be asked when it runs
        # out: the boundary question belongs to an interactive run only, and
        # `--pretend` stays question-free (spec: cli-compat)
        tier_budget = TierBudget(cfg.tier_max_calls, cfg.tier_max_seconds)
        plan_options = {"fallback": plan_fn, "context": tier_context,
                        "budget": tier_budget,
                        # the boundary question belongs to an interactive run only
                        "ask": (_budget_question(own_stream, input_fn) if interactive
                                else None),
                        "language": cfg.resolved_language(),
                        "concurrency": cfg.tier_concurrency,
                        "tiers_dir": tiers_dir}
        # reuse the pretend run we already captured; only unparseable output
        # (quiet formats) pays for the resolver again (avoid-double-resolve)
        plan = build_plan_from_output(output, emerge_args, tier_service, **plan_options)
        run.plan = [asdict(e) for e in plan.entries]
        run.classification = {
            "declared_dir": tiers_dir,
            "declared": sum(1 for entry in plan.entries if entry.tier_source == "declared"),
            "max_calls": cfg.tier_max_calls,
            "max_seconds": cfg.tier_max_seconds,
            "concurrency": cfg.tier_concurrency,
            "model_calls": tier_budget.calls,
            "sources": dict(source_counts(plan.entries)),
        }
        state.save_run(run, runs_dir)
        # the answers the levels rest on, one document per run (spec: risk-tiers
        # "Classification response forms a run aggregate"). A run that classified
        # nothing — no endpoint to ask, an empty queue — leaves no file, and nobody
        # who reads such a run treats the missing file as damage.
        if cfg.endpoint:
            try:
                answers_doc = answer_document(tier_service.ledger(), run_id=run.run_id)
                if answers_doc["packages"]:
                    answers_path = state.write_run_artifact(
                        run, runs_dir, state.ANSWERS_ARTIFACT,
                        json.dumps(answers_doc, ensure_ascii=False, indent=1))
                    answers_text = answers_block(
                        answers_doc, consent_mod.TIER_ANSWER_BUDGET, answers_path)
                    run.tier_answers = answers_path
                    state.save_run(run, runs_dir)
            except OSError as exc:  # an unwritable runs dir is not a failed plan
                print(ui.warn(f"tier answers not written: {exc}"), file=sys.stderr)
        summarize = None
        if cfg.endpoint:  # LLM summary atop the deterministic core (spec: run-reporting)
            _llm = LLMClient(cfg, verbose=verbose)

            def summarize(messages, _c=_llm):
                return _c.chat(messages)

        print(plan_digest(plan, stream=own_stream, summarize=summarize,
                          severity_slice=severity_slice,
                          language=cfg.resolved_language(),
                          answers_path=answers_path), file=own_stream)
        if is_mass_update(emerge_args, plan):
            for line in doctor_report(plan, stream=sys.stderr):
                print(line, file=sys.stderr)
    except Exception as exc:  # enrichment must never break emerge's own flow
        print(ui.warn(f"plan enrichment skipped: {exc}"), file=sys.stderr)

    world_atoms = _read_world()
    if verdict is not None and verdict.degraded:
        # the same advisory report in every mode, after the digest and before
        # any question, protection or merge (spec: plan-triage); `world` keeps
        # report and consent menu in agreement about what is executable
        for line in triage.render_report(verdict, artifact_path, for_pretend=pretend,
                                         world=world_atoms, stream=own_stream):
            print(line, file=own_stream)

    if cfg is not None:
        # unread GLSA/news: aimerge reads them itself and prints a digest —
        # the operator is never sent to read them manually (spec: repair-actions)
        try:
            unread = news_mod.list_unread()
            if unread:
                news_summarize = None
                if cfg.endpoint:
                    _news_llm = LLMClient(cfg, verbose=verbose)

                    def news_summarize(messages, _c=_news_llm):
                        return _c.chat(messages)

                for line in news_mod.report_lines(
                        unread, summarize=news_summarize,
                        plan_atoms=[e.get("cpv", "") for e in (run.plan or [])],
                        language=cfg.resolved_language()):
                    print(line, file=own_stream)
        except Exception as exc:  # a broken eselect must not break the run
            print(ui.warn(f"news digest skipped: {exc}"), file=sys.stderr)

    if pretend:
        if ask:
            # pretend dominates (spec: cli-compat): plan-only, question-free,
            # merge is never reachable with --pretend, even combined with --ask
            print(
                ui.info("--pretend takes precedence over --ask: plan shown, merge not started"),
                file=sys.stderr,
            )
        if verdict is not None and verdict.degraded and cfg is not None and cfg.endpoint:
            # deep read-only analysis only on degradation (design D6): -p keeps
            # zero questions (interactive=False -> ask_operator unavailable),
            # touches nothing and cannot change the exit code
            run.incident = with_tier_answers(
                triage.plan_incident(emerge_args, verdict, severity_slice,
                                     log_path=artifact_path), answers_doc, answers_path)
            from aimerge.sandbox import DEFAULT_JAIL_ROOTS, Sandbox
            sandbox = Sandbox(
                roots=tuple(DEFAULT_JAIL_ROOTS)
                + ((os.path.dirname(artifact_path),) if artifact_path else ())
            )
            _maybe_agent(run, config_path, agent_fn, verbose=verbose,
                         interactive=False, sandbox=sandbox)
        state.transition(run, state.DONE, runs_dir)
        return 0

    # --- mutation path (spec: consent-dialogue D1/D3) ---
    # Interactive runs answer ONE consent question before anything is created:
    # consent -> protect -> merge. Question-free runs keep the historical order
    # (protect first, then the -a Proceed? if there is no terminal to ask on).
    if interactive:
        consent_analyze = None
        if cfg is not None and cfg.endpoint:
            try:
                consent_client = LLMClient(cfg, verbose=verbose)
                # the channel is a dialogue (consent-question-channel D1/D4):
                # built once before the consent loop so history survives
                # rounds and menu rebuilds; the read-only tools see the plan
                # artifact jail, the same roots the pretend branch uses
                from aimerge.sandbox import DEFAULT_JAIL_ROOTS, Sandbox
                dialogue = consent_mod.ConsentDialogue(
                    consent_client,
                    language=cfg.resolved_language(),
                    sandbox=Sandbox(
                        roots=tuple(DEFAULT_JAIL_ROOTS)
                        + ((os.path.dirname(artifact_path),) if artifact_path else ())
                    ),
                    repairs=run.consent_repairs,
                    # the run's answers, already capped (spec: consent-dialogue "Tier
                    # and rationale answer comes from the aggregate"): a "why this
                    # level?" gets the row, not a guess. Same directory as the plan
                    # artifact, so the jail that lets the channel read the plan lets
                    # it read this too.
                    tier_answers=answers_text,
                )
                consent_analyze = dialogue.analyze
            except LLMError as exc:
                print(ui.warn(f"{exc}; consent free-text falls back to the menu"),
                      file=sys.stderr)

        # variants this run executed but the file says nothing changed
        # (whitelist effect check, design D4): not repairs, not offered again
        no_effect: set[str] = set()

        def _consent_execute(spec):
            """Runs the typed action after the audit line (inside gate
            .apply_variant): the whitelist interpreter stays the only writer."""
            act = dict(spec.action or {})
            if act.get("type") == "package-edit":
                res = _apply_action(act, run=run, etc_dir=etc_dir)
                if res.get("status") == "rejected":
                    # the channel refused its destination (design D4): reason
                    # printed, nothing mutated — not a fix, so not counted as
                    # one and the menu just comes back with it
                    return
                run.consent_repairs.append({"variant": spec.key, "action": act})
                return
            elif act.get("type") == "command":
                res = _apply_action(act, run=run, emerge_binary=emerge_binary)
                if res.get("status") == "no-effect":
                    # rc 0 but the world line is still there (or unreadable):
                    # the exit wording already printed the manual command —
                    # this is not a fix and must not come back next round
                    no_effect.add(spec.key)
                    return
                if res.get("status") != "executed":
                    # TOCTOU rejection (D2): message already printed by the
                    # validator, nothing mutated — not journaled as a fix
                    return
                run.consent_repairs.append({"variant": spec.key, "action": act})
                for out_line in (res.get("output") or "").splitlines():
                    print(ui.info(f"{spec.key}: {out_line}"), file=sys.stderr)
                return
            elif act.get("type") == "etc-update":
                pending = etcupdate.pending_for(act["path"])
                if not pending:
                    print(ui.info(f"no pending config update for {act['path']} "
                                  "on disk — nothing applied"), file=sys.stderr)
                    return
                # plan-phase findings are NOT gated by etc_update_after_build
                # (spec: etc-update-llm) — that flag governs post-build only
                _etc_flow(run, config_path,
                          llm=consent_analyze is not None,
                          verbose=verbose, paths=[pending],
                          require_after_build=False, interactive=interactive,
                          audit_path=audit_path)
            run.consent_repairs.append({"variant": spec.key, "action": act})

        def _consent_replan():
            """Full re-resolve after an applied repair (task 1.4): fresh
            pretend-plan + triage verdict, no digest, no LLM call."""
            nonlocal plan, world_atoms
            rc2, out2 = run_emerge_capturing(plan_args, emerge_binary=emerge_binary,
                                             stdout_stream=sys.stderr)
            if rc2 != 0:
                print(ui.err(f"re-resolve after repair failed (emerge rc={rc2}); "
                             "merge not attempted"), file=sys.stderr)
                return rc2
            # a fresh ceiling for a fresh queue: the repair changed what is queued,
            # and the operator already spent their patience in the first plan phase.
            # No question here — this is a repair loop, not the moment one is asked.
            replan_budget = TierBudget(cfg.tier_max_calls, cfg.tier_max_seconds)
            plan = build_plan_from_output(out2, emerge_args, tier_service,
                                          fallback=plan_fn, context=tier_context,
                                          budget=replan_budget, ask=None,
                                          language=cfg.resolved_language(),
                                          concurrency=cfg.tier_concurrency,
                                          tiers_dir=tiers_dir)
            run.plan = [asdict(e) for e in plan.entries]
            run.classification = {**(run.classification or {}),
                                  "replan_model_calls": replan_budget.calls,
                                  "sources": dict(source_counts(plan.entries))}
            verdict = triage.scan(out2, emerge_args)
            run.triage = verdict.to_dict()
            # emaint --fix world / deselect rewrote the world file: the next
            # menu validates its slots against the fresh membership
            world_atoms = _read_world()
            state.save_run(run, runs_dir)
            print(ui.info("re-resolved after repair: plan "
                          + ("still degraded" if verdict.degraded else "is clean now")),
                  file=sys.stderr)
            return None

        while True:
            specs, manual = consent_mod.menu_specs(run.triage, plan, world=world_atoms,
                                                   etc_dir=etc_dir, run_id=run.run_id,
                                                   exclude=frozenset(no_effect))
            decision = consent_mod.run_dialog(
                specs,
                contract_block=consent_mod.protect_contract(
                    plan, fs=rollback_mod.detect_root_fs(), run_id=run.run_id),
                manual=manual,
                mode=asdict(mode),
                audit_path=audit_path or gate_mod.AUDIT_PATH,
                echo=lambda s: print(s, file=own_stream),
                input_fn=input_fn,
                analyze=consent_analyze,
                execute=_consent_execute,
                stream=own_stream,
            )
            status = decision["status"]
            if status == "applied":
                rc2 = _consent_replan()
                if rc2:
                    _print_survive_hint(run)
                    return rc2
                continue  # rebuilt menu from the fresh verdict — unlimited rounds
            if status != "merge":
                print(ui.info(decision.get("reason") or "aborted"), file=sys.stderr)
                if ask:
                    # 'n' equivalence with the legacy Proceed? (task 2.1):
                    # exit code 0; no point existed yet, so there is nothing
                    # to clean up (D3 keeps abort free of side effects)
                    state.transition(run, state.DONE, runs_dir)
                    return 0
                state.save_run(run, runs_dir)  # run stays resumable: nothing ran
                _print_survive_hint(run)
                return 130
            break  # merge consented -> recovery point now (D2 holds: still before merge)

    # protection first for question-free runs; consent was already given interactively
    prot, code = _establish_protection(
        run, plan, mode, runs_dir=runs_dir,
        protect_fn=protect_fn, cleanup_fn=cleanup_fn, confirm_fn=confirm_fn)
    if code is not None:
        return code

    queue_tiers = sorted({e.tier for e in plan.entries}) if plan is not None else []
    tiers_note = f" (queue {level_phrase(queue_tiers)})"
    if ask and not interactive and not mode.noninteractive:
        # -a without a terminal to run the consent dialogue on: consent that cannot be given is
        # not consent, so the run declines instead of reading an answer out of a pipe (design
        # D1b; spec: agent-loop-consent "Question-free modes request no input", consent-dialogue
        # "Non-interactive without a dialogue"). The outcome is the one the read used to produce
        # on a closed stdin — declined merge, exit 0 — even under the responsibility flag, which
        # the legacy question blocked all the same. The autonomy gate below is what a scripted
        # run reaches: --noninteractive with --i-understand-the-risks.
        print(ui.info(f"no terminal for the consent dialogue{tiers_note}: merge not attempted "
                      "(consent cannot be given without a terminal); a scripted run goes through "
                      "--noninteractive with "
                      "--i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences"),
              file=sys.stderr)
        if prot.snapshot or prot.archive_dir:
            for line in (cleanup_fn or rollback_mod.cleanup)(prot):
                print(ui.ok(line), file=sys.stderr)  # D5: no merge -> no point
        state.transition(run, state.DONE, runs_dir)
        return 0

    # autonomy gate (spec: agent-loop-consent): the matrix decides and audits
    # every mutation merge; the printed line carries the actual verdict (D4)
    allowed, gate_reason = _mutation_gate(mode, plan, audit_path=audit_path or gate_mod.AUDIT_PATH)
    if allowed:
        print(ui.info(f"autonomy gate: {gate_reason}"), file=sys.stderr)
    else:
        print(ui.err(f"autonomy gate: merge blocked — {gate_reason}"), file=sys.stderr)
        if prot.snapshot or prot.archive_dir:
            for line in (cleanup_fn or rollback_mod.cleanup)(prot):
                print(ui.ok(line), file=sys.stderr)  # blocked before mutations
        state.transition(run, state.DONE, runs_dir)
        return 7

    merge_args = drop_flags(emerge_args, ASK_FLAGS + PRETEND_FLAGS)
    state.transition(run, state.MERGE, runs_dir)
    applied = None  # last applied repair spec, if the repair loop ever runs
    try:
        rc, output = run_emerge_capturing(merge_args, emerge_binary=emerge_binary)
        while rc != 0:  # failure -> agent -> consent gate -> apply -> retry (spec: agent-loop-consent)
            run.incident = with_tier_answers(
                build_incident(rc, output, merge_args), answers_doc, answers_path)
            state.transition(run, state.INCIDENT, runs_dir)
            proposal = _maybe_agent(
                run, config_path, agent_fn, verbose=verbose, interactive=interactive
            )
            run.agent_proposal = proposal
            applied = None
            if proposal is not None:
                applied = _incident_flow(
                    run, mode, plan,
                    audit_path=audit_path or gate_mod.AUDIT_PATH,
                    etc_dir=etc_dir, gate_fn=gate_fn, input_fn=input_fn,
                    confirm_fn=confirm_fn,
                    interactive=interactive,
                    emerge_binary=emerge_binary,
                )
            if applied is None:
                break
            state.transition(run, state.MERGE, runs_dir)  # INCIDENT -> MERGE exists
            rc, output = run_emerge_capturing(
                merge_args, emerge_binary=emerge_binary,
                env=(applied.get("action") or {}).get("env"),
            )
            run.repair[-1]["retry_rc"] = rc
    except KeyboardInterrupt:
        # interrupted finish (task 2.4): the recovery point survives — say so
        _print_survive_hint(run, prot)
        state.save_run(run, runs_dir)
        raise
    if rc == 0:
        if prot.snapshot or prot.archive_dir:
            # task 2.4: name the point before it is auto-deleted with the run
            point = prot.snapshot or prot.archive_dir
            print(ui.ok(f"recovery point {point} — removed with the run; "
                        "after a merged queue --rollback no longer applies"),
                  file=sys.stderr)
            for line in (cleanup_fn or rollback_mod.cleanup)(prot):
                print(ui.ok(line), file=sys.stderr)
        state.transition(run, state.DONE, runs_dir)
        _post_run_digest(run, output, config_path, runs_dir, verbose)
        if applied is not None:  # merge failure repaired -> the one entry (D1)
            _journal_verified_fix(run, applied, merge_args)
        for rep in run.consent_repairs:  # consent fixes the merge just verified
            _journal_verified_fix(run, {"key": rep["variant"], "action": rep["action"]},
                                  merge_args)
    else:  # run stays in INCIDENT: advisory report, rollback offer, etc flow
        _offer_rollback(
            mode,
            prot,
            run,
            rollback_fn=rollback_fn or rollback_mod.rollback,
            executor=rollback_executor,
        )
        if ask:
            _etc_flow(run, config_path, verbose=verbose, interactive=interactive,
                      audit_path=audit_path)
        else:
            _etc_flow(run, config_path, llm=False, interactive=interactive)
    state.save_run(run, runs_dir)
    return rc


if __name__ == "__main__":
    sys.exit(main())
