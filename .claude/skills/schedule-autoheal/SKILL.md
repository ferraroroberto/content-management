---
name: schedule-autoheal
description: Run a planning scheduler unattended and self-heal selector breakage from platform UI drift — probe the live DOM, apply a selector-only fix, re-validate by dry-run, then when confident file an issue, open a PR and merge; when not confident, ping Telegram and stop. E.g. "/schedule-autoheal all --dry-run", "/schedule-autoheal twitter --live".
---

# schedule-autoheal

Run the scheduler; if it just works, say so and stop (minimal tokens). If a step fails because a platform's DOM drifted, **self-heal in place** and either land the fix end-to-end or escalate cleanly.

Invoking this skill authorizes running the scheduler and, **only when the confidence gate below is met**, committing/pushing/PR/merging a selector-only fix.

This is a **public repo** — never put secrets, internal identifiers, or private
project references in issues, PRs, commit messages, or pings.

## Arguments

`<platform|all> [--live|--dry-run] [--debug] [--skip-<platform>] [--from-result <path>]`

- `platform` ∈ `linkedin|instagram|twitter|threads|all`. `all` runs the full pipeline.
- Mode defaults to `--dry-run`. `--live` actually schedules.
- `--from-result <path>` skips the run and heals from an existing `results/planning/<ts>-result.json`.

## Step 1 — run (unless `--from-result`)

- `all` → `& .\.venv\Scripts\python.exe -m tools.planning.planning_pipeline <mode> [--debug] [--skip-*]`
- single platform → `& .\.venv\Scripts\python.exe -m tools.planning.<platform>.schedule_<platform>_posts --all-wip <mode> [--debug]`

Then read `results/planning/latest-result.json`, written by `tools/planning/planning_pipeline.py`; its
schema fields `status`, `detail`, `screenshot`, `failure_kind` live in `tools/planning/_failure.py`.

## Step 2 — triage

- `verdict == "clean"` → **report "✅ it worked", stop.** Do not edit anything.
- `verdict == "running"` or `"interrupted"` once the run has ended → the run was killed mid-stage and never wrote a summary. Not heal-eligible: **escalate** (Step 5) with the record's `stage` and `completed_stages`.
- Otherwise collect every row whose `failure_kind != "none"`.
  - `failure_kind == "ui-drift"` → **heal-eligible** (Step 3).
  - `login-required` / `data-error` / `other` → **not** heal-eligible → **escalate** (Step 5).

Heal at most **one platform per invocation cycle**; re-run to pick up the next.

## Step 3 — heal a UI-drift failure (selector-only)

1. From the failing row, note the platform, the failing step (in `detail`), and the
   `screenshot` path. Read the screenshot if helpful.
2. **Probe the live DOM:** `& .\.venv\Scripts\python.exe -m tools.planning._probe <platform>`
   (`--url <page>` targets a specific page). It opens the platform's real-Chrome session
   through the existing session helper (stealth + shared-profile lock-wait handled there, **never re-inline launch args**) and prints ranked `role + accessible name`
   candidates.
3. **Locate the broken selector:**
   - Every platform centralises its accessible-name labels in its own
     `tools/planning/<platform>/<platform>_labels.py` registry (`linkedin_labels.py`,
     `twitter_labels.py`, `threads_labels.py`, `instagram_labels.py`) — keep the
     `EN | ES` alternations where present. That registry is the first edit target.
   - Fall back to `tools/planning/<platform>/schedule_<platform>_posts.py` only for a
     structural selector still inline there (`data-testid`, `role="dialog"`,
     CSS/`text=` engine selectors) — those deliberately stay out of the registry.
4. **Apply a selector-only edit.** Re-anchor the role/text selector on the new accessible
   name from the probe. Prefer role + name anchors; **never** anchor on a class (names rotate). The diff must be a pure selector-string change — no
   control-flow, scheduling-logic, or unrelated edits.
5. **Re-validate:** re-run that platform `--dry-run`. Bounded retries — **max 2** heal
   attempts per row; if still failing, **escalate** (Step 5).

## Step 4 — confidence gate

**Confident** = ALL of:
- the probe yielded exactly **one** strong role/text candidate for the failing element, AND
- the post-edit `--dry-run` **passes**, AND
- the diff is a **pure selector-string** change.

### Confident → land it end-to-end

Mirror the repo's issue/PR conventions. One **separate issue per drift**.

1. `gh issue create --title "fix(<platform>): <one-line drift>" --body "<before/after selector + probe evidence + screenshot path>" --label bug --assignee @me`
2. Branch: `git checkout -b fix/<issue-n>-<slug>`
3. Commit (no AI attribution trailer):
   ```
   fix(<platform>): re-anchor <selector> after UI drift

   - <old> → <new> accessible name (probe evidence in PR)
   - dry-run validated
   ```
4. `git push -u origin <branch>`
5. `gh pr create --title "<same>" --body "Closes #<n>\n\n<before/after + probe evidence>"`
6. Wait for CI green, then merge + delete branch (`gh pr merge --merge --delete-branch`), land on `main`.

### Not confident → escalate (Step 5)

Leave the working tree clean (or the branch un-pushed) and hand off.

## Step 5 — escalate via Telegram, then stop

Send the ping through the **fleet-wide bot helper** (provided by `fleet-config`, zero
install at `~/.claude/hooks/notify_send.py`):

```
$py = "$env:USERPROFILE/.fleet/config/.venv/Scripts/python.exe"
# machine-path-exempt: legacy fallback while ~/.fleet is not yet written on every machine; user-path-exempt: the same fallback
if (-not (Test-Path $py)) { $py = "E:/automation/fleet-config/.venv/Scripts/python.exe" }
& $py "$HOME/.claude/hooks/notify_send.py" --category attention --text "<message>"
```

- Do **not** pass a chat id; the fleet's `hooks/projects.toml` owns the destination. `--category attention` is the
  point: a stuck scheduler is come-look.
- The message must contain: platform, failing step, the screenshot path, the probe's top
  candidates, and exactly what you need decided.
- Use this helper, **not** an MCP chat connector — a connector posts **as the user**, so
  nobody is notified. Its token lives in `~/.claude/settings.json` env (`TELEGRAM_BOT_TOKEN`), never
  in this repo; see `fleet-config/docs/operations/telegram-workflow.md`.
- If the helper reports a failure (missing token, no chat configured, API error), surface
  it in the run output and still **stop**. Either way: do not commit, push, or
  merge anything ambiguous.

## Guardrails (non-negotiable)

- **Selector-only edits.** Never touch control flow, scheduling logic, or anything outside
  the selector string / label module on the auto-heal path.
- **Dry-run must pass before any commit, and before any `--live`.**
- **A row with `status == "UNCONFIRMED"` may already be live.** Do not run that platform
  `--live` again until a person has checked it there; escalate (Step 5) and say so.
- **Bounded autonomy.** Max 2 heal attempts per row; one platform healed per cycle; hard
  stop on `login-required`, `data-error`, ambiguous DOM, or anything unexpected.
- **Anti-bot discipline preserved.** Always go through the existing
  `tools/planning/<platform>/<platform>_session.py` helpers (real Chrome, stealth, profile
  lock-wait). Never re-inline launch args.
- **Human-reviewable trail.** Every landed fix has an issue + PR with before/after selector
  and probe evidence; never a silent push to `main`.
- **Public repo hygiene.** No secrets / internal refs in any issue, PR, commit, or ping.

## Verification gate (before declaring done)

- `& .\.venv\Scripts\python.exe -m py_compile <edited files>`
- the validating `--dry-run` for the healed platform passes
- `ruff check .` if configured
