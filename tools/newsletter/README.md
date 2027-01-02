# newsletter — weekly newsletter pipeline

End-to-end orchestration for the weekly newsletter: archive the article
tabs in your real Chrome into Notion, normalise article titles to
sentence case, strip tracking params from URLs, then build the
ready-to-paste HTML for a specific newsletter number.

## Workflow

```mermaid
flowchart LR
    subgraph S0[0. Schedule]
        Z[schedule_editions.py<br/>read every edition row<br/>-> max number + max date<br/>-> create the missing<br/>future rows, weekly cadence]
    end
    subgraph S1[1. Bootstrap]
        A[bootstrap_chrome.py<br/>targeted: reuse :9222 if up,<br/>else wait out a non-debug<br/>newsletter-profile Chrome, then launch :9222]
    end
    subgraph S2[2. Archive]
        B[connect_over_cdp] --> C[list tabs<br/>skip gmail/notion/...]
        C --> D[per tab: readability extract]
        D --> E[local-llm-hub<br/>classify + summarize]
        E --> F[cache lookup<br/>author + URL dedupe]
        F --> G[pick newsletter<br/>rollup < 8]
        G --> H[create Notion article<br/>+ close tab]
    end
    subgraph S3[3. Normalize]
        I[normalize_names<br/>sentence case + whitelist + spaCy] --> J[normalize_url<br/>strip tracking params]
    end
    subgraph S4[4. Build]
        K[input newsletter #] --> L[group by topic<br/>sort by star → niche → title]
        L --> M[render HTML<br/>results/newsletter/N{NNN}.html]
        M --> N[prompt must-read<br/>copy line to clipboard]
    end
    subgraph S5[5. Substack draft — optional]
        O[same grouped articles] --> P[native HTTP API<br/>cookie auth]
        P --> Q[private draft edition<br/>never published]
    end
    S0 --> S1 --> S2 --> S3 --> S4
    S4 -.-> S5
```

## One-time setup

1. Install dependencies (adds `readability-lxml`, `lxml_html_clean`,
   `rapidfuzz`, `spacy` if not already installed):
   ```powershell
   & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   & .\.venv\Scripts\python.exe -m spacy download en_core_web_sm
   ```
2. Make sure the local-llm-hub is running and reachable on
   `http://127.0.0.1:8000` with the `gemini_lite` route active.
3. Confirm the `newsletter_archive` block exists in `config/config.json`
   (template lives in `config/config_example.json`). Required keys:
   articles + connections + newsletter DB ids, LLM hub url + model,
   fuzzy threshold, category cap, topic→rollup map,
   `author_fallback_name` (e.g. `"(not classified)"`),
   `url_preserve_domains` (youtube / vimeo / twitter / x),
   `books_db_id` (the Notion "books" database, for the `substack-draft`
   "one book" trailer section — see [Substack draft edition](#substack-draft-edition)),
   `source` (`notion`, the default, or `table` — see [Where the rows live](#where-the-rows-live)).
4. Make sure a connection named exactly **`(not classified)`** exists in
   the connections DB. It's the fallback used when the author can't be
   identified — required so the pipeline never invents people.
5. **Sign into Gmail in the dedicated newsletter Chrome profile**
   (one-time):
   ```powershell
   & .\.venv\Scripts\python.exe -m tools.newsletter.bootstrap_session
   ```
   Opens Chrome against `tools/newsletter/chrome_user_data/` (gitignored, same
   pattern as `tools/planning/linkedin/chrome_user_data/`). Sign in, press
   Enter to save. Future runs reuse the session.

## Weekly run — the orchestrator

```cmd
launch_newsletter.bat
```

That launcher runs `python -m tools.newsletter.newsletter_pipeline all` — the full interactive console
sequence:

1. **Bootstrap Chrome** — launches the dedicated newsletter Chrome on `:9222`
   *without touching your everyday browser.* If `:9222` is already up it reuses
   it (your tabs stay); otherwise, if a non-debug Chrome is holding the
   newsletter profile, it waits with exponential backoff (60→480 s) and never
   kills that holder — see Gotchas below. Once the profile is free it
   relaunches with `--remote-debugging-port=9222`.
2. **Wait** — you open the newsletter article tabs in that Chrome window
   (clicking links in Gmail is fine — they'll open there). Press Enter
   when ready.
3. **Archive** — every non-skipped tab is processed and closed on
   success. End state: only utility tabs remain.
4. **Wait** — press Enter when ready to normalise.
5. **normalize_names** then **normalize_url** — both default to the
   last 14 days, both write straight to Notion.
6. **Build** — prompts for the newsletter number (`057` or `N057`),
   queries the related articles, groups by topic, sorts (star desc →
   niche asc → title asc), writes HTML to
   `results/newsletter/N{NNN}.html`, opens it in the browser, then
   prompts you to pick the must-read topic (1/2/3) and copies the
   composed line to the clipboard.

CLI flags pass through to the orchestrator:

```powershell
launch_newsletter.bat --newsletter 057      # pre-fill the number
launch_newsletter.bat --debug               # verbose everywhere
launch_newsletter.bat --days 7              # tighter normalise window
```

## Running steps in isolation

The pipeline is split into independent, non-interactive subcommands — the
same ones the Streamlit app drives, so nothing is app-only:

| Command | What it does |
|---|---|
| `python -m tools.newsletter.newsletter_pipeline schedule [--count N] [--target 8] [--dry-run] [--debug]` | Create the missing **future** newsletter rows in Notion so `archive` always has somewhere to file an article. |
| `python -m tools.newsletter.newsletter_pipeline bootstrap` | Ensure Chrome is up on `:9222` (targeted — never kills the everyday browser). |
| `python -m tools.newsletter.newsletter_pipeline archive [--debug]` | Archive every eligible open tab → Notion, write + close. |
| `python -m tools.newsletter.newsletter_pipeline normalize [--days 14] [--debug]` | normalize_names + normalize_url. |
| `python -m tools.newsletter.newsletter_pipeline build --newsletter 057 [--no-open] [--must-read 1\|2\|3 \| --no-must-read]` | Render HTML + write the topics sidecar. |
| `python -m tools.newsletter.newsletter_pipeline create --newsletter 057 [--days 14]` | archive → normalize → build (non-interactive). |
| `python -m tools.newsletter.newsletter_pipeline all [--newsletter 057] [--days 14]` | Full interactive console sequence (default when no subcommand). |
| `python -m tools.newsletter.newsletter_pipeline substack-draft --newsletter 057 [--title T] [--subtitle S] [--must-read 1\|2\|3] [--delete-after]` | Create a **private** Substack draft edition from the same Notion content. Never publishes. |

Lower-level module entry points:

| Command | What it does |
|---|---|
| `python -m tools.newsletter.bootstrap_chrome` | The targeted bootstrap itself (what `bootstrap_chrome.bat` wraps). |
| `python -m tools.newsletter.bootstrap_session` | One-time Gmail / source login into the dedicated Chrome profile. |
| `python -m tools.newsletter.dry_run --first-non-gmail-tab --no-write` | Archive ONE tab, log only, no Notion writes. |
| `python -m tools.newsletter.dry_run --single-url <url>` | Pick a specific tab by URL substring. Add `--no-write` for read-only. |
| `python -m tools.newsletter.pipeline` | Archive **every** eligible tab (dry-run). |
| `python -m tools.newsletter.pipeline --live` | Archive every eligible tab, write + close. |
| `python -m tools.newsletter.normalize_names --days 14 [--dry-run]` | Rewrite article titles to sentence case. |
| `python -m tools.newsletter.normalize_url --days 14 [--dry-run] [--testing]` | Strip URL query params; `--testing` HEAD/GETs each cleaned URL. |
| `python -m tools.newsletter.build_newsletter --newsletter 057` | Render HTML for newsletter 057 and copy the must-read line to clipboard. |
| `python -m tools.newsletter.substack_draft --newsletter 057` | Create the private Substack draft edition directly. |

Add `--debug` to any of the above for verbose logs. All runs append to
`logs/newsletter_archive.log` (archive entry points) or stdout (the
others).

## Scheduling future editions

`archive` files each article against the first **future** newsletter row that
still has room for its topic (`notion_io.pick_newsletter`, which filters
`Date >= today`). When the buffer of future rows runs dry for a topic, that
one article is left unfiled — the tab stays open, and the run keeps going on
the remaining tabs:

```
❌ No future newsletter has room for topic '<topic>' — not archiving, leaving tab open: <url>
```

`pipeline.run_batch` counts the URL under `no_room_urls` in the run summary;
the owner adds a newsletter row (or raises the topic cap) and re-runs to pick
it up.

`schedule` tops that buffer back up. It reads every row of the newsletter DB
once, takes the highest `number` and the highest `Date` **independently**, and
creates the rows that follow:

```powershell
& .\.venv\Scripts\python.exe -m tools.newsletter.newsletter_pipeline schedule --dry-run   # plan only, writes nothing
& .\.venv\Scripts\python.exe -m tools.newsletter.newsletter_pipeline schedule             # top up to 8 future editions
& .\.venv\Scripts\python.exe -m tools.newsletter.newsletter_pipeline schedule --count 4   # create exactly 4
```

- **Numbering** continues from the highest edition anywhere in the table, zero-padded to three digits (`N234`) — `build_newsletter.normalize_newsletter_number` rejects anything else, so an unpadded number would only fail later, at ④ Build. Taking the max number separately from the max date is what makes a duplicate impossible even if the two ever disagree.
- **Dating** carries the weekly cadence off the latest row, so the Saturday alignment is inherited rather than recomputed.
- **Idempotent.** With the buffer already at target it creates nothing, says so, and exits 0.
- New rows carry `number` and `Date` only — every other column on that DB is a rollup over the related `articles` DB, so they fill themselves in as articles are archived.
- The maximum is re-read inside the step, at write time. The ⓪ block in the app's 📰 tab only *pre-fills* the count from a cached read, so a stale caption can never produce a duplicate number.

## Where the rows live

`newsletter_archive.source` picks the store for every step: archive, schedule, normalise, build, Substack draft, book lookup, and the triage's history and duplicate check.

- `notion`, the default: the Notion databases.
- `table`: the same databases as tables of the local data service, by the same ids (`table_store.py`). It needs the service's client and its address and token ([start-here](../../docs/start-here.md)).

With `table`:

- The per-topic counts are the service's own calculated columns, so an article counts as soon as it is saved.
- An article is saved with its links and its body in one step. A link that is there already writes nothing.
- The body is kept whole; in Notion it stops at 99 paragraphs.
- `handoff --mark-reviewed` writes no comment. The line stays in `state.json` under `watermarks`, and the next run starts from `reviewed_until` as before.

Before changing it to `table`, the service has to keep the rows written in the articles, newsletter and books tables. While those tables follow an import, the next import removes what the pipeline saved there. From then on, stars, niches, edition links and books are edited in the service too.

## Notion field map

| Article DB field | Source |
|---|---|
| `article` (title) | readability `short_title()` (fallback: `<title>`); normalised to sentence case by `normalize_names` |
| `link` (url) | tab URL, cleaned of tracking params by `normalize_url` |
| `summary` (rich_text) | LLM 3-line plain text |
| `topic` (select) | LLM classifier (`personal development` / `innovation` / `leadership and management`) — the three options exactly; an article the classifier can't label is **not archived** (see *Unclassified articles*) |
| `type` (select) | always `article` |
| `author or source` (relation → connections) | see *Author resolution* below |
| `news` (relation → newsletter) | first future newsletter where the per-topic rollup is `< 8` |
| page body | extracted article text as paragraph blocks (no images) |

| Newsletter rollup (per topic) | Cap |
|---|---|
| `n persdev` | 8 |
| `n innov` | 8 |
| `n leader` | 8 |

## Author resolution

The resolver in `author_resolver.py` follows this order:

1. **Single clean byline** found in the page (meta tag / OG / byline
   div): fuzzy-match against the connections cache
   (`rapidfuzz.token_sort_ratio >= 88`). If a match exists, use it.
   If not, **create a new connection** with that name and the article's
   topic (the byline is trusted because it came from the page itself).
2. **Multiple authors, missing byline, or any ambiguity** (`and` /
   `,` / `&` / `with` in the string): call Gemini-Lite via the LLM hub
   and ask it to identify the primary author OR the publishing
   organisation (Google, Anthropic, McKinsey, Microsoft, …). Verify the
   LLM's answer against the cache. If matched, use it.
3. If the LLM returns `UNKNOWN` or its answer doesn't match any
   connection, fall back to the connection named exactly
   **`(not classified)`** (configurable via `author_fallback_name`).
   The article still gets saved, just with the fallback author.

We **never** create a connection from LLM output — only from a real
byline. The fallback exists so the pipeline never invents people.

## Unclassified articles

`classifier.py` asks the model twice and matches the reply tolerantly
(`**innovation**`, `Topic: leadership and management` and
`innovation (AI tooling)` all resolve — `topics.match_topic`, the same
function triage scoring uses; `ai` only counts as a whole word, so a reply
like `unavailable` or a refusal about "the available text" does not become
`innovation`). If neither reply names one of the three
topics it returns `None`, and the article is **not** written to Notion.

There is no fourth topic to write it under: the three labels are the whole
`topic` select, and `topic_to_rollup` maps exactly those three to the
newsletter rollups — an unclassified article has no row to be filed in. So
the pipeline treats it like a too-short body: the tab is **left open**, the
raw model replies are logged at warning level, and the run summary counts it
separately and lists the URL:

```
📊 12 archived, 3 skipped, 1 unclassified, 0 failed
🏷️ Unclassified — no topic, not archived (left open):
   • https://example.com/the-article
```

Re-run the archive step on the still-open tab, or set the topic by hand.
The classifier never guesses a topic — the same rule as the author resolver
never inventing people.

## Gotchas

- **Chrome 136+** silently refuses to bind `--remote-debugging-port`
  against the default profile dir (security policy change to block
  session-stealing extensions). Bootstrap always launches with
  `--user-data-dir=newsletter\chrome_user_data\` to work around this.
- Bootstrap is **targeted and idempotent**: it reuses an existing `:9222` if one is up, and
  otherwise checks for a Chrome whose command line carries
  `--user-data-dir=<newsletter profile>` (via
  `common.chrome_profile_lock.pids_holding_profile`) — never `taskkill /IM
  chrome.exe`, and never force-kills that process either. Your everyday
  browser is never touched. If a *non-debug* Chrome is holding the newsletter
  profile, bootstrap **waits** with the same exponential backoff schedule as
  `common.chrome_profile_lock` (60→120→240→480 s), re-checking each cycle;
  only if the profile is still held after the full ~15 min schedule does it
  report the holder as likely wedged (exit code 4) instead of relaunching —
  close that window yourself to free the profile sooner.
- The pipeline does **not** close Chrome when it disconnects — only the
  tabs whose articles processed successfully are closed.
- New connections are created with `name` + `topic` only. LinkedIn URLs
  are left empty for manual fill — auto LinkedIn search is deliberately
  out of v1 scope.
- URL canonicaliser (for dedupe) strips `utm_*` / `mc_*` / `_hsenc` /
  `_hsmi` / `ref` / `gclid` / `fbclid` / trailing slashes before
  comparing.
- Notion API is flaky under load; `notion_io._retry` does 2/4/8/16 s
  exponential backoff on transient errors (the four we've actually
  seen).
- Newsletter # in `build_newsletter` accepts `057` or `N057` — both
  normalise to `N057`.

## Files

- `bootstrap_chrome.py` — targeted, idempotent Chrome launcher on `:9222` (reuse-or-launch; never kills the everyday browser or the newsletter profile's holder — waits with backoff instead).
- `bootstrap_chrome.bat` — thin wrapper that runs `python -m tools.newsletter.bootstrap_chrome`.
- `bootstrap_session.py` — one-time Gmail-login flow into the dedicated profile.
- `chrome_tabs.py` — CDP attach, list, skip filter, tab close.
- `outbound.py` — the one door for fetching a URL taken from an email or a Notion row (triage redirect hops and page fetch, the `normalize_url --testing` check): it calls the vendored `src/safe_outbound.py`, which refuses private, loopback and metadata addresses on every redirect hop.
- `extractor.py` — Playwright + readability-lxml + meta-tag fallback.
- `llm.py` — local-llm-hub `/v1/messages` wrapper.
- `topics.py` — the three canonical topic labels + the tolerant matcher shared by the archive classifier and triage scoring.
- `classifier.py` — topic classifier; tolerant matching via `topics.py`, `None` when no reply is a valid label.
- `summarizer.py` — 3-line summarizer.
- `author_resolver.py` — byline / LLM-pick-primary / `(not classified)` fallback.
- `cache.py` — in-memory caches + URL canonicaliser + fuzzy name match.
- `notion_io.py` — DB read/write helpers with retry-with-backoff; they take either store.
- `table_store.py` — the same rows in the local data service, in Notion's page shape.
- `pipeline.py` — archive batch orchestrator.
- `schedule_editions.py` — future-edition scheduler: buffer state + the pure number/date sequence generator.
- `dry_run.py` — single-tab entrypoint.
- `normalize_names.py` — article title sentence-case rewriter.
- `normalize_names_words.json` — sidecar: proper-name whitelist + special
  cases + common words.
- `normalize_url.py` — URL query-param stripper with preserve list.
- `_normalizer_base.py` — shared query → transform → dry-run/update → stats workflow and CLI shell behind `normalize_names` and `normalize_url`.
- `build_newsletter.py` — HTML builder + must-read line; writes the `N{NNN}.topics.json` sidecar the app's must-read picker reads.
- `substack_draft.py` — pushes the same grouped article lists into a private Substack draft edition over the native HTTP API.
- `triage/gmail.py` — read-only Gmail label ingestion + link extraction / redirect decoding (adapter over the vendored `src/google_oauth/`).
- `triage/google_connection.py` — which Gmail token the triage reads with, and the state the control panel's ⚙️ settings section shows.
- `triage/history.py` — 54-week ground-truth dataset (Notion positives ⋈ Gmail offered links) + `stats.md`.
- `results/newsletter/triage/criteria.json` — machine-readable selection criteria (twin of `docs/publishing/newsletter-triage-criteria.md`), rebuilt by `python -m tools.newsletter.triage.criteria`. Gitignored — a build artifact merging the hand-written `RULES` in `triage/criteria.py` with data priors that carry real sender addresses.
- `results/newsletter/triage/overrides.json` — owner-maintained sender decisions (tier `never|rarely|usually|always|review`, e.g. paywalled publications); applied before the data priors, updated by the feedback loop. Gitignored for the same reason as `results/newsletter/triage/lessons.json` — regenerated/appended locally, carries real sender addresses.

## Triage — Gmail history + criteria

The weekly inbox review (label `newsletters`, ~80 emails/week) is automated
end to end: this section's Gmail history + criteria build is the
**ground truth** the weekly engine (below) scores and shortlists
against; the store + control-panel tab (below) holds every run and
owner decision and also carries the Chrome hand-off + watermark step.
The ground-truth build lives under `tools/newsletter/triage/`:

- `gmail.py` — read-only Gmail adapter over the vendored `src/google_oauth/`
  package (byte-for-byte from project-scaffolding — never edit it here; extend in
  this adapter). Raw MIME walk, `<a href>` extraction,
  noise filter (unsubscribe / share / social / app-store / …), tracking-redirect
  decoding: local first (ConvertKit/Kit/HBR base64 path, Substack `redirect/2/`
  JSON, McKinsey host rewrite, Substack `post_id` dedupe), then a bounded, cached
  HTTP hop through `outbound.py` (`results/newsletter/triage/redirects.json`) for opaque redirectors
  (Substack `redirect/`, beehiiv, SendGrid, Mailchimp, ActiveCampaign, …).
- `history.py` — pulls the label over N weeks (incremental, HTML cached gzipped
  under `results/newsletter/triage/history/raw/`), loads the Notion positives
  (every article with an edition relation: topic, author, star, must-read from
  the edition title), joins positives → source email (canonical URL → Substack
  slug → fuzzy anchor-vs-title), and writes `stats.json` + `stats.md` (per-sender
  hit-rates, per-edition caps observed, topic/star/must-read patterns, lag,
  unmatched list).
- `criteria.json` — the machine-readable criteria the Step-2 ranker consumes;
  the human-readable rationale lives in
  [`docs/publishing/newsletter-triage-criteria.md`](../docs/publishing/newsletter-triage-criteria.md).

| Command | What it does |
|---|---|
| `python -m tools.newsletter.triage.history` | Full build with `newsletter_triage.history_weeks` (54) and `redirect_budget_history`. |
| `python -m tools.newsletter.triage.history --no-gmail --reextract --budget 0` | Re-run extraction + join + stats from the cached HTML after a rule change (redirects re-applied from the cache, no new network). |
| `python -m tools.newsletter.triage.history --limit 150 --budget 100` | Smoke test. |
| `python -m tools.newsletter.triage.criteria` | Rebuild `criteria.json` from `stats.json` + `overrides.json`. |

### Weekly engine

`run.py` turns one review window into one edition-sized shortlist — the owner's
cadence rule: the run covers last watermark → now (normally Saturday → Friday)
and fills **one** edition (8/8/8); a backlog of N weeks is split into N 7-day
windows, oldest first, one report each. Nothing is written to Notion, Gmail or
Chrome (that happens in the store + control-panel tab, below).

Pipeline per window: emails → non-noise links (decoded / resolved) → drop
already-in-Notion → sender/domain priors (`criteria.json` + `overrides.json`) →
**stage A** batched metadata scoring via the hub (`llm_model`, default
`claude_haiku`) → fetch + **stage B** content scoring for the top-K
(`stage_b_top_k`, 90) with paywall detection (`fetch.py`) → vetoes (`tier: never`,
paywalled, promo) → caps (HBR ≤ 3, same author ≤ 2, same domain ≤ 3, one pick
per email except digests) → 8 per topic + ⭐/🏆 suggestions →
`results/newsletter/triage/triage-<start>_<end>.md`.

Stage A (the batched metadata scoring) has an engine switch,
`newsletter_triage.stage_a_engine` in `config.json` or `--stage-a-engine` on
`python -m tools.newsletter.triage.run`: `legacy` (the code default when the key
is unset) uses the hub model alias, `jev` uses TypeSafe Jev through the hub's
`/v1/systemone`, and `both` keeps legacy deciding every verdict while Jev
scores the same links in the background and its answers (with their
confidences) are written beside the report as
`triage-<window>.jev-shadow.json` for comparison — never into the stored
candidates. **`jev+legacy` is the recommended setting** — a fresh legacy pass
scores no better than Jev against the owner's picks, far less repeatable and
~18× slower: the mirror of `both` — Jev
decides every verdict while legacy scores the same links in the background
through Stage B, bounded by `legacy_budget_s` (default 1200 s; unfinished
links are `not evaluated`), and its answers go beside the report as
`triage-<window>.legacy-shadow.json` in the same row shape. A run never
takes longer than a legacy-decided one did. `python -m
newsletter.triage.jev_pilot --run <id> [--run <id> …] [--repeat]` replays
stored, reviewed runs through Jev and measures it against the legacy answers
and the owner's applied review; `--shadow` runs the same measures over stored
runs with a shadow pass in either direction (`both` or `jev+legacy`, each
run reporting `decided_by`), with no model calls. `--legacy`
re-scores the same links with legacy Stage A as well (fresh, LLM cache
bypassed, the two engines interleaved) and adds per-engine calls, wall clock,
concurrency reached and tokens (from each response's usage), reproduction of
the stored answers, and which links each engine would send to Stage B;
`--capture` keeps one request + raw response per engine; `--allow-unreviewed`
admits a run without an applied review. It is
read-only on the store, and the artefact goes under `tmp/jev_pilot/`. A Jev
or hub failure in `both` (a legacy failure in `jev+legacy`) only marks those
links `not evaluated`; `jev_budget_s` caps how long the Jev shadow can add to
a run. Only link metadata
(sender name, anchor text, domain, path) and the criteria brief are sent.

| Command | What it does |
|---|---|
| `python -m tools.newsletter.triage.run` | Live: window from `state.json → reviewed_until` (else today−7) to today, one report per 7-day window. |
| `python -m tools.newsletter.triage.run --since 2026-08-08 --until 2026-08-22` | Explicit range (split into windows). |
| `python -m tools.newsletter.triage.run --backtest N224,N225,N226,N227` | Offline replay from the history cache: precision of the shortlist vs real picks, recall of the edition's picks sourced in the window. |
| `python -m tools.newsletter.triage.run --no-llm` | Rule-only report (sender/domain priors) when the hub is down. |
| `python -m tools.newsletter.triage.run --force` | Replace a run already stored for the same window (without it the engine refuses with exit 3 — the control panel's replace toggle passes it). |
| `python -m tools.newsletter.triage.run --rescore <run id> [--stage-a-engine jev] [--fresh]` | Re-score a stored live run from its stored links — **no Gmail**: the inbox and candidates come from the store (anchor = the stored display title, as `jev_pilot` replays them), sender/domain priors are re-read, and the week is replaced like `--force` (new run id, `stats.rescored_from` = the old one). Decisions, review comment and lessons are keyed by window and survive. The inputs are snapshotted first to `results/newsletter/triage/inputs/`, so a re-score that fails after the replace can be retried from the snapshot. `state.json` is not touched; exit 4 when neither the store nor a snapshot holds the inputs. The LLM cache (`results/newsletter/triage/llm_cache.json`) is keyed by the model **version** the hub serves for the alias (`claude_haiku` → `claude-haiku-5-5`, read once per run from `GET /v1/models`; the run log says which), so when the hub repoints an alias the older model's answers simply stop matching — they stay in the file, unused. Same version → answers are reused; `--fresh` ignores the cache for both stages (every link goes to the model) and still stores the new answers. If the version can't be read the cache falls back to keying by the alias and logs a warning. |
| `python -m tools.newsletter.triage.feedback <report.md>` | Ingest a reviewed markdown report (tick = yes) for the window in its name → `triage_decisions` + sender tiers in `overrides.json`. The control panel's Apply is the same path. |

The report is the review surface: shortlist per topic with checkboxes (ticked =
suggested), runners-up, a "new senders — set a tier" list, then every email in
inbox order with every link and its verdict (`selected / runner-up / candidate /
low / vetoed / duplicate / unknown`) — an unfetchable or unscorable link is
`unknown`, never "skipped". Skill: `/newsletter-triage`
(`.claude/skills/newsletter-triage/SKILL.md`).

### Store + control-panel tab

Every run and every owner decision lives in Supabase — the repo's store, same
project DB as reporting + engagement — in `triage_*` tables
(`tools/newsletter/triage/schema.sql`, applied **once** in the Supabase SQL editor,
idempotent, and carrying the RLS + `anon_*` policy stanza every public table needs
for the daily drift check; `python -m tools.newsletter.triage.db ensure-schema` probes and
prints the recipe if missing). `db.py` owns every query (supabase-py from
`config.supabase`, key fallback service_role → key → anon like engagement).
Markdown reports and caches stay in gitignored `results/newsletter/triage/`.

| Table | Holds |
|---|---|
| `triage_runs` | one row per (window, kind live/backtest) — status, model, stats, report path; re-running a stored window **replaces** it (needs `--force`) |
| `triage_emails`, `triage_candidates` | the run's inbox + every link with scores, verdict, stage-A/B JSON and the engine's suggestion (pick / runner, rank, ⭐, 🏆) |
| `triage_decisions` | the owner's ticks, keyed by **window + canonical URL** — they survive a re-run and pre-fill the new table; single source for the sender-tier tally (`feedback.jsonl` retired); picks from earlier windows are a dedupe set for the next run (`already picked <window>`, before the archive step puts them in Notion) |
| `triage_reviews` | the per-window review comment ("why these choices") |
| `triage_lessons` | criteria notes proposed by the hub (`lessons_model`, `claude_sonnet`) from comment + disagreements; accepted ones are exported to the gitignored `results/newsletter/triage/lessons.json` (regenerated on every accept/save; the store is the source of truth) and appended to the scoring prompt brief |
| `triage_editions`, `triage_picks` | the 54-week knowledge base from the history files (`python -m tools.newsletter.triage.db import-history`) |

Control panel → **🧭 triage**: pick a closed Saturday→Saturday week (or the
open week / custom dates) and the Stage A engine (**Jev + Claude Haiku shadow**
= `jev+legacy` pre-selected, **Jev** alone for a faster pass, or **Claude
Haiku** = `legacy`; passed as `--stage-a-engine` to everything the tab launches) → ▶ run with the live log (slot `triage`). A stored week shows which
engine scored it and is only replaced behind the *replace stored run* toggle:
**↻ Re-score** (`--rescore`, stored links, no Gmail; the *fresh (ignore LLM
cache)* switch beside it adds `--fresh`, off by default) or **↻ Re-run week from
Gmail** (`--force`). → choose a stored run (the list and header name its
engine) → the
editable table (`review.py`): suggestions pre-ticked (weak fills unticked),
tick / untick / promote from runners-up or the whole scored long tail, ⭐ / 🏆,
per-row notes — **nothing is written until ✅ Apply**, which saves every row's
decision, updates sender tiers from the whole history, stores the comment and
advances `state.json → reviewed_until` (live runs only). 🧠 **Distil lessons**
asks the hub for ≤ 3 generalisable notes you accept one by one; new senders get
a manual tier (`overrides.json`, `source: manual`) from the same tab; the
markdown report renders in an expander (one source, no second copy).

| Command | What it does |
|---|---|
| `python -m tools.newsletter.triage.db ensure-schema` / `stats` | Probe the tables / row counts. |
| `python -m tools.newsletter.triage.db import-history` | Load `triage_editions` + `triage_picks` from `results/newsletter/triage/history/`. |
| `python -m tools.newsletter.triage.run --backtest N224,N225,N226,N227 --force` | Store the four backtests with the real picks as decisions (the first knowledge base). |
| `python -m tools.newsletter.triage.lessons --run <id>` / `--accept 1,2` / `--list` | Distil / accept / list lessons from the CLI. |
| `python -m tools.newsletter.triage.handoff --run <id>` | Hand-off preview: the ticked URLs + the `until <newest e-mail> > included` watermark line — no writes. |
| `python -m tools.newsletter.triage.handoff --run <id> --open` | `ensure_chrome()` then one tab per ticked URL in the `:9222` Chrome (already-open tabs skipped) → run ② Archive as usual. |
| `python -m tools.newsletter.triage.handoff --run <id> --mark-reviewed` | With `source` on `notion`, exactly one watermark comment on the `newsletters processing` task page (`notion_task_page_id`); always `state.json → reviewed_until`. |

The tab's **🌐 Open ticked in Chrome** / **📝 Mark reviewed** /
**👀 Preview hand-off** buttons run the same commands in the `triage` log
panel (enabled once a review is applied; mark-reviewed only for live runs).

### Gmail one-time setup

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt   # google-api-python-client, google-auth-*
```

The fleet has one Google OAuth client, a machine-local file outside every repo
(`~/.config/fleet/google/oauth_client.json`), and this app holds its own token
with the `gmail.readonly` scope only. The owner runs the browser consent once,
from the repo folder:

```powershell
.venv\Scripts\python.exe -m src.google_oauth --token auth\google\gmail_token.json --scope gmail.readonly
```

The token path is `newsletter_triage.gmail_shared_token_path`. Never copy a token
from another app. The control panel's **⚙️ settings** section shows the
connection as `Connected`, `Missing`, `Expired` or `Unknown`.

**While that token is absent**, the triage reads with the earlier token at
`gmail_token_path` (`auth/gmail/token.json`), logs a warning each run, and
Settings shows `Missing` plus the earlier token's own state. Only an absent token
is stood in for: a shared-client token that is there and refused fails the run.

Gotchas: an OAuth app left in *Testing* issues refresh tokens that expire after
7 days, so the consent screen must be *In production*. Refresh tokens also die on
grant revocation, a Google password change, or 6 months unused; recovery is the
consent command again. Shared client, scopes and states:
project-scaffolding's `docs/google-oauth.md`.

## Substack draft edition

The last step of the weekly run used to be manual: open
`results/newsletter/N{NNN}.html`, copy it, paste into the Substack editor.
`substack-draft` does that over Substack's native HTTP API instead — no browser,
no DOM selectors.

```powershell
& .\.venv\Scripts\python.exe -m tools.newsletter.newsletter_pipeline substack-draft --newsletter 057 --must-read 1
```

It reads exactly what `build` reads (the Notion articles + newsletter DBs) and
reuses the same grouping/sorting, so the draft and the HTML can't drift. Each
topic becomes an `<h2>`-equivalent heading followed by a bullet list of linked
article titles. With `--must-read N`, the composed must-read line becomes the
**draft title** (override with `--title`) and the body opens with a "one must
read" block for that article (title, link, AI-generated summary). The body
also trails with a "One book" section — title, author, link — when a book is
linked to the newsletter via the Notion "books" database's `newsletter`
relation (`tools/newsletter/books.py`); omitted when no book is linked. The books
database id is the `books_db_id` key in the `newsletter_archive` config block
(see [One-time setup](#one-time-setup)). With
`source` on `table`, a newsletter the table does not have stops the draft with an
error.

- **It never publishes.** The draft is private and emails no one — publishing
  stays a deliberate action in the Substack editor. There is no `--confirm`
  flag here by design (`tools/planning/substack/api_create.py` is the manual path that
  can publish).
- **Not part of `create` / `all`.** It writes to an external platform, so it
  stays an explicit, separately re-runnable step.
- `--delete-after` creates and immediately deletes the draft — the smoke test
  for "is my cookie still good and does the body build cleanly?".
- Needs the harvested API session (`tools/planning/substack/api_session.json`, ~89-day
  cookie). On expiry the step exits `2` with a single line telling you to re-run
  `python -m tools.planning.substack.extract_session`.

Article titles are inserted as **literal text**, never parsed as markdown —
titles scraped from arbitrary sites routinely contain `*`, `[` or backticks that
markdown parsing would mangle.
