# `tools/planning/videos/` — weekly cross-platform video orchestrator

Schedules **one weekly video clip** across LinkedIn, Instagram, Twitter, and
Threads at **19:00 Europe/Madrid** on the editorial row's date. Substack is
posted by the **daily Substack pipeline** on the video day (no native
scheduler) via a branch added to `tools/planning/substack/daily_pipeline.py`.

## Pipeline

```mermaid
flowchart TD
    A[editorial DB row<br/>Work in Progress Video ✓] -->|first populated| B[clip relation]
    B --> C[clip page<br/>clipPC + filePC + Text + body]
    C --> D[load_clip_payload<br/>video=mp4,<br/>caption_short, caption_long]
    D --> E1[LI driver<br/>page body = caption]
    D --> E2[IG driver<br/>Text = caption]
    D --> E3[TW driver<br/>Text = caption]
    D --> E4[TH driver<br/>Text = caption]
    D -.-> E5[SB daily pipeline<br/>video branch, Text = caption]
    E1 --> F{all 4 LIVE<br/>AND link SB v set?}
    E2 --> F
    E3 --> F
    E4 --> F
    E5 -.->|writes link SB v| F
    F -->|yes| G[untick Work in Progress Video]
    F -->|no| H[leave checked,<br/>idempotent re-run]
```

## CLI

| Command | Effect |
|---|---|
| `python -m tools.planning.videos.schedule_videos_posts --all-wip --dry-run --debug` | Smoke test: walk each platform up to the schedule step, save screenshots under `results/videos/`, do NOT submit. |
| `python -m tools.planning.videos.schedule_videos_posts --all-wip --live` | Schedule on every WIP-Video row across LI / IG / TW / TH. |
| `python -m tools.planning.videos.schedule_videos_posts --date 20260512 --live` | Single-day mode (only that row's video). |
| `python -m tools.planning.videos.schedule_videos_posts --all-wip --live --skip-li --skip-th` | Schedule only the platforms not flagged with `--skip-*`. |
| `python -m tools.planning.videos.schedule_videos_posts --all-wip --live --force` | Schedule even if already marked scheduled (`link <P>(v)` populated, or a tag-along ledger entry). |
| `python -m tools.planning.substack.post_substack_video_note --date 20260512 --force` | Standalone Substack video-note publish (also invoked automatically by the daily pipeline on video days). |
| `python -m tools.planning.planning_pipeline --live` | Full planning orchestrator: LI → IG → TW → TH → **Videos** (Videos runs last). |

## Notion fields read

### Editorial DB (one row per day)

| Role | Column | Used for |
|---|---|---|
| `title_day` | `day` | YYYYMMDD title, parsed to date |
| `wip_checkbox` | `work in progress Vd` | Filter rows to process; unticked only when all platforms done. (NOT `video` — that's a separate "has video" flag set on every weekly-video row historically.) |
| `clip_rel_<P>` | `clip LI(v)`, `clip IG(v)`, `clip TW(v)` | Per-platform in-scope flag; orchestrator follows first populated relation to the shared clip page. Threads is not in scope — no `clip TH(v)` column exists. |
| `post_url_<P>` | `link LI(v)`, `link IG(v)`, `link TW(v)` | Idempotency: skip already-scheduled. After scheduling, a sentinel URL `https://scheduled.local/<P>/<day>` is written until the data-collection pipeline overwrites with the real post URL. |
| `post_url_sb` | `link SB` (shared with image-note flow) | Substack coordination. The daily Substack video-note branch writes the real Substack URL here on video days; the orchestrator reads it to decide whether to untick `work in progress Vd`. |

### Clip DB (one clip per weekly video)

| Role | Column | Used for |
|---|---|---|
| `caption_text` | `Text` (property) | Short caption for IG / TW / TH / SB |
| `caption_li` | `TextLI` (property — rich_text) | Cached LinkedIn long caption. If empty, orchestrator reads page body via API and writes the result here so subsequent reads (and the human) get it cheaply. |
| (page body) | A single `code` block, language `plain text` | Source of truth for the LinkedIn long caption. Authored as a code block so emoji and whitespace survive verbatim. Orchestrator copies into `TextLI` automatically. Strict: if both `TextLI` and the body are empty, the LI driver fails. |
| `clip_pc` | `clipPC` | Folder path (already terminated with `\`) |
| `file_pc` | `filePC` | Bare filename without extension |

Video file = `<clipPC><filePC>.mp4` (no separate thumbnail — `ClipPayload` carries only the video path; LinkedIn auto-extracts its own thumbnail from the upload). If `filePC` contains characters Windows can't store in a filename (`<>:"/\|?*`, e.g. a colon in the clip title) and the verbatim file is missing, the Windows-safe form of the name is used instead (those characters dropped, whitespace collapsed), with an info log line.

## Selectors per platform

Reused from the sister image-flow modules — no new selector logic was
introduced beyond the LinkedIn `Video` button and the Substack video-icon
attach helper. See:

- LinkedIn: `tools/planning/linkedin/schedule_linkedin_posts.py` — composer
  + ALT skipped (videos have no ALT in LI), `Video` button instead of
  `Photo`. The `Video` click is guarded like `Photo`'s: it only counts
  once its file chooser fires, so a click swallowed by the feed's
  re-hydration is re-clicked, and `_upload_video` pushes the .mp4
  through that chooser.
  Then `_wait_for_video_ready` polls the `Next` button's
  enabled-state for up to 180s (LI transcoding window). The caption is
  typed via `fill_caption_with_mentions` (imported from
  `tools/planning/linkedin/linkedin_composer.py` — shared with the LinkedIn
  POST + CAROUSEL flows), which detects every `@CapitalizedName` (or
  `@First Last`) in the body and resolves it through LinkedIn's
  typeahead dropdown (see Gotchas). After the final Schedule click,
  `wait_for_upload_complete` (`linkedin_upload_wait.py`) keeps the browser open
  until LinkedIn's background video upload settles (also see Gotchas).
- Instagram (Meta planner): `tools/planning/videos/videos_instagram.py` via the
  **Reels composer** (`Create reel` in the day's `Schedule ▾` menu), not the
  feed-post composer. Instagram rejects vertical 9:16 clips in the
  post composer ("doesn't fit within Instagram's accepted aspect ratio range of
  4:5 to 16:9", Schedule never enables) and also duplicates a single video
  upload into two tiles there; the Reels composer accepts 9:16 and attaches one
  tile per file. `Create reel` opens a full-page wizard at
  `/latest/reels_composer/`: `Add Video` → fill caption → footer `Next` (which
  stays `aria-disabled` until the upload hits 100%, polled via
  `wait_reel_footer_enabled`) → `Scheduling options` → pick `Schedule` → set
  date/time → footer `Schedule`. The date field is a segmented editor pre-set to
  today — *typing* corrupts it and unmounts the form, so the date is set by
  clicking the target day in its calendar popup (`set_reel_schedule_datetime`);
  the hours/minutes/meridiem triplet is typed as usual. **Success signal:** after
  the final `Schedule` click Meta does *not* always navigate back to the planner —
  it often stays on `/latest/reels_composer/` behind an in-place `Reel scheduled`
  confirmation dialog, so `wait_reel_composer_closes` treats *either* the URL
  leaving the composer *or* that dialog appearing as success, then clicks its
  `Done` button. A URL-only check false-FAILs an already-scheduled
  reel. It waits 30 s, and up to 180 s while the submit overlay shows. From the
  `Schedule` click onward an unread submit ends the leg `UNCONFIRMED`, not
  `FAIL`: check the Planner before re-running, which would schedule it again.
- Twitter (X): `tools/planning/twitter/schedule_twitter_posts.py` — same
  `SideNav_NewTweet_Button`, same `fileInput` (accepts .mp4 directly),
  same `scheduleOption` + 6 native selects. From the final `Schedule` click
  onward an unread submit ends the leg `UNCONFIRMED`, as on Reels above.
- Threads: `tools/planning/threads/schedule_threads_posts.py` — same
  composer modal, same `_open_three_dots_menu` → `Schedule…`, same
  calendar/time inputs + `Done` → final `Schedule`. From that click onward an
  unread submit ends the leg `UNCONFIRMED`.
- Substack video note (in `post_substack_video_note.py`): `_open_note_composer`
  reused from the image flow; image-attach helper replaced with a
  direct push at the composer's pre-mounted
  `input[type=file][accept*="video"]`. (Substack pre-mounts TWO hidden
  file inputs — image and video — distinguished only by `accept` MIME
  list. The visible toolbar icons have no aria-label / title / testid,
  so targeting buttons by attribute fails; pushing files at the typed
  input is the robust path.) Preview wait keys on the composer's
  `<video>` element having a `src` (180s budget).

## Gotchas

- **`clipPC` ALREADY has a trailing slash** — the orchestrator concatenates
  `<clipPC><filePC>.mp4` directly. Don't pre-normalize the folder path or
  the file lookup will fail.
- **Per-platform `clip <P>(v)` relations must all point to the SAME clip
  page.** The orchestrator follows the first populated one and reuses the
  payload for every platform. If you want a platform out of scope, leave
  its `clip <P>(v)` empty (orchestrator marks it `SKIP`).
- **WIP-Video coordinates with the daily Substack pipeline.** The
  orchestrator only unticks `Work in Progress Video` when all four scheduled
  platforms succeed AND `link SB(v)` is populated. The daily pipeline writes
  `link SB(v)` when it posts the SB video note. Either component can run
  first; the *next* run of the orchestrator closes the loop. Re-running the
  orchestrator after SB has posted is the canonical idempotent path — the
  four already-scheduled platforms are skipped via `link <P>(v)` presence,
  and the untick fires.
- **No new Chrome profile.** Drivers import their sister-platform sessions
  (`LinkedInSession`, `InstagramSession`, `TwitterSession`, `ThreadsSession`),
  so they reuse `tools/planning/<P>/chrome_user_data/`. Bootstrap each sister
  package as usual; videos needs no `bootstrap_session.py` of its own.
- **LinkedIn long caption is strict.** The clip page body MUST be non-empty;
  the LI driver raises if it is. No fallback to the short `Text` property
  (per user spec — silent fallback would mask editorial omissions). The
  body's `paragraph` / `heading_*` / `quote` / `callout` / list-item / `to_do`
  / `toggle` block types are joined with newlines via
  `reporting.notion.editorial.get_page_body_text`.
- **A crashed driver fails its own platform only.** An exception that escapes
  one platform's driver is logged with its traceback, every row handed to that
  driver is marked `FAIL`, and the remaining platforms still run; the run exits
  non-zero. A crashed driver returns no results, so no `link <P>(v)` sentinel
  or ledger entry is written for it, even for a row it may have scheduled
  before crashing. The summary detail reads `scheduling not confirmed`: check
  that platform's scheduled queue before re-running it.
- **`--skip-<P>` does NOT count as success for WIP untick.** The
  orchestrator distinguishes SKIP-via-flag (don't untick) from
  SKIP-via-idempotency (`link <P>(v)` populated → untick OK) and
  SKIP-out-of-scope (clip relation deliberately empty → untick OK).
  Re-running with `--skip-li` will leave WIP-Vd checked so you can come
  back to LI later.
- **Threads has no `link TH(v)` column → its idempotency marker lives
  off-column, in a ledger.** TH is included via the
  `PLATFORMS_TAG_ALONG` set: in scope whenever any other clip relation
  is populated. There is no column to hold the sentinel every other
  platform uses, so the post-LIVE sentinel-write loop in
  `schedule_videos_posts.py` skips tag-along platforms (the
  write would log a misleading `"Role 'post_url_th' not present"`
  warning, and that warning is reserved for *real* `editorial_columns`
  regressions such as a `post_url_li` entry deleted from `config.json`).
  Instead a successful TH run is recorded in
  `results/videos/tag_along_scheduled.json` by
  `tools/planning/videos/videos_ledger.py` (gitignored, keyed by platform and
  day title), and both `_rows_for_platform` and the WIP-Vd untick
  decision consult it.

  This is what makes a **recovery run** possible. Before the
  ledger, a row whose LI leg failed while IG/TW/TH went live had no good
  re-run: plain re-run re-posted the Threads video, and `--skip-th`
  avoided that only by leaving WIP-Vd checked forever, since a flag-skip
  is deliberately not accepted as success. Now the untick decision
  consults the ledger rather than the SKIP *reason*, so `--skip-th`
  unticks when a prior run genuinely scheduled TH and still keeps WIP-Vd
  checked when it did not. `--force` bypasses the ledger, which is the
  deliberate way to re-post.

  The ledger is a cache of what we already did, never a source of truth
  about Notion, and its failure directions are asymmetric on purpose: a
  missing or corrupt file reads as "nothing scheduled" (so the platform
  runs — exactly the pre-ledger behaviour), while a failed write is
  logged loudly but never raises, because the post is already live by
  then. Deleting the file is therefore safe but costs you the recovery
  path; if you re-tick WIP-Vd for a day whose ledger entry you removed,
  you will get a duplicate.
- **Every LIVE row leaves proof of what the browser showed.** Each driver saves
  `<day>-<li|ig|tw|th>-pre.png` just before the final Schedule click and
  `-after.png` once the platform's own success wait has passed, under
  `results/videos/`, so a post that later turns out not to be scheduled can be
  checked against the page. Both are best effort: a screenshot error never turns
  a scheduled row into `FAIL`.
- **The LI composer does not reliably close within 20 s of `Schedule`.** The
  wait that confirms a scheduled post is shared with the photo/carousel
  driver — `linkedin_composer.wait_for_schedule_confirmation`, one copy so the
  two drivers can't disagree about what counts as scheduled. It runs to 45 s
  and accepts LinkedIn's own `Post scheduled` toast as the authoritative
  signal, because the composer disappearing is circumstantial: a real
  `--live` run reported 2 of 7 rows as failures that had in fact been
  scheduled, and the caller then skipped their Work-in-Progress untick,
  queueing both for a duplicate. Same class of bug as the
  Instagram Reels URL-only check further down, and the same fix — confirm on
  the platform's own signal, not on a side effect. Full account in
  [`tools/planning/linkedin/README.md`](../linkedin/README.md). When no
  signal arrives the video leg ends `UNCONFIRMED`: check Scheduled posts, and
  that the video is attached, before re-running.
- **The video composer re-mounts ~2 s after the Schedule dialog's Confirm.**
  A pre-click snapshot inside that gap matched no composer, leaving the row
  to the toast alone, and the video toast often arrives after the 45 s wait —
  a scheduled post was reported FAIL. `schedule_pre_state` now waits (up to
  10 s) for the composer before snapshotting.
- **LinkedIn keeps uploading the video AFTER the composer closes.** The
  composer disappears shortly after `Schedule` is clicked, but LinkedIn
  finishes the .mp4 upload in the background. If the Playwright context
  tears down before that completes, the scheduled post is created with
  no media and opening the scheduled-post detail in the LI Scheduled
  sheet shows *"Something went wrong, please try reloading the page"*.
  The driver calls `_wait_for_upload_complete(page)` after every
  successful Schedule. It hunts several in-progress indicator candidates
  (`div[aria-label*="upload" i]`, `div[role="status"]:has-text("Uploading")`,
  `div:has-text("don't close")`, `div:has-text("video is uploading")`,
  `div.global-alert`, `[data-test-global-alert-id]`); if any appear it
  polls until they disappear (cap 7 min) plus a 3-second safety buffer;
  if none ever appear it falls back to a **60-second hold** so a slow
  background upload still has a chance to land. Bump the fixed hold (or
  add a new candidate selector) if you ever see "Something went wrong"
  on a row the driver reported `LI:LIVE`. The mention-resolution helper
  (`fill_caption_with_mentions`, shared via
  `tools/planning/linkedin/linkedin_composer.py`) types each `@Name` literal
  then waits for LI's typeahead and clicks the matching person via a
  list of candidate selectors (`div.mentions-typeahead-content [role="option"]`,
  `[data-test-id="mentions-typeahead"] [role="option"]`,
  `[aria-label*="mention" i] [role="option"]`,
  `.artdeco-typeahead__results-list li`, generic
  `[role="listbox"] [role="option"]`). Failure to resolve a mention
  doesn't fail the row — the `@<Name>` stays as literal text and a
  warning is logged.
- **Mention chip eats the following space (validated 2026-05-17).**
  Clicking the LI typeahead suggestion absorbs the immediately-following
  SPACE keystroke, fusing the next word into the chip
  (`@Michelle Kempton says` → `Kemptonsays`). This bug was invisible
  in the videos flow until now because the canonical clip captions had
  a `\n\n` immediately after each `@Name` (newlines are NOT absorbed,
  only spaces are). `fill_caption_with_mentions` now peeks at the next
  source char and types one compensating space when it's whitespace or
  alphanumeric — newlines and punctuation pass through untouched. A
  future video caption with `@Name word` (no newline) will render
  correctly with no code change needed in `videos_linkedin.py`. See
  `tools/planning/linkedin/README.md` *"Quirk: mention chip eats the
  following space"* for the full table of source-char → behaviour.
- **Sentinel post URL.** After a LIVE schedule the orchestrator writes
  `https://scheduled.local/<platform>/<day>` into `link <P>(v)`. This is
  intentional and gets overwritten by the data-collection pipeline once the
  real post goes live.
- **OneDrive online-only clips are auto-hydrated before upload.** Clips live in a OneDrive folder.
  When a clip `.mp4`/`.png` is "online-only" (a Files-On-Demand placeholder),
  `Path.exists()` is `True` **and** `stat().st_size` reports the full size, yet
  the bytes are not on disk — feeding that placeholder to a platform's
  `set_input_files` schedules a post with no/partial media even though the run
  reports success. `load_clip_payload` now detects the placeholder (Win32
  `FILE_ATTRIBUTE_OFFLINE` / `RECALL_ON_DATA_ACCESS` bits via `is_online_only`)
  and forces a download (`ensure_local_file`: `attrib +P` pin + full streamed
  read) before returning, raising loudly if it cannot. `is_online_only` returns
  a tri-state (`True` / `False` / `None`): if the Win32 attribute query itself
  fails, it logs a warning and returns `None` rather than silently reporting
  `False` — `ensure_local_file` treats `None` the same as "might be a
  placeholder" (forces the download-and-verify pass defensively) instead of
  folding "could not tell" into "definitely local". The most common cause of
  an un-hydratable clip is **OneDrive not running** — the read fails with
  *"The cloud file provider is not running"*; start OneDrive and retry.
  Hydrated files are left pinned ("always keep on this device"); free up space
  again later if needed.
- **X video scheduling watches the in-dialog Schedule button.**
  The real reason X "never scheduled the weekly clip": the video driver waited on
  `.last` of a selector matching **both** `tweetButton` (the composer modal's real
  Schedule button) **and** `tweetButtonInline` (the home timeline's empty,
  permanently-disabled inline composer). `.last` picked the inline one, so the
  wait timed out forever even though the real button was enabled within ~8 s of
  the upload finishing. A network trace proved X ingests + processes the clip
  every time (INIT/APPEND/FINALIZE → STATUS `succeeded`), so it was never file
  weight, subtitles, or bandwidth. Fix: `_primary_button_enabled` scopes the
  lookup to the composer `[role="dialog"]`. Also: readiness is gated on the
  button enabling, **not** `[role="progressbar"]` — the composer's video *player*
  mounts scrubber progressbars that never clear (a false "still uploading"
  signal). `_wait_for_video_upload_ready` now lets the upload settle before the
  schedule modal opens, so confirming never races a mid-upload state.
- **Clips are transcoded to platform-safe specs before upload.**
  Weekly masters are sometimes exported very
  heavy (~30 Mbps / 200+ MB — **over X's ~25 Mbps ceiling**) and carry a
  `mov_text` subtitle track X dislikes. After hydration, `load_clip_payload`
  calls `ensure_platform_safe_clip`, which `ffprobe`s the master and, if it trips
  a threshold (`max_size_mb`, `max_bitrate_mbps`) **or** carries a non-audio/video
  stream, `ffmpeg`-transcodes a derivative (H.264 high, bitrate-capped to
  `target_bitrate_mbps`, AAC, subtitle/data tracks dropped, `+faststart`) and
  feeds *that* to all five platforms — normalizing to safe specs and lighter
  uploads. The OneDrive **master is never modified**. The derivative is cached
  under `<system temp>/cm-video-transcode/` keyed by the master's mtime+size, so
  re-runs reuse it; a re-exported master invalidates the cache automatically.
  Re-runs trust whatever sits at that path, so `ffmpeg` writes a `.part.mp4`
  sibling that is renamed onto it only on success: a stopped run leaves nothing
  to reuse.
  Tuned via the `videos.transcode` config block (`enabled` / `max_size_mb` /
  `max_bitrate_mbps` / `target_bitrate_mbps` / `cache_dir`). If `ffmpeg`/`ffprobe`
  aren't on `PATH`, or the transcode fails, it logs a clear warning and falls back
  to uploading the master as-is.

## Files

- `__init__.py` — empty package marker.
- `videos_session.py` — config loader, Notion token loader, `ClipPayload`
  dataclass, `load_clip_payload(notion, editorial_row, video_cols, clip_cols)`,
  OneDrive hydration (`ensure_local_file`), platform-safe transcode
  (`ensure_platform_safe_clip`), and clip duration probing
  (`probe_duration_seconds`, via ffprobe — used by the native Substack video
  Note path, `tools/planning/substack/post_substack_video_note.py`).
- `schedule_videos_posts.py` — orchestrator entry point. Implements the
  `main() -> tuple[int, list[dict]]` contract consumed by
  `tools/planning/planning_pipeline.py`.
- `videos_ledger.py` — `TagAlongLedger`, the off-column "already scheduled"
  marker for platforms with no `link <P>(v)` column (currently TH only).
  Backed by `results/videos/tag_along_scheduled.json`; see the tag-along
  gotcha above for why it exists and how it fails.
- `videos_linkedin.py` / `videos_instagram.py` / `videos_twitter.py` /
  `videos_threads.py` — per-platform drivers, each exposing
  `run(rows, video_cfg, *, dry_run) -> list[dict]`.

The Substack branch lives in
`tools/planning/substack/post_substack_video_note.py` (not under `tools/planning/videos/`)
because it's invoked by the daily Substack pipeline, not by the videos
orchestrator.
