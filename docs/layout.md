# Layout

This is a multi-tool `pipeline-cli` repo: each tool is one package under `tools/`. The structure ratchet (`fleet_ratchets.structure_ratchet`, config in `.fleet.toml`) checks that the tracked root folders match `shape`, and that no file passes 1,000 lines, no function 100 lines and no directory 40 modules above `.structure-ratchet-baseline.json`. A new tool is a new package under `tools/`, with a line here; new code inside a tool goes in its existing package, in a subpackage once a directory nears 40 modules.

## Root folders

The preset folders:

- `tests/` — the unittest + pytest-style suite, one subfolder per domain (`ratchets/` the gate-wiring tests, `notion/`, `ip_checks/`, `triage/`, `podcasting/`, `linkedin/`, `instagram/`, `twitter/` the X profile scrape against saved markup, `videos/`, `substack_posting/`, `demo_videos/`, `recording/`, `control_panel/` the panel restart and the Data structure section in a browser, `scheduling/` the planning run record, `posts_coverage/` the reporting posts-coverage check); cross-cutting tests stay at the root. A new test goes in its domain's subfolder. A subfolder is never named after a top-level package or an installed one (`planning`, `podcast`, `substack`): pytest puts `tests/` on `sys.path`, so a folder of that name would shadow the real package.
- `scripts/` — `classify_e2e.py`, the vendored e2e routing classifier (never edited; its rules are `.fleet.toml [e2e]`). The ratchets are the `fleet_ratchets` package, not files here.
- `config/` — config files only: `config.json`, `config_example.json`, `mapping.json`.
- `docs/` — durable topic reference; `docs/screenshots/` holds the capture manifest and generated per-tab images.
- `common/` — code shared by two or more tools: the config loader (`loader.py`), logging (`logger_config.py`), UTF-8 console (`console.py`), date parsing (`dates.py`), Chrome launch and profile lock (`chrome_launch.py`, `chrome_profile_lock.py`), the Supabase client builder (`supabase_client.py`) and the no-window flag (`no_window.py`), described in `common/README.md`; `common/doc_capture/` is the control-panel screenshot engine. `common/atomic_write.py` is the one atomic file writer (`atomic_write_text`, `atomic_write_bytes`, and `atomic_output_path` for a file another program such as ffmpeg writes): a unique temp file beside the target, swapped in with `os.replace`, removed on failure; a raw `os.replace` elsewhere is a conventions-ratchet hit.
- `common/hub_client.py` — every call to a local LLM hub sends `hub_headers(<feature>)` (`X-Client-Id: content-management/<feature>`, one feature per caller), and a model call asks `require_served` first: a model the hub's `GET /v1/models` does not list is skipped with one log line naming the feature, and a list that cannot be read is logged as not confirmed and the call goes ahead. The list is fetched through `src/safe_outbound.py` with loopback allowed only, so a hub URL that names the LAN or a public host is refused. `/v1/systemone` models are not on that list, so the Jev route is not checked.
- `common/local_tables.py` — the one way to the local data service: `ask(read)` opens it through its client module, and a missing client or setting, a refusal and a silent service are all `TableNotAvailable` with the reason. `common/local_pages.py` gives its rows the page shape Notion has, and reads a Notion payload back to plain values, for the newsletter and the calendar.
- `tools/newsletter/outbound.py` — the one door for fetching a URL that came from an email or a Notion row (the triage link resolver and page fetch, the URL normaliser's validity check): it calls `src/safe_outbound.py`, so a link or a redirect hop that names a private, loopback or metadata address is refused, and a new fetch of such a URL goes through it.
- `common/runtime_files.py` — writes at a path the caller supplies (`ensure_folder`, `write_text_at`, `open_for_write`, `copy_file_to`): the pipelines write into operator-named episode/demo folders and `--out` paths the runtime-write ratchet cannot resolve statically, so the reason for the exemption is stated once there instead of on every call site; each entry point refuses a path that resolves under a ratchet code folder.
- `src/` — the shared fleet helpers and one repo-owned helper. `src/__init__.py` puts the pinned `fleet-helpers` package on `src`, so `from src.build_info import ...` works with no file here. The ones this repo uses: `google_oauth/` (the shared-client Google consent, Gmail and Calendar package), `google_connection_routes.py` (the connection payload the ⚙️ settings section renders) and `fleet_root.py` (where the shared client's config folder is found), `fleet_paths.py` (where the config repo, its Python and the fleet root live on this machine); and `usage_log.py`, `usage_log_starlette.py`, `runtime_data.py`, `pooled_http.py` and `request_timing.py` (the request-timing middleware the recorder adds); `build_info.py` and `restart_check.py` (the control panel's build identity and its restart verification); `safe_outbound.py` (the security ratchet's SSRF-safe fetch, imported by `common/hub_client.py` and `tools/newsletter/outbound.py`) and `webhook_replay.py` (the webhook replay guard, carried for the convention, not yet imported); and `schema_routes.py` (the read-only SQLite structure reader behind the panel's Data structure section). `src/static_versioning.py`, the cache-busting static-file serving the recorder imports, is repo-owned, not vendored.

- `tools/` — one package per tool, imported as `tools.<tool>`; each is listed below.

Tool packages:

- `tools/app/` — the Streamlit control panel: one `tab_*.py` per tool, routed from `app.py`; `server.py` serves that app plus `GET /api/version`, and `restart_panel.py` replaces a running panel. `data_structure.py` declares the app's SQLite databases and renders ⚙️ Settings > Data structure; `data_structure_view/` is the component frame it fills: `index.html`, `host.js` and `host.css` are this repo's, `_vendored/` is the fleet viewer and the styles it reads, tracked in `.fleet.toml [vendored]` and never edited. UI code lives here and in `tools/engagement/ui.py` and `tools/engagement/review_app.py`.
- `tools/planning/` — weekly publishing through each platform's native scheduler. One subpackage per platform: `linkedin/`, `instagram/`, `twitter/`, `threads/`, `substack/`, plus `videos/` for the weekly cross-platform video.
- `tools/reporting/` — daily numbers: APIs → Supabase → Notion. `scrape_client/` (HTTP/Playwright scrapers), `social_client/` (RapidAPI fetchers), `process/` (transform, upload, aggregate), `notion/` (editorial helpers and Notion sync).
- `tools/newsletter/` — the weekly newsletter (archive, normalize, build, Substack draft). `triage/` turns the Gmail label into an edition shortlist.
- `tools/demo_video/` — demo videos: storyboard → Remotion template (`remotion/`) → MP4 per cut; `examples/` holds a sample storyboard.
- `tools/engagement/` — anti-AI comment triage. `linkedin/` (comment scraper), `classify/` (layered classifier), `reputation/` (commenter feedback loop), `db/` (Supabase schema).
- `tools/podcast/` — one episode folder → its reviewed episode package (transcribe, clips, covers, copy, render).
- `tools/recorder/` — the self-hosted two-side recorder; `static/` is its page and chunk-upload script.
- `tools/check_ip/` — illustration copyright check: Google Lens → SQLite → review.

Hidden folders: `.streamlit/` (Streamlit config), `.claude/skills/` (the repo's skills; Codex and Pi reach them through per-skill discovery links that fleet-config generates and git ignores, so a new skill needs no second copy).

## Root files

The root holds the `launch_*.bat` files and no Python. Each pipeline's orchestrator lives in its tool package and runs from the repo root with `python -m`: `tools.reporting.reporting_pipeline`, `tools.planning.planning_pipeline`, `tools.newsletter.newsletter_pipeline`, `tools.podcast.podcast_pipeline`, `tools.demo_video.demo_video_pipeline`, `tools.recorder.recorder_server` and `tools.app.run_app`.

## Baselined offenders

The baseline records every file, function and directory over its limit at today's size, nothing excluded to shrink it; they cannot grow, and `--update-baseline` lowers an entry once one is split. Splitting them is separate work.
