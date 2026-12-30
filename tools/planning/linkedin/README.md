# LinkedIn Planning Automation

Plays back the weekly LinkedIn-scheduling routine via Playwright + real Chrome. Reads upcoming days from the Notion editorial database, drives LinkedIn's native "Schedule for later" flow, and posts nothing automatically — it only places already-written content into LinkedIn's own scheduler.

**This is a planner, not a bot.** No likes, comments, follows, or DMs are automated. The script only schedules the user's own pre-written, already-illustrated posts.

Three routes are dispatched off each WIP-LI row from its editorial relation pattern (inspecting the linked post page's `type` select only when both `illustration LI` and `post LI` are set without `article LI` or `newsletter LI`):

| illustration LI | article LI | post LI | newsletter LI | Route |
|---|---|---|---|---|
| set | empty | set (`type = carrousel`) | empty | **CAROUSEL** — Add a document (PDF) + caption from posts-DB body (multi-part illustrations) |
| set | empty | empty / non-carousel / any with newsletter | any | **ILL** — photo + IG-derived caption |
| set | set | set | any | **POST** — photo + caption from posts-DB body, with `@mention` resolution |
| empty | empty | set | empty | **CAROUSEL** — Add a document (PDF) + caption from posts-DB body |
| empty | empty | set | set | skip — newsletter is a separate manual process |
| else | | | | skip with log |

---

## Workflow

```mermaid
flowchart TD
    Mark([weekly setup in Notion:<br/>user ticks <b>Work in Progress LI</b><br/>on the editorial rows<br/>they want scheduled])
    Run[<b>run:</b><br/>python -m tools.planning.linkedin.schedule_linkedin_posts<br/>--all-wip --live]
    Classify{Classify route<br/>from relation pattern}
    SkipNL[skip<br/>newsletter rows<br/>or unmatched patterns]

    subgraph ILL ["ILL — photo + IG caption"]
        I1[Follow <b>illustration LI</b> → <b>publishIG</b> →<br/>earliest editorial row's <b>text IG</b>]
        I2[Feed → Photo → upload → ALT → Next →<br/>type caption → Schedule]
    end
    subgraph POST ["POST — photo + post body"]
        P1[Read <b>post LI</b> page body<br/>(code block) →<br/>cache to <b>textLI</b>]
        P2[Photo + ALT same as ILL,<br/>caption typed with<br/><b>@mention typeahead resolution</b>]
        P3{Caption ≤ 3000 chars?}
    end
    subgraph CAR ["CAROUSEL — PDF document"]
        C1[Read <b>post LI</b> body + title]
        C2[Fuzzy-match folder under<br/>thread/books + thread/monographic +<br/>individual illustrations with parts →<br/>locate single PDF]
        C3[Feed → Start a post → More →<br/>Add a document → upload PDF →<br/>title → Done → caption → Schedule]
        C4[Wait for background<br/>PDF upload to settle]
    end

    Verify{"Post scheduled" toast<br/>or composer closed<br/>within 45s?}
    Untick[Set <b>Work in Progress LI = false</b><br/>on the editorial row]
    Fail[Save failure screenshot to<br/>results/linkedin/]
    Done([✅ scheduled, Europe/Madrid])

    Mark --> Run --> Classify
    Classify -->|none| SkipNL
    Classify -->|ILL| I1 --> I2
    Classify -->|POST| P3 -->|yes| P1 --> P2
    P3 -->|no| Fail
    Classify -->|CAROUSEL| C1 --> C2 --> C3 --> C4
    I2 --> Verify
    P2 --> Verify
    C4 --> Verify
    Verify -->|no| Fail
    Verify -->|yes| Untick --> Done
```

---

## Setup (one-time)

```powershell
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.bootstrap_session
```

A real-Chrome window opens at LinkedIn's login page. Log in manually, then return to the terminal and press **Enter**. The session is persisted under `linkedin/chrome_user_data/` (gitignored; **separate** from your normal Chrome profile).

The bootstrap uses the same stealth flags as every other run (see `common/chrome_launch.py`) so the login Chrome looks identical to a hand-driven session — no automation infobar, `navigator.webdriver` is undefined.

---

## Daily / weekly use

```powershell
# default = dry-run, default week = next Monday
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.schedule_linkedin_posts

# explicit dry-run for a chosen week
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.schedule_linkedin_posts --week-start 2026-05-25 --dry-run

# go live for the whole week
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.schedule_linkedin_posts --week-start 2026-05-25 --live

# single-day mode (testing)
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.schedule_linkedin_posts --date 20260518 --live

# override the idempotency guard
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.schedule_linkedin_posts --date 20260518 --live --force
```

| flag | meaning |
|------|---------|
| `--week-start YYYY-MM-DD` | Monday of the target week. Default: next Monday from today. |
| `--date YYYYMMDD` (or `YYYY-MM-DD`) | Single-day mode; overrides `--week-start`. |
| `--dry-run` / `--live` | `--dry-run` walks the flow up to the Schedule dialog, screenshots, then cancels. `--live` actually schedules. Default is `--dry-run` (set via `linkedin.dry_run_default` in `config.json`). |
| `--force` | Schedule even if the editorial row's `link LI` column is already populated. |
| `--debug` | Verbose logging. |

Screenshots, success/failure artifacts, and per-row dry-run images land in `results/linkedin/`.

---

## What gets scheduled, what doesn't

A row is **in scope** when `Work in Progress LI = true` and it classifies into one of the three routes (ILL / POST / CAROUSEL — see the table at the top of this README). Rows that don't match any route — for example "article LI only" rows or rows with no relations at all — are silently skipped with a log line.

In-scope rows are scheduled in local time (Europe/Madrid) on the row's own date:

- **Mon-Fri** → 06:30 (`schedule_hour_local` / `schedule_minute_local`)
- **Sat-Sun** → 08:00 (`schedule_weekend_hour_local` / `schedule_weekend_minute_local`)

Days with nothing checked are silently skipped.

### Idempotency — running twice is safe

The script will not double-schedule. Two layers of protection:

1. The Notion query filter is `Work in Progress LI = true` — only ticked rows are even considered.
2. After a successful **live** schedule, the script writes `Work in Progress LI = false` on that editorial row, so a subsequent run no longer matches it in the filter.

In practice: run `--live` twice for the same week and the second run will report "Nothing to do" for every row that was scheduled by the first run. Failed rows keep their tick and will be retried on the next run. An `UNCONFIRMED` row (the submit could not be read after the final Schedule click) keeps its tick too, but may already be scheduled: check LinkedIn's scheduled posts before re-running.

The `link LI` column is also checked (rows where it's populated are skipped unless `--force`), but that URL is harvested by the existing notion_update pipeline only **after** LinkedIn publishes the post — so the WIP-LI untick is the primary idempotency guard at scheduling time.

---

## Notion fields used

All field names come from `config/config.json` `linkedin.editorial_columns`, `linkedin.illustration_columns`, and `linkedin.posts_columns` — never hardcoded in the script.

**Editorial DB (`ee23dec3...`):**

| role | column | type | purpose |
|------|--------|------|---------|
| `title_day` | `day` | title | Row's day in `YYYYMMDD`. |
| `wip_checkbox` | `Work in Progress LI` | checkbox | The scope marker; auto-unticked after live schedule. |
| `illustration_rel` | `illustration LI` | relation | Points to the source illustration row. Used by ILL + POST routes. |
| `article_rel` | `article LI` | relation | Presence promotes ILL → POST route. |
| `post_rel` | `post LI` | relation | Points to the posts-DB page holding the body for POST + CAROUSEL routes. |
| `newsletter_rel` | `newsletter LI` | relation | Presence disables the CAROUSEL route (newsletter rows are skipped or stay ILL). |
| `post_url` | `link LI` | url | Idempotency check; not written by this script. |
| `caption_text` | `text IG` | rich_text | Per-day IG caption — used as the ILL route's caption source (via the illustration's earliest `publishIG` row). |

**Posts DB (`960d4044...`)** — POST + CAROUSEL routes:

| role | column | type | purpose |
|------|--------|------|---------|
| (page body) | n/a | heading + `code` block sections | A sequence of heading + `code` block pairs. Only the **first `code` block on the page** is used — see "Page body convention" below. |
| `caption_li` | `textLI` | rich_text | Cache of the first-code-block text. Written through on first read (chunked into ≤2000-char segments since Notion's per-segment limit is 2000). Auto-invalidated and re-read if the cached value exceeds LI's 3000-char post limit. |
| `post_type` | `type` | select | Read on hybrid `illustration LI` + `post LI` rows (no `article LI`, no `newsletter LI`): `carrousel` routes to CAROUSEL instead of ILL. |

### Page body convention (posts DB)

A LI posts-DB page is organised as a stack of heading + `code` block pairs:

| heading | `code` block contents | scheduler picks it up? |
|---------|-----------------------|:---:|
| `text` | the canonical LI caption you want scheduled | ✅ (first `code` block) |
| `text (old)` | a previous draft kept for reference | ❌ |
| `source` | citation / podcast link / attribution | ❌ |
| `article` etc. | any other helper section | ❌ |

`tools/planning/linkedin/linkedin_posts_body.py::first_code_block_text` walks `blocks.children.list` and returns the text of the **first** `code` block it sees. Anything after that is ignored. This is why the canonical caption must live under the `text` heading at the top of the page — re-ordering the sections changes what gets scheduled.

The shared `reporting.notion.editorial.get_page_body_text` is **not** used here — it concatenates every text-bearing block on the page, which on a posts page yields `text` + `text (old)` + `source` glued together (2-3× the intended caption, easily over LI's 3000-char hard limit). The clips DB uses `get_page_body_text` because clip pages have only one `code` block; posts pages have several, so they need the first-code-block reader.

**Illustrations DB (`f700...`):**

| role | column | type | purpose |
|------|--------|------|---------|
| `image_filename` | `illustration` | title | Image filename (no extension); `.png` is appended. |
| `alt_text` | `ALT text` | rich_text | LinkedIn ALT text for the image. |
| `publish_relation` | `publishIG` | relation | All editorial rows where this illustration has been published. |
| `caption_fallback` | `text IG to copy` | formula | Only used as fallback when `publishIG` is empty (illustration never published before). |

### Why the caption goes through `publishIG`, not `text IG to copy`

The illustration's `text IG to copy` formula concatenates **every** caption ever written for that image across all reuses. For an image published 3 times this yields a multi-version, comma-joined mess. The script instead follows `publishIG` → sorts by day ascending → reads the earliest editorial row's `text IG` rich_text. That's the single canonical first-publication caption.

If an illustration has never been published before (empty `publishIG`), the script falls back to `text IG to copy` — which in that case has nothing to concatenate, so it's safe.

---

## How the browser session is hardened against bot detection

Single source of truth: `common/chrome_launch.py`. Every per-platform module (`substack/`, `linkedin/`, future `twitter/` / `threads/` / `instagram/`) imports `stealth_launch_kwargs` and `STEALTH_INIT_SCRIPT` from there. No automation tells are inlined elsewhere.

What it does:

- **Real Chrome** (`channel="chrome"`), not bundled Chromium. Chromium is fingerprinted instantly by reCAPTCHA / LinkedIn-style anti-bot.
- **Persistent profile** under `linkedin/chrome_user_data/` (separate from your real Chrome). Login cookies survive across runs.
- **`ignore_default_args`**: strips `--enable-automation` (kills the "Chrome is being controlled by automated test software" yellow infobar), `--enable-blink-features=IdleDetection` (another fingerprintable tell), and `--no-sandbox` (kills its own complaint banner).
- **`--disable-blink-features=AutomationControlled`**: lower-level handling of `navigator.webdriver`.
- **`STEALTH_INIT_SCRIPT` via `add_init_script`**: belt-and-braces — explicitly redefines `navigator.webdriver` to `undefined` before any page script runs.
- **`--disable-features=Translate`, `--no-default-browser-check`, `--no-first-run`**: removes the other ambient popups that look like an unattended Chrome.

---

## Files in this package

| file | what it does |
|------|--------------|
| `bootstrap_session.py` | One-time interactive login. Opens real Chrome at LinkedIn's sign-in page; after you log in, pressing Enter saves the session to the persistent profile. |
| `linkedin_session.py` | `LinkedInSession` context manager: launches the persistent-profile real-Chrome session and exposes `page` + a `screenshot_failure()` helper. |
| `linkedin_composer.py` | Shared composer helpers (`fill_caption_with_mentions`, the dialog locators and `finalize_schedule` — the Confirm → final Schedule → confirmed tail) used by photo + post + carousel + video flows. Lives here (not in `videos/`) because it's an LI-composer concern, not video-only. |
| `linkedin_upload_wait.py` | `wait_for_upload_complete`: holds the browser open while LinkedIn's background video or PDF upload finishes, after `finalize_schedule` confirms the post. |
| `linkedin_schedule_picker.py` | `set_schedule_datetime`: the Schedule dialog's date field and 15-minute time-slot menu, verified against LinkedIn's "Posting at …" summary line. Split out of `linkedin_composer.py`; used by every route between `open_schedule_dialog` and `finalize_schedule`. |
| `linkedin_posts_body.py` | Loads the LI long caption off a posts-DB page (preferring the `textLI` cache, falling back to the page body, write-through chunked into ≤2000-char rich_text segments). Also pre-flights LI's 3000-char post limit. |
| `linkedin_carousel_pdf.py` | Locates and checks the carousel PDF. `load_pdf_pages` reads it whole and counts its pages before upload. The fuzzy folder matcher normalizes common post/folder prefixes (`LI -`, `book thread -`, `monographic thread -`, `book -`) and maps a post title to a PDF under `thread/books`, `thread/monographic`, and `thread/individual illustrations with parts` via `SequenceMatcher`. `fuzzy_min_ratio` (0.6) is a hard floor — below it `locate_pdf` raises `FileNotFoundError` naming the top candidates so an unrelated PDF is never uploaded. |
| `linkedin_document_pages.py` | After the document is attached, reads the composer card's `• N pages` and refuses the carousel unless it equals the local PDF's count. |
| `schedule_linkedin_posts.py` | The scheduler. Queries Notion, classifies each row into ILL / POST / CAROUSEL, drives the appropriate UI, writes back the WIP-LI untick. |
| `chrome_user_data/` | (auto-created, gitignored) The dedicated Chrome profile. |
| `README.md` | This file. |

Cross-module dependencies:

- `tools/reporting/notion/editorial.py` — shared Notion helper (`query_rows_by_filter`, `get_field`, `set_field`, `retrieve_page`, `get_page_body_text` — the last includes `code` blocks).
- `common/chrome_launch.py` — shared stealth launch flags.
- `common/logger_config.py` — shared logger setup.
- `tools/planning/videos/videos_linkedin.py` — imports its schedule-dialog helpers and `finalize_schedule` from `linkedin_composer` and `set_schedule_datetime` from `linkedin_schedule_picker`; no dependency on `schedule_linkedin_posts` in either direction.

---

## Selectors used in the LinkedIn UI

LinkedIn's class names are obfuscated (`_6e37ba57`, `_876da3c4`, …) and rotate — never anchor on classes. These role/text-based selectors are the validated ones; full details in the `reference_linkedin_composer_selectors` memory entry.

> **Locale-aware:** every user-facing label below is defined as an EN | ES regex union in [`linkedin_labels.py`](linkedin_labels.py) — the three feed share-box affordances by VISIBLE TEXT (`PHOTO_TEXT_RE`, `VIDEO_TEXT_RE`, `START_POST_TEXT_RE` — see the share-box note below), and the dialog buttons by ACCESSIBLE NAME (`ALT_TEXT_BTN_RE`, `ADD_BTN_RE`, `EXPAND_CONTENT_TYPES_RE`, `DOCUMENT_BTN_RE`, `CHOOSE_FILE_BTN_RE`, `DONE_BTN_RE`, `CONFIRM_BTN_RE`, `FINAL_SCHEDULE_BTN_RE`, `DISCARD_BTN_RE`), plus the date / time candidate helpers. That file also owns the structural anchors that carry no copy at all — `DIALOG_SEL`, `SCHEDULE_CLOCK_SEL`, and the Schedule dialog's `data-testid` selectors. When LinkedIn ships a new wording or adds a third language, extend the union in that file — do **not** re-inline a `re.compile` at the call site. The English example shown below is the EN branch only.
>
> **The modal is a native `<dialog>`, so `[role="dialog"]` alone is not enough.** LinkedIn's 2026 composer rebuild replaced `<div role="dialog">` with a native `<dialog open>` that carries **no `role` attribute** (it has the *implicit* ARIA role, which CSS attribute selectors do not see). Every helper therefore scopes through `dialog_locator(page)` → `DIALOG_SEL` = `[role="dialog"], dialog[open]`, which matches both shapes. `DIALOG_SEL` is a comma-separated selector *list*: never interpolate it into a bigger selector (`f'{DIALOG_SEL} button'` parses as `[role="dialog"]` OR `dialog[open] button` and silently matches the hidden `vjs-modal-dialog` leftovers in the feed) — chain off the locator instead.
>
> **Share-box affordances are matched by visible text, not by role.** LinkedIn's redesigned feed share box mounts `Photo` / `Video` / `Start a post` as role-less `<a tabindex=0 onclick>` wrappers (the label is a child `<p>Photo</p>`); they have no `role="button"` and no aria-label once the feed hydrates. A live DOM probe confirmed `get_by_role("button", name=…)` returns **0** matches post-hydration while `get_by_text(PHOTO_TEXT_RE)` returns exactly **1**. All three go through `linkedin_composer.click_feed_entry(page, text_re, label)`, which `get_by_text`-matches the visible `<p>` (the click bubbles up to the `<a onclick>`) and re-resolves on each attempt to ride out the cold-start + rehydration race.

| step | selector |
|------|----------|
| Open post + file picker (ILL / POST) | `open_feed_file_chooser(page, PHOTO_TEXT_RE, "Photo")` → `click_feed_entry` on `page.get_by_text(PHOTO_TEXT_RE)` with the file chooser firing as its landed check. The hydrated affordance is a role-less element with a `<p>Photo</p>` label, so it is matched by whole-string visible text (`^\s*(?:photo\|foto)\s*$`) to hit `Photo` / `Foto` without colliding with feed posts that merely mention "photo"; the click bubbles to the handler. A click with no chooser is re-clicked |
| Upload image | `FileChooser.set_files` on the chooser the Photo click opened |
| Open ALT dialog | `dialog_locator(page) >> get_by_role("button", name=ALT_TEXT_BTN_RE)` |
| ALT textarea | `dialog_locator(page) >> textarea[placeholder*="describe this image" i], textarea[placeholder*="imagen" i], textarea` (first hit wins) |
| Close ALT dialog (Add) | `dialog_locator(page) >> get_by_role("button", name=ADD_BTN_RE).last` — the ALT panel replaces the editor body in the same `<dialog>`, so its `Add` is the only `^add$` match while it's open |
| ALT commit survived? | `_alt_commit_crashed`: polls for the editor's `Next` (fine) vs the crash screen's `get_by_role("button", name=TRY_AGAIN_RE)` (LinkedIn crashed) — see the ALT gotcha below |
| Editor → composer (Next) | `dialog_locator(page) >> button:has-text("Next"), button:has-text("Siguiente")` |
| Caption editor | `div[role="textbox"][contenteditable="true"]` (then `page.keyboard.type(...)`) |
| Open Schedule dialog | `linkedin_composer.schedule_clock(page)` — the clock is an `<a aria-haspopup="dialog">` whose accessible name is the live counter `Scheduled (N)`. It is looked up by accessible-name prefix (`SCHEDULE_CLOCK_NAME_RE`, as a link, then as a button), then by the icon it wraps matched by id *prefix* (`svg[id^="clock"]` in `SCHEDULE_CLOCK_SEL` — the id has been both `clock-medium` and `clock-outline-medium`) |
| Set date | `fill()` `input[data-testid="date-picker-input"]` with each `schedule_date_candidates(target)` rendering (`M/D/YYYY`, `D/M/YYYY`, `DD/MM/YYYY`, ISO) until LinkedIn's own summary line confirms it. Locale decides the accepted order and LinkedIn exposes it nowhere, so correctness comes from the verification, not the guess |
| Set time | Click `input[data-testid="time-picker-input"]` → `[data-testid="time-picker-menu"]` (96 fifteen-minute slots) → poll for the entry matching `time_picker_candidates(hour, minute)` (EN `6:30 AM` / ES 24h `06:30` / ES 12h `6:30 a. m.`), reopening the menu once if it never renders → click → require the input's `data-time-picker-value` (minutes since midnight, 6:30 AM → `390`) to equal the target, then the summary line to show the time |
| Verify date+time | `[id^="schedulePostDateTimeLabel"]` renders `Posting at Tue, Jul 28, 6:30 AM` **only when both fields parse** — the authoritative oracle. `_summary_matches` additionally requires the target day number and an EN/ES month token, which is what disambiguates a date like 8/7 that parses under both orderings. Polled, not slept |
| Schedule dialog → composer | `dialog_locator(page) >> get_by_role("button", name=CONFIRM_BTN_RE)` (`Confirm` post-rebuild, `Next` before it). Stays `disabled` until both fields parse |
| Final Schedule button | `dialog_locator(page) >> get_by_role("button", name=FINAL_SCHEDULE_BTN_RE)` — the composer's primary flips `Post` → `Schedule` once a schedule is attached. Anchored on `^schedule$` / `^programar$` so it never matches the dialog's `Schedule post` tab |
| Success signal | Either LinkedIn's own `Post scheduled` toast (`POST_SCHEDULED_TOAST_RE`) appears, or the composer dialog count drops below its pre-click baseline — whichever comes first, within 45 s (`SCHEDULE_CONFIRM_TIMEOUT_MS`). The toast is the authoritative one; the composer disappearing is circumstantial and on a slow row is not observable inside any sane budget. See the confirmation note below |

**CAROUSEL-only — Add a document flow:**

| step | selector |
|------|----------|
| Open empty composer (no Photo) | `click_feed_entry(page, START_POST_TEXT_RE, "Start a post", landed=…)` → `page.get_by_text(START_POST_TEXT_RE)` (EN `start a post` / `create a post` / ES `empieza una publicación` / `crea una publicación`), also role-less after hydration. Landed means the full composer's `Expand content types` toggle is visible in the dialog |
| Expand secondary actions | `dialog_locator(page) >> get_by_role("button", name=EXPAND_CONTENT_TYPES_RE)` — the `+` toggle, named `Expand content types` post-rebuild and `More` before it |
| Open Share-a-document dialog | `dialog_locator(page) >> get_by_label(DOCUMENT_BTN_RE)` — deliberately **not** `get_by_role("button")`: the rebuilt affordance is an `<a aria-label="Document">`, a *link* |
| Check the local PDF | `linkedin_carousel_pdf.load_pdf_pages` reads the file whole (which downloads an online-only cloud placeholder), and refuses a short read, a placeholder still online-only, a file without its `%%EOF` marker, or 0 pages; it keeps the bytes and the pypdf page count |
| Push PDF | `page.expect_file_chooser()` + click `CHOOSE_FILE_BTN_RE`, then `FileChooser.set_files` with the checked bytes as a buffer, not the path; never the first `input[type="file"]` on the page, which can be a stray one |
| Fill document title | `dialog_locator(page) >> get_by_label(/document title/i)` (the input has only a generated id and a bound `<label>`), then placeholder / name / text-input fallbacks. Polls for up to 30 s — the dialog mounts before the PDF preview renders |
| Wait until Done is clickable | The Done control carries `aria-disabled="true"` until the PDF is processed **and** a title is present, so this runs *after* the title is filled — polling it first deadlocks. Logs the observed state every 15 polls |
| Close document dialog (Done) | `dialog_locator(page) >> DONE_CTRL_SEL` — matched by **visible text**, as `<a>` or `<button>`, `:visible`-filtered |
| Confirm LinkedIn's page count | `linkedin_document_pages.assert_document_page_count` reads `<title> • N pages` (`DOCUMENT_PAGES_RE`) off the composer's document card; a count that differs from the local one, or none within 15 s, fails the row before the Schedule dialog opens |
| Background upload settle | `planning.linkedin.linkedin_upload_wait.wait_for_upload_complete` — explicit signal fast path + 60s fallback (same as videos) |

---

## Gotchas (learned the hard way)

- **Don't press `Escape`** inside the composer or its sub-dialogs. It bubbles up to the composer and triggers a "Save this post as a draft?" prompt that then blocks every following click. Use direct element interactions (calendar click, typeahead click) instead.
- **LinkedIn's photo editor crashes committing ALT text, so ALT is best-effort.** Clicking the ALT panel's `Add` throws `TypeError: x.create is not a function` inside LinkedIn's own bundle and the whole app unmounts to a full-page "Something went wrong / Try again" screen. It is not selector drift: a live probe reproduced it with `fill()` and real keystrokes, 14 and 140 characters, mouse and focus+Enter, and via the composer's `Edit` → ALT path. `_set_alt_text` now detects the crash screen and raises `AltTextCrashError`, and `schedule_one_illustration_row` re-drives the row once from a fresh feed without ALT text. The row still schedules, and its status ends in `(ALT text dropped: LinkedIn's ALT editor crashed)` so the summary shows it. Once LinkedIn fixes the bug, ALT text sticks again with no code change.
- **`get_by_role("button", name="Schedule")` is dangerous without an anchored regex** — `^schedule$` keeps it off the Schedule dialog's own `Schedule post` tab.
- **The time picker only takes a click, never a typed value.** `fill()` and per-key typing both leave a string the field re-formats and then rejects (`6:30 AM` → `6:30AM`, summary blank, `Confirm` disabled) — even for the exact format it renders by default. Open `[data-testid="time-picker-menu"]` and click the slot.
- **The time menu can open holding the previous date's slots.** With today's date it lists only the slots after now (an evening run sees `7:45 PM` … `11:45 PM`); a future date gets all 96, from `12:00 AM`. The menu is not virtualized and its labels use plain spaces, but opened right after the date changes it can render the stale today list first and refresh a moment later. A one-shot `count()` on that first render failed a 6:30 AM post twice while other days scheduled fine. `_set_schedule_time` polls for the slot, reopens the menu once (by focusing the date field, since `Escape` would close the whole dialog), and its failure message lists the labels the menu actually showed.
- **Never treat a written input value as proof the field took.** Both Schedule inputs happily keep an unparsed string; the only trustworthy signal is `[id^="schedulePostDateTimeLabel"]` rendering `Posting at …`, and `Confirm` un-disabling. It also renders **asynchronously** — a fixed `wait_for_timeout(700)` after the fill passed five rows in a row and then failed on a date LinkedIn was in fact accepting. Poll it (`_wait_for_summary_match`), don't sleep on it.
- **`get_attribute("disabled")` returns `""` for `<button disabled>` — which is falsy.** So `if not disabled:` reports every disabled button as ready. This silently turned the carousel's "wait for PDF processing" into a no-op, handing a still-mounting dialog to the next step. Test presence (`is not None`) via `linkedin_composer.button_is_enabled`.
- **The Share-a-document `Done` button gates on the title, not just the upload.** It stays disabled until a non-empty title is typed, so any "wait for Done, then fill the title" ordering deadlocks until the timeout. Fill the title first, then wait for `Done`.

- **`Done` is a role-less `<a>`, not a button.** LinkedIn renders it as `<a aria-disabled="false">` wrapping nested `<span>`s — no `role`, no `href`, no `aria-label`. An `<a>` without `href` or `role` has **no implicit ARIA button role**, so `get_by_role("button", …)` cannot match it at all; it silently found nothing for 177 consecutive polls while the dialog sat plainly ready on screen, and the wait reported "PDF processing did not finish". Same pattern as the feed share-box's role-less `<a>` wrappers below. Match it by visible text via `DONE_CTRL_SEL`. **Keep the `:visible` filter** — the only element in the document whose text is exactly `Done` is video.js's *hidden* caption-settings button (`button.vjs-done-button` inside `div.vjs-modal-dialog.vjs-hidden[role="dialog"]`), which `DIALOG_SEL` matches; `get_by_role` used to exclude it for free by skipping hidden nodes, a text anchor does not.

- **A published document post reads "0 pages" even when every page is there.** The feed and activity cards show `<title> • 0 pages`, and the viewer's buttons read `Page 1 of 0` … `Page N of 0`, on document posts whose N pages all render, old ones included. That total is not evidence of a broken upload: count the viewer's `Page N of` buttons instead. The page-count check trusts only the composer's card, which shows the real count before Schedule.
- **When a wait times out, make it say what it saw.** `_wait_for_pdf_upload` logs the Done control's observed state every 15 polls and folds it into the raised error. `present=0` means the selector matched nothing (drift); `present=1 aria-disabled='true'` means it matched and is genuinely still processing. That one distinction separates a genuine selector-drift failure from a suspected slow-LinkedIn transient — the failure screenshot alone is actively misleading, showing a dialog that looks completely ready.
- **There is no standalone URL for the scheduled-posts list.** Every `/scheduled-posts/`-style URL 404s. The list is a modal sheet reachable only via the post composer's Schedule dialog → "View all scheduled posts" → Discard the in-progress draft.
- **Carousel "Next" buttons on the feed** behind the modal have `aria-label="Next"` but empty visible text. Scope through `dialog_locator(page)` and match on visible text (`button:has-text("Next"), button:has-text("Siguiente")`) so they don't win the `.first` race.
- **Don't trust a fixed `wait_for_timeout` + screenshot as success confirmation.** The composer briefly stays open while LinkedIn renders the schedule, then unmounts. Wait for an actual confirmation signal — see the next bullet for which.
- **The composer closing is not a reliable confirmation on its own, and 20 s was not enough.** The first real `--live` run reported 2 of 7 rows as failures that had actually been scheduled: their `-live-FAIL.png` screenshots are indistinguishable from the successful rows' `-live-after.png` — composer gone, feed restored, LinkedIn's `Post scheduled` toast on screen. The old wait compared the composer count against a pre-click baseline for 20 s and asserted `post likely NOT scheduled` on timeout, which it had no way to observe. Because the caller only unticks **Work in Progress LI** on success, both rows stayed queued and the next run would have scheduled them a second time. The wait now lives in `linkedin_composer.wait_for_schedule_confirmation` (one copy, shared by the photo and video drivers, because the two must agree on what "scheduled" means), runs to 45 s, and accepts LinkedIn's own toast as the authoritative signal. It also **refuses to infer success from a zero baseline** — if the composer wasn't matched before the click, "the count dropped" can never be true and "the count is zero" was already true, so only the toast can confirm that row. Reporting success without positive evidence is how a genuinely missing post would get silently unticked and dropped.
- **The composer re-mounts late after the Schedule dialog's Confirm.** Confirm closes the Schedule dialog and LinkedIn re-renders the composer from scratch; for a video a live probe measured ~2.1 s, longer than the 1.5 s the callers sleep. A snapshot taken in that gap matched zero composers, which silently turned the row into toast-only — and a video's toast often lands after the 45 s wait, so a scheduled post was reported FAIL and left queued for a duplicate. `schedule_pre_state` now polls up to 10 s (`COMPOSER_REMOUNT_TIMEOUT_MS`) for the composer before snapshotting, logging how long the re-mount took; if it never comes back the zero-baseline rule above still applies.
- **A leftover toast can confirm the wrong row.** All rows share one browser session, so the previous row's `Post scheduled` toast may still be on screen when the next row clicks Schedule. `schedule_pre_state` snapshots whether a toast is *already* visible immediately before the click, and the waiter ignores the toast signal for that row when it is — falling back to the composer signal rather than trusting a stale confirmation.
- **LinkedIn's account-level UI language wins over `Accept-Language`.** If the connected LI account is set to Spanish (Settings → Account preferences → Site Preferences → Language), every page renders in Spanish no matter what `locale="en-US"` and `--lang=en-US` are doing at the Chrome layer — even mid-session LI can flip back after an action. The selectors in [`linkedin_labels.py`](linkedin_labels.py) cover both languages; if you see a brand-new Spanish wording that doesn't match, extend the alternation there, not at the call site.
- **The Schedule dialog's calendar and time popovers render in floating-ui portals, outside the `<dialog>` subtree.** Dumping the dialog's `outerHTML` shows only an `aria-owns` stub where the popover content should be. The driver avoids them entirely — it types the date and clicks the time menu page-wide — but any future work against those popovers must query document-wide, not through `dialog_locator(page)`. (The pre-rebuild artdeco calendar had the same property for a different reason.)
- **The feed share box is matched by visible text, and the first action of a fresh session needs a retry budget.** LinkedIn redirects `/feed/` → `/` for logged-in users and renders the share box client-side; the cold-start race can time a plain `.click()` out. The share box also mounts `Photo` / `Video` / `Start a post` as role-less `<a tabindex=0 onclick>` wrappers (label in a child `<p>`) — `get_by_role("button", name=…)` returns **0** matches post-hydration, and because the pre-hydration placeholder briefly *is* a `<div role="button">`, a role-based selector would catch it, see it swapped out, and spin on Playwright's "element was detached from the DOM, retrying" loop for the full 30 s. The fix: every feed-entry call site (`_click_add_photo`, `_click_start_a_post`, `_click_video_button`) goes through `linkedin_composer.click_feed_entry(page, text_re, label)`, which `get_by_text`-matches the visible label (the click bubbles to the `<a onclick>`) and re-resolves on each attempt with a short per-attempt timeout (`FEED_ENTRY_ATTEMPT_TIMEOUT_MS`, 6 s), looping until the overall budget (`FEED_ENTRY_CLICK_TIMEOUT_MS`, 30 s). A miss fails fast and the next attempt clicks against the settled DOM; a warm share box still returns on the first attempt in ~1 s.
- **A feed-entry click can succeed and still do nothing, and leave debris that looks like success.** Every feed load logs a React hydration-mismatch error and the share box re-renders client-side, so a click delivered right after navigation passes every Playwright actionability check and is silently swallowed: no editor, no composer. The swallowed click still leaves traces: a file input that attaches and is dropped, and a composer caption editor inside an open but never-rendered `<dialog>` with no toolbar. So `click_feed_entry` takes a `landed` check that tests the click's real effect, never mere attachment, polls it after each click, and re-clicks when it fails; a re-click lands once the feed has hydrated. `Photo` and `Video` go through `open_feed_file_chooser`, whose landed check is the file chooser firing. One `filechooser` listener spans every attempt, so a late chooser is still caught and no native OS dialog renders, and the file goes in through `FileChooser.set_files`. `Start a post` counts as landed once `Expand content types` is visible in the dialog. Before re-clicking, `click_feed_entry` checks `landed` once more and accepts an effect that arrived late: a re-click would hit the editor's modal, which now covers the share box, and burn the whole budget on intercepted clicks.

---

## Deleting / inspecting a scheduled post (manual recipe)

From a logged-in LinkedIn tab:

1. Click **Photo** in the feed share-box, upload anything (a placeholder image).
2. Click **Next** → type any text.
3. Click the **clock** icon (Schedule post) at the bottom of the composer.
4. In the Schedule dialog, click the **Scheduled (N)** tab at the top (this replaced the old "View all scheduled posts" link in the 2026 rebuild).
5. LinkedIn asks "Save this post as a draft?" — click **Discard**.
6. The Scheduled posts sheet opens. Each row has a `...` (actions menu) on the right → Delete post → confirm.

---

## Reading post body text from Notion (the code-block trick)

LinkedIn's long-form captions don't fit into a Notion `rich_text` *property* — they're multi-paragraph, contain emoji, blank lines, and trailing URLs that must survive verbatim. The convention used across this repo's clips and (upcoming) posts databases is:

**The full caption lives inside the Notion page body as a single block of type `code` (language = "plain text").**

Why a code block and not a paragraph?

- Notion's paragraph renderer collapses consecutive whitespace and treats blank lines inconsistently.
- A code block preserves whitespace, emoji, and line breaks **exactly** as typed.
- The block's `rich_text` array always has one segment whose `plain_text` is the entire caption — no concatenation, no transforms.

### How to read it via the Notion API

`reporting.notion.editorial.get_page_body_text(notion, page_id) -> str` walks `blocks.children.list` with pagination and joins the `rich_text` of every block type that exposes one. The relevant set is:

```python
text_block_types = {
    "paragraph", "heading_1", "heading_2", "heading_3",
    "quote", "callout",
    "bulleted_list_item", "numbered_list_item", "to_do", "toggle",
    "code",   # <-- critical for clip / post body captions
}
```

If you forget `code`, the API call comes back with `0 chars` and looks like a Notion API limitation — it isn't. The body text is there; you just filtered it out.

### Caching pattern (clip page → `TextLI` property, posts page → `textLI` property)

The videos orchestrator and the LI posts/carousel routes both read body content on every row resolution. To avoid the per-run cost and to make the caption directly visible in the Notion DB UI, the resolved text is also written into a dedicated `TextLI` (clips DB) / `textLI` (posts DB) rich_text *property*. Logic:

1. Read the cache property — if non-empty and ≤ LI's 3000-char limit, use it (cache hit).
2. Otherwise read the source text and use that.
3. If the source was non-empty, write it back into the cache property so the next read is free.

The two packages use different source readers:
- **Clips DB** (videos): `get_page_body_text` — concatenates every text-bearing block (the clip page has only one `code` block).
- **Posts DB** (LI POST / CAROUSEL): `first_code_block_text` — returns only the first `code` block (the posts page has several; see "Page body convention" above).

The posts DB caption can run close to LI's 3000-char limit, above Notion's 2000-char-per-rich_text-segment limit. `tools/planning/linkedin/linkedin_posts_body.py::_write_rich_text_multi_segment` chunks the body on newline boundaries when possible, then writes a multi-segment payload directly via `notion.pages.update` (bypassing the shared `set_field` which would build a single oversized segment).

**Stale-cache invalidation:** if the cached `textLI` value is over LI's 3000-char limit, it's treated as stale (only an earlier reader that didn't apply the first-code-block rule could have written it). The scheduler logs `🧹 Stale textLI cache ... — invalidating and re-reading body.`, re-reads the first `code` block, and overwrites the cache. No manual cache-clear required.

### Pre-flight: LinkedIn's 3000-char post limit

LinkedIn enforces a hard limit of **3000 characters** for a regular post's text body. The composer disables the final Schedule button when the typed text exceeds this — you'd otherwise discover the failure only after the scheduler has typed thousands of characters into a doomed composer.

`assert_caption_within_linkedin_limit(payload)` runs as the first action of the POST / CAROUSEL routes (after `load_post_payload`) and fails the row with a clear message before opening the LI UI. Resolution: trim the first `code` block in the Notion posts DB; the stale-cache invalidator handles the rest on the next run.

---

## Resolving @mentions in the composer

LinkedIn renders an `@Name` mention as a blue, clickable link to the person's profile. You can't get this by typing the literal `@Hannah Wilson` into the composer — it stays as plain text. You have to drive LinkedIn's mention typeahead: type `@`, type the name letter-by-letter slowly enough for the dropdown to populate (~80ms per char), then click the matching suggestion before continuing.

### Implementation (`tools/planning/linkedin/linkedin_composer.py::fill_caption_with_mentions`)

1. Scan the caption with a Unicode-aware regex: `r"@([^\W\d_]+(?:[ \t]+[^\W\d_]+)*)"`. The letter class `[^\W\d_]` matches **any** Unicode letter, so accented names — `@Mercè Brey`, `@Begoña Núñez` — are captured whole. (The earlier ASCII-only `[A-Z][a-zA-Z]*` stopped at the first accented character, capturing only `Merc` and dumping the tail `è Brey` into the composer as stale literal text beside the resolved chip.) The inter-token separator is **horizontal** whitespace `[ \t]+`, not `\s+`: since `\s` also matches newlines, the old form let a capitalized word after a blank line continue the name (`@Andre Muller\n\nThanks` → `Andre Muller\n\nThanks`, typed verbatim into the composer and mis-resolved). Restricting to `[ \t]` keeps a name on one line, so `@Mercè Brey\n\nGreat book` resolves the chip `Mercè Brey` and leaves `\n\nGreat book` as literal text. Because stdlib `re` has no Unicode-uppercase class, the regex matches a greedy run of letter tokens of any case and `_leading_capitalized_run` then trims it to the leading run of *capitalized* tokens — so a lowercase-initial `@` (an email's `@gmail`) is skipped, and `Thanks @John for help` resolves `John`, not `John for help`. Periods/apostrophes/hyphens inside names (`@O'Connor`, `@Jean-Paul`) are still NOT supported — extend the token class if needed.
2. For each match:
   - Type the literal text up to the `@`.
   - Type `@` with a 20ms delay.
   - Type the name with **80ms per character** (LinkedIn's typeahead is async — too fast and the dropdown never appears).
   - Wait for the dropdown via `_click_mention_suggestion(page, name)`, which polls these selector candidates in order:
     ```
     div.mentions-typeahead-content [role="option"]
     div[data-test-id="mentions-typeahead"] [role="option"]
     [aria-label*="mention" i] [role="option"]
     .artdeco-typeahead__results-list li
     [role="listbox"] [role="option"]
     ```
   - Click the first option whose visible text contains the typed name (case-insensitive). If no option in the top 6 matches, click the top-ranked. If no dropdown appears within 6s, log a warning and leave `@<name>` as literal text — **don't fail the row**.
3. Type the tail.

### Verification

Watch the LinkedIn Scheduled posts sheet after a LIVE run. A resolved mention appears in **blue** with a profile link; an unresolved mention shows as black `@Name` text. If you see unresolved mentions in production, either (a) LinkedIn rolled out a new typeahead class, or (b) the network was slow and the 6s wait timed out. The first fix is to add the new selector; the second is to bump the timeout in `_click_mention_suggestion`.

### Quirk: mention chip eats the following space

Committing a mention chip (clicking the typeahead suggestion) **absorbs the immediately-following keystroke when that keystroke is a SPACE**. The visible symptom is "@FirstName LastName" fused with the next word into a single blue chip: `Michelle Kemptonsays`, `Mireia Mujika Irustapodcast`.

`fill_caption_with_mentions` compensates: after a successful chip click it peeks at the next source character and, when it's whitespace (space/tab) or alphanumeric, types one space and advances past the source whitespace if any. Newlines and punctuation pass through untouched — observed against:

| source char after `@Name` | what the user sees in LI before fix | what `fill_caption_with_mentions` does now |
|---|---|---|
| `" "` (space) | `Kemptonsays` (space eaten, fused) | injects a space, advances past the source space |
| alphanumeric (defensive — source missed a space) | `Kemptonsays` | injects a space |
| `"\n"` (newline) | `Wilson\n\nShe shared` (works correctly) | no compensation needed |
| punctuation (`.`, `,`, …) | unverified — assume no fusion | no compensation (avoids `Name .`) |

This applies to the videos LI flow as well, since both flows use the same `fill_caption_with_mentions` in `tools/planning/linkedin/linkedin_composer.py`. Video captions historically had newline-after-mention which is why this bug was invisible there; with the fix in place, a future video caption with a word right after the mention will render correctly.

---

## Waiting for the post-Schedule upload-complete signal

When you click the final Schedule button, LinkedIn **closes the composer immediately** but background media uploads (video uploads for the videos package, document/PDF uploads for the CAROUSEL route) keep running. If your Playwright context tears down before the upload finishes, the scheduled post is created with **no media** and clicking through to it in the Scheduled posts sheet shows *"Something went wrong, please try reloading the page"*. This is invisible to the caller — the `_wait_composer_clears` check passes, the driver returns `LIVE`, and you discover the failure only when you look at LinkedIn the next morning.

### Implementation (`tools/planning/linkedin/linkedin_upload_wait.py::wait_for_upload_complete`)

Order of attempts:

1. **Fast path** — if any of these texts is already visible, return immediately: `upload complete`, `video uploaded`, `successfully scheduled`, `post scheduled`, `your post will be published`.
2. **In-progress poll** — hunt for any of these in-progress indicators:
   ```
   div[aria-label*="upload" i]:not([aria-label*="complete" i])
   div[role="status"]:has-text("Uploading")
   div[role="alert"]:has-text("upload" i)
   div:has-text("don't close")
   div:has-text("Don't close")
   div:has-text("Do not close")
   div:has-text("video is uploading")
   div:has-text("Uploading your video")
   div.global-alert
   [data-test-global-alert-id]
   ```
   If at least one appears, poll until they all disappear (cap 7 minutes), then add a 3-second safety buffer.
3. **Fallback** — if no indicator ever appears (LinkedIn may have already finished or use a selector not on the list), hold the browser open for a fixed **60 seconds** before tearing down.

### Why two layers

Real LinkedIn behavior varies per rollout and per browser instance. Sometimes the toast shows for 30+ seconds; sometimes it never appears at all (small video on a fast uplink). Implementing only the explicit-signal path causes silent failures when the toast is missing; implementing only the fixed hold wastes time on small files. The two-layer approach handles both.

### Diagnosing a future failure

If a row that the driver reported `LI:LIVE` ends up with "Something went wrong" in the Scheduled posts sheet:

1. Open LinkedIn manually, click Photo → upload a small video → Schedule → watch the bottom-left corner.
2. Inspect the upload-progress toast / banner with DevTools. The class names will be obfuscated but `role`, `aria-label`, and the inner text should be stable enough to selectorize.
3. Add the new selector to `_UPLOAD_IN_PROGRESS_SELECTORS` and/or the success text to `_UPLOAD_COMPLETE_TEXT_RE` in `tools/planning/videos/videos_linkedin.py`.
4. If the toast genuinely doesn't show on your account, bump the 60-second fallback to 90/120 seconds.

---

## Replication template for other platforms

`linkedin/`, `twitter/`, `threads/`, `instagram/` and `substack/` already
exist and follow this shape:

```
<platform>/
├── __init__.py
├── README.md
├── bootstrap_session.py     — thin shim over planning._bootstrap.run_bootstrap
├── <platform>_session.py    — subclasses planning._session_base.PlatformSession
├── <platform>_labels.py     — centralised accessible-name label registry
├── schedule_<platform>_posts.py
└── chrome_user_data/        (gitignored)
```

A new platform must:

- Subclass `planning._session_base.PlatformSession` for the session lifecycle
  (persistent-context, stealth launch args, the real-profile safety guard) —
  never re-inline any of that in the platform module.
- Add a `bootstrap_session.py` that calls `planning._bootstrap.run_bootstrap`
  (mirror the existing platforms' shims).
- Add a `<platform>_labels.py` centralising accessible-name selectors as
  compiled regexes (mirror `linkedin_labels.py` / `twitter_labels.py`); keep
  DOM-structure selectors (`data-testid`, `role="dialog"`, CSS/`text=`
  engine selectors) inline in the driver.
- Use `notion/editorial.py` for all Notion access.
- Add a `<platform>` block to `config/config.json` with the platform-specific URLs and `editorial_columns` + `illustration_columns` role maps (the relevant `Work in Progress <XX>` checkbox, `link <XX>` URL, etc.).
- Add `<platform>/chrome_user_data/` to `.gitignore`.

The IG-first caption rule applies across the board: LinkedIn, Twitter, Threads and Instagram all reuse the canonical first-publication caption read via `publishIG`. Adjust per-platform only what differs (filter field, schedule UI flow).
