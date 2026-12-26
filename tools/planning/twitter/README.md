# `twitter/` — X (Twitter) planning & scheduling

Drives X's native composer + Schedule modal at `https://x.com/home` to
schedule next week's single-image, single-text posts from the Notion
editorial database. Mirror of `instagram/` and `linkedin/`. Posting time:
**15:00 local** (Europe/Madrid).

This is a planner, not a bot. No likes, comments, follows, or DMs are
automated. The script only places pre-written content into X's native
scheduler.

---

## Workflow

```mermaid
flowchart LR
    A[Notion editorial DB<br/>WIP IG ticked for next week] -->|instagram.clone_to_other_platforms| B[illustration TW + text TW + WIP TW]
    B -->|twitter.schedule_twitter_posts| C[Open x.com/home<br/>real Chrome, dedicated profile]
    C --> D[For each WIP-TW day]
    D --> E[Side-rail Post button<br/>opens composer modal]
    E --> F[Type caption via keyboard<br/>Lexical editor]
    F --> G[Upload image via<br/>input[data-testid=fileInput]]
    G --> H[Click Schedule toolbar icon]
    H --> I[Fill 6 native selects<br/>Month/Day/Year/Hour/Minute/AM-PM]
    I --> J[Confirm → final Schedule button]
    J --> K[Untick WIP TW in Notion<br/>idempotency]
```

---

## Scheduled-list check

From the final Schedule click onward a failure no longer proves nothing
happened: X can take the post and still show an error over a composer that
holds it. Such a row is not retried; in the same session the driver opens X's
scheduled list (`https://x.com/compose/post/unsent/scheduled`) and reads it
back (`twitter_scheduled_list.py`). It only reads: nothing is clicked.

A post counts as listed when one entry has the row's date, the row's posting
time **and** the opening of its caption (first 40 characters, with spacing and
quote marks normalised). Text alone is not enough, because captions repeat
across weeks.

| What the list shows | Row outcome | WIP TW | Summary detail |
|---|---|---|---|
| The post at its date, time and opening text | `LIVE` | unticked | names the scheduled-list confirmation |
| A list read to its end without it | `FAIL` | ticked | says it is not in the scheduled list |
| Not readable | `UNCONFIRMED` | ticked | starts `POST MAY BE LIVE`: check on X before the next run |

"Not readable" covers a login wall, a dialog that does not render, a list with
no entry at all, an entry whose date header the driver does not understand (the
header is matched in English) and a list still growing after 40 scrolls.

**Before the next run, check every `UNCONFIRMED` row on X** (Unsent posts →
Scheduled). If the post is there, untick `Work in Progress TW` by hand; the next
run schedules the row again otherwise.

---

## CLI

| Command | Effect |
|---------|--------|
| `python -m tools.planning.twitter.bootstrap_session` | One-time interactive login → saves `twitter/chrome_user_data/` (gitignored). |
| `python -m tools.planning.twitter.schedule_twitter_posts --date YYYYMMDD --dry-run --debug` | Single-day rehearsal up to `Confirm`, then cancels. Screenshot at `results/twitter/<day>-post-dryrun.png`. |
| `python -m tools.planning.twitter.schedule_twitter_posts --date YYYYMMDD --live --debug` | Single-day live schedule. |
| `python -m tools.planning.twitter.schedule_twitter_posts --week-start YYYY-MM-DD --live` | Schedule all WIP-TW rows in that week (Mon → Sun). |
| `python -m tools.planning.twitter.schedule_twitter_posts --week-start YYYY-MM-DD --live --force` | Same, but also schedule rows that already have `link TW` populated. |

Default mode (no `--live` / `--dry-run`) is governed by
`twitter.dry_run_default` in `config/config.json` (currently `true`).

---

## Notion field map (consumes the IG-clone output)

| Role | Column |
|------|--------|
| Day title (YYYYMMDD) | `day` |
| Idempotency marker (untick on success) | `Work in Progress TW` |
| Image filename source | `illustration TW` → illustrations DB → `illustration` |
| Caption | `text TW` |
| Already-posted guard (`--force` to override) | `link TW` |

All TW columns are pre-populated by
`instagram/clone_to_other_platforms.py` from the IG side of the editorial
DB. The scheduler only **reads** these (and unticks WIP-TW after a
successful live run).

---

## Validated selectors (verified against `x.com/home`)

> **Centralised labels:** every user-facing accessible name (dialog dismissals, the Schedule toolbar, Confirm, the final Schedule action, the discard / cancel prompts) is defined as a compiled regex in [`twitter_labels.py`](twitter_labels.py) — `DISMISS_DIALOG_BTN_RES`, `SCHEDULE_TOOLBAR_BTN_RE`, `CONFIRM_BTN_RE`, `FINAL_SCHEDULE_BTN_RE`, `DISCARD_BTN_RES`, `CANCEL_CLOSE_BTN_RES`, plus the scheduled list's entry header `SCHEDULED_FOR_RE`. When X relabels a button or A/Bs a wording, extend the alternation there — do **not** re-inline a `re.compile` at the call site. The structural `data-testid` hooks below stay inline in the driver.

| Step | Selector | Notes |
|------|----------|-------|
| Open composer | `a[href="/compose/post"]` (fallback: `[data-testid="SideNav_NewTweet_Button"]`) | Side-rail Post link; opens a clean modal. |
| Caption textarea | `[role="dialog"] textarea` (fallback: `[role="dialog"] [data-testid="tweetTextarea_0"]`) | Native `<textarea aria-label="What's happening?">` or legacy Lexical — click then `keyboard.type(...)`. |
| Image / video upload | `[role="dialog"] input[type="file"]` (fallback: `input[data-testid="fileInput"]`) | Pre-mounted inside the composer dialog — `set_input_files(path)` works directly. |
| Attachment preview | `[role="dialog"] img[src^="blob:"]`, `[role="dialog"] video`, `[data-testid="attachments"]` | Wait for this to appear before continuing. |
| Schedule toolbar icon | `[role="dialog"] button[aria-label="Schedule post" i]` (fallback: `button[data-testid="scheduleOption"]`) | Opens the date/time Schedule popover. |
| Date / time picker | `[role="dialog"]` holding `input[type="time"]` + `button[aria-label="<Weekday>, <Month> <D>, <YYYY>"]` (fallback: 6 positional `<select>`s) | Calendar popover steps from the month in its header (`December 2026`) to the target's via `Next month` / `Previous month`, because the neighbouring months' days are in the grid but disabled; a day still disabled in its own month raises `DateNotSelectableError`. It sets 24 h `HH:MM` via native `<input type="time">`. |
| Confirm | Schedule dialog's `CONFIRM_BTN_RE` (`Schedule` or `Confirm`, fallback `[data-testid="scheduledConfirmationPrimaryAction"]`) | Scoped to the schedule popover; returns to composer with `"Will send on …"` banner and flips composer primary button to `Schedule`. |
| Final schedule action | `[role="dialog"]` `FINAL_SCHEDULE_BTN_RE` (`^schedule$`, fallback `[data-testid="tweetButton"]`) | Submits; modal composer closes back to feed. |
| Scheduled list | `[role="dialog"]` holding `a[href="/compose/post/unsent/scheduled"][aria-selected="true"]` | Other dialogs stay mounted behind it. |
| Scheduled-list entry | `[data-testid="unsentTweet"]` or `div:has(> div svg[data-icon="icon-calendar-schedule"])` | Header "Will send on Sat, Dec 12, 2026 at 3:00 PM" in local time; emoji drawn as `img[alt]`. |
| Modal-only dismissal scope | `[role="dialog"]` | Always scope dismissals to dialogs — page-wide `^close$` hits the side-rail Close button. |

---

## Gotchas (hard-won on first live run)

1. **Don't trust the inline composer.** `/home` shows a `What's happening?`
   textbox at the top of the feed but it can carry stale draft state across
   sessions. Always open the modal composer via
   `[data-testid="SideNav_NewTweet_Button"]` for a guaranteed-clean state.

2. **Lexical, not contenteditable.** `.fill()` on
   `[data-testid="tweetTextarea_0"]` silently does nothing — the React
   onChange doesn't fire on synthetic events in some builds. Click the
   textarea, then `page.keyboard.type(caption, delay=4)`.

3. **`select_option(label="May")` flakes; use `value="5"`.** X's Month
   `<select>` uses 1-indexed integer values
   (`<option value="5">May</option>`). The combobox-fallback path that
   clicks `<option>` elements directly DOES NOT WORK — native `<option>`s
   aren't visible/clickable like ARIA options. Index-by-position with
   `select_option(value=…)` is the reliable path.

4. **The Schedule modal contains exactly six native selects in fixed
   order.** Month, Day, Year, Hour, Minute, AM/PM. Anchor by index rather
   than by `aria-label` — X does not always set `aria-label` on the select
   elements themselves (the visible labels live in sibling `<label>`
   elements that don't bind via `for=`).

5. **Scope modal dismissals to `[role="dialog"]`.** Page-wide
   `get_by_role("button", name=/^close$/i)` clicks the side-rail nav's
   Close affordance and prevents the composer from ever opening.

6. **Hard-refresh between days.** `page.goto(feed_url)` between each row
   resets the composer state — without it, the previously-scheduled post
   sometimes lingers in the inline composer area.

7. **`link TW` idempotency.** Skip rows where `link TW` is already set
   unless `--force` is passed (matches the LinkedIn / IG pattern). Note
   `link TW` is populated downstream by `notion_update.py` after X
   publishes — not by the scheduler itself; the scheduler's idempotency
   marker is `Work in Progress TW`.

8. **`Schedule` button (final action) shows up where `Post` used to be.**
   It's still `[data-testid="tweetButton"]` — same testid, different
   label. Use `.last` to avoid ambiguity with the inline composer's button
   on the underlying feed.

9. **Never use `count()` as a readiness test.** `Locator.count()`
   returns immediately — it asks "is it there *right now*", not "wait for it".
   A row that arrives while X is still showing its black splash screen finds
   nothing mounted, burns through every candidate selector in milliseconds and
   fails, while its siblings on the same warm page all succeed. Use
   `planning._waits.click_until_effect` / `wait_for_first_ready`, which
   re-resolve against the live DOM until a deadline. The effect for the
   composer must be `[role="dialog"] [data-testid="tweetTextarea_0"]` — the
   bare testid also matches the **inline** composer that is always present on
   `/home`, so a looser effect is satisfied on arrival and the modal never
   opens at all.

10. **Row retry stops at the final Schedule click.** `planning._failure.attempt_row`
    re-attempts a row that failed *before* the post was committed, but
    `schedule_post` raises `PostMayBeLiveError` from `_click_final_schedule_action`
    onward — past that point a failure no longer proves nothing happened, and a
    retry would double-post. The row is settled by the
    [scheduled-list check](#scheduled-list-check) instead.

---

## Files

| File | Purpose |
|------|---------|
| `bootstrap_session.py` | Interactive Chrome login → saves dedicated profile. |
| `twitter_session.py` | Playwright wrapper: persistent context, login-check, failure-screenshot helper. |
| `schedule_twitter_posts.py` | Main scheduler — Notion query, payload resolution, X UI driver. |
| `twitter_scheduled_list.py` | Reads X's scheduled list to settle a row that may be live. |
| `chrome_user_data/` | Dedicated Chrome profile (gitignored). Never the user's main Chrome profile — `_resolve_user_data_dir` refuses paths that look like it. |

Failure screenshots land in `results/twitter/`.
