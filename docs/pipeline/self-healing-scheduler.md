# Self-healing scheduler

The planning schedulers drive live third-party web UIs (LinkedIn, X, Instagram,
Threads) whose DOM drifts almost weekly — an `aria-label` appears, a header is
retyped, a toolbar relocates — silently breaking a selector. This page documents
the loop that turns that break-and-fix cycle into a set-and-forget operation.

## The flow

1. The **planning tab** (`tools/app/tab_planning.py`) has a **🔧 run + autoheal
   (console)** button. It launches `tools/app/autoheal_console.py` in a **visible,
   detached console** (`CREATE_NEW_CONSOLE`) running the `/schedule-autoheal`
   skill headless. The window shows the live run; the in-app panel mirrors it by
   tailing the tee'd log file. `launch_autoheal.bat` is the equivalent manual
   entry point.
2. The skill runs the scheduler (or `tools/planning/planning_pipeline.py`) and reads the
   machine-readable result at `results/planning/latest-result.json`.
3. **Clean run → "it worked", stop.** Minimal tokens, no intervention.
4. **UI-drift failure → self-heal in place**: probe the live DOM, apply a
   selector-only fix, re-validate with a dry-run.
   - **Confident** → file a drift issue, branch, commit, PR (`Closes #N`),
     merge, delete branch, land on `main` — the whole issue lifecycle,
     autonomously. One issue per drift.
   - **Not confident** → ping the user on Telegram and stop for interactive
     handling.

## The machine-readable contract

`tools/planning/planning_pipeline.py` writes, alongside the human-readable markdown summary, a
structured `results/planning/<ts>-result.json` plus a stable
`latest-result.json` pointer. Each platform row carries:

| field          | meaning                                                        |
|----------------|----------------------------------------------------------------|
| `status`       | scheduler row status (`LIVE`/`DRY`/`FAIL`/`LOGIN-REQUIRED`/…)   |
| `detail`       | free-text error / status detail                                |
| `screenshot`   | failure screenshot path, lifted out of `detail`                |
| `failure_kind` | heal-eligibility class from `tools/planning/_failure.py`             |

## Run state — `tools/planning/run_state.py`

The pipeline writes the record at the start of the run and before each stage, with `verdict: "running"`, the `pid`, the `stage` under way and `completed_stages`; the final write replaces it with `clean` or `failures`. A killed process writes nothing, so a record still saying `running` whose pid is gone (or older than six hours, in case the OS reused the pid) reads as `interrupted`: `effective_verdict` makes that call for the planning tab, and the autoheal skill treats a `running` record after its own run as the same case. The record also carries `skipped_stages` (the `--skip-*` opt-outs), so `not_run_stages` can name the stages after the one that died that never started, and `resume_command` builds the `tools/planning/planning_pipeline.py` invocation that skips what finished and redoes the rest. The planning tab shows both, and the daily `tools/reporting/reporting_pipeline.py` run reads the record (`check_planning_run`) and adds it to its one Telegram alert and non-zero exit, so a dead run reaches the owner without opening the tab; the alert repeats daily until the remainder is re-run or the next weekly run replaces the record, and a record that cannot be read is listed as unverified. The command re-runs the stage that died too: check that platform's own scheduler first, because a post it half scheduled is not undone. The first log line of a run carries its pid and its parent's pid: when a run dies silently, the log ending mid-stage with no traceback means the process was ended from outside (a host sleep or logoff, a task-scheduler stop, a manual kill), and the parent pid on that line names the launcher to look at in the host's own logs. An interrupted run is never heal-eligible. The rows of the stage it died in keep their WIP tick, so the next run picks them up again; a post that stage had half scheduled on the platform is not undone.

## Failure classification — `tools/planning/_failure.py`

`classify(status, detail)` is a pure function imported by **both** the pipeline
(which stamps `failure_kind`) and the skill (which reads it), so the two can
never disagree.

| `failure_kind`   | trigger                                          | action            |
|------------------|--------------------------------------------------|-------------------|
| `ui-drift`       | Playwright timeout / locator / selector phrasing | **auto-heal**     |
| `login-required` | session logged out                               | escalate (human)  |
| `data-error`     | payload / caption / illustration / Notion miss   | escalate (human)  |
| `other`          | anything unclassified                            | escalate (human)  |
| `none`           | not a failure (`LIVE`/`DRY`)                      | —                 |

An `UNCONFIRMED` row (the post may be live) is always `other`, whatever its error
text says: a person checks the platform before anything runs that row again.

Only `ui-drift` is auto-fixed, and only with **selector-only** edits.

## The probe — `tools/planning/_probe.py`

`python -m tools.planning._probe <platform>` opens the platform's live page through its
existing `tools/planning/<platform>/<platform>_session.py` helper (real Chrome,
stealth, shared-profile lock-wait — never re-inlined) and dumps the accessibility
tree as a ranked list of `role + accessible name` candidates — exactly the shape
a Playwright `get_by_role(role, name=...)` selector needs. Class-based candidates
are deliberately omitted: the per-platform READMEs warn class names rotate, so a
class-anchored fix would re-break next week.

Every platform now centralises selectors in its own `*_labels.py` registry —
`tools/planning/linkedin/linkedin_labels.py`, `tools/planning/twitter/twitter_labels.py`,
`tools/planning/threads/threads_labels.py`, `tools/planning/instagram/instagram_labels.py`
— that registry is the first edit target for a fix. Fall back to any
structural test-id still inline in `schedule_<platform>_posts.py` only when
the registry has no matching entry.

## The confidence gate

A fix lands end-to-end only when **all** hold: exactly one strong role/text
candidate, the validating dry-run passes, and the diff is a pure selector-string
change. Otherwise the skill escalates via the **fleet-wide bot helper**
(`~/.claude/hooks/notify_send.py`, provided by `fleet-config`) with
`--category attention` — the fleet's `hooks/projects.toml` owns which chat that
is, so no destination lives in this repo — and stops. A bot identity is used
deliberately: an MCP chat connector posts *as the user*, so no notification fires
and the escalation would land silently. The bot token
lives in `~/.claude/settings.json` env (`TELEGRAM_BOT_TOKEN`), never in this repo;
see `fleet-config/docs/operations/telegram-workflow.md`.

## The visible-console + tee mechanism

Borrowed from the `app-launcher` sister project (its `codebase-audit-fleet` job;
see that repo's `docs/lessons-launcher-owned-pty.md`):

- **`--verbose` is load-bearing.** `claude -p` buffers its result without it, so
  the console looks dead until the very end. With `--verbose` it streams
  turn-by-turn activity live.
- **`--permission-mode bypassPermissions`** lets the unattended heal edit files,
  run `gh`, and call MCP tools with no human at the prompt.
- **`--output-format stream-json` is what actually streams.** Plain
  `claude -p --verbose` (text format) **block-buffers** and flushes its whole
  output at exit — the console looks dead for the entire run, then dumps
  everything at the end. `--output-format stream-json` (requires `--verbose`)
  emits one JSON event the instant each step happens (init, each assistant
  thinking/text/tool_use block, each tool_result, the final result).
  `tools/app/autoheal_console.py` reads those events with `readline()` and
  pretty-prints each into a readable live feed (`💭` thinking, `🔧` tool calls,
  `↳` results), teed to **both** the visible console and a log file the app
  tails.
- **Detached ≠ untracked.** The console is spawned `CREATE_NEW_CONSOLE` (visible,
  independent) but the `Popen` handle is kept so the run stays listable/killable.
- **Remote Control for mobile.** The invocation adds `--remote-control autoheal`
  so the run is also viewable/drivable from the Claude mobile/web app — handy for
  answering a "not confident" escalation from the phone. Toggle off with
  `--no-remote-control` on `tools/app/autoheal_console.py`.

## Guardrails

- Selector-only edits — never control flow or scheduling logic on the heal path.
- Dry-run must pass before any commit and before any `--live`.
- Bounded autonomy — max 2 heal attempts per row, one platform per cycle; hard
  stop on login / data / ambiguous DOM.
- Anti-bot discipline preserved — always through the existing session helpers.
- Human-reviewable trail — every landed fix has an issue + PR with before/after
  selector and probe evidence; never a silent push to `main`.
