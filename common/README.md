# Shared code

Code used by two or more tools. The config files these modules read stay in [`config/`](../config/README.md). `atomic_write.py`, `hub_client.py` and `runtime_files.py` are described in [`docs/layout.md`](../docs/layout.md); `doc_capture/` is the control-panel screenshot engine.

## `logger_config.py`
Python module for setting up logging configuration: `setup_logger('my_module', level=logging.INFO)`.

**Features:**
- Configurable logging levels
- Console and file output options
- Automatic log directory creation
- UTF-8 encoding support for file logs

## `console.py`
Single-source helper for forcing UTF-8 stdio on Windows (`cp1252`) consoles so emoji in log output and print statements do not crash the pipeline. Exposes one function:

```python
from common.console import force_utf8_stdio
force_utf8_stdio()   # called once at each entry-point module's top level
```

All entry points (`*_pipeline.py`, `tools/app/*.py`, `tools/newsletter/*.py`, etc.) call this instead of the inline `for _stream in (sys.stdout, sys.stderr): _stream.reconfigure(...)` loop that was previously hand-copied across ~13 modules.

## `local_tables.py`
`ask(read)` opens the local data service through its client module and gives the connection to `read`. A missing client, a missing setting, a refusal and a silent service are all `TableNotAvailable`, with the reason.

## `local_pages.py`
The rows of that service in the page shape Notion gives (`LocalPages`, `page_property`, `body_blocks`), and a Notion payload read back to plain values (`plain_values`). The newsletter and the calendar store build on it.

## `loader.py`
Single-source loader for `config/config.json`. Every module that needs the config reads it through here instead of re-implementing its own open/parse helper. A string value that is wholly `${VAR}` is filled from the environment, else from the repo-root `.env`; an unset variable becomes empty and is named in a warning. `read_config(path)` does the same for an explicit `--config` file. The two everyday functions:

```python
from common.loader import load_full_config, load_block

cfg = load_full_config()        # full config.json, cached for the process
notion = load_block("notion")   # one top-level block, raises if missing
```

Both raise on a missing or corrupt `config.json` (config is mandatory — a clear exception beats a silent skip), matching the contracts already used by `tools/reporting/scrape_client/base.py` and `tools/planning/_session_base.py`. This replaced seven hand-copied `load_config()` variants scattered across `tools/reporting/`, `tools/engagement/`, and `tools/newsletter/`.

## `chrome_launch.py`
Shared real-Chrome launch options for every Playwright-driven platform (LinkedIn, Instagram, Twitter, Threads, Substack). Builds the kwargs that make an automated Chrome session indistinguishable from a human-driven one — real Chrome (not bundled Chromium) via `channel="chrome"`, no "Chrome is being controlled by automated test software" infobar, no detectable `navigator.webdriver`, a pinned 1280×900 viewport, and a forced `en-US` locale so English selectors don't break on a localized OS/account.

```python
from common.chrome_launch import stealth_launch_kwargs, STEALTH_INIT_SCRIPT

context = pw.chromium.launch_persistent_context(
    **stealth_launch_kwargs(str(user_data_dir), headless=False)
)
context.add_init_script(STEALTH_INIT_SCRIPT)
```

**"NEVER re-inline these arguments in a new module — that's how stealth gets out of sync across platforms. Edit this file once; everyone inherits."**

## `chrome_profile_lock.py`
Serializes access to a shared persistent Chrome profile. A persistent Chrome profile allows only one live instance, and several unattended jobs in this suite target the same profile (e.g. the engagement scrape and the reporting follower-scrape both drive `tools/planning/linkedin/chrome_user_data`). The holder is almost always a legitimately-running sibling job, not a stale zombie, so this module waits for the profile to free with exponential backoff and re-attempts the launch — it never kills the holder — raising only if the profile is still locked after the full backoff schedule.

```python
from common.chrome_profile_lock import launch_persistent_context_with_lock_wait

context = launch_persistent_context_with_lock_wait(
    playwright, user_data_dir, headless=False, logger=logger,
)
```

**"Single source of truth: every session module imports `launch_persistent_context_with_lock_wait` from here — never re-inline a launch-with-retry in a new module."**

## `supabase_client.py`
Single-source supabase-py client builder with the `service_role_key` → `key` → `anon_key` fallback. `build_supabase_client(cfg, probe_table=..., probe_column=...)` probes each key with a one-row select and returns the first that works; falling back to `anon_key` logs a warning. Used by `tools/engagement/db/client.py` and `tools/newsletter/triage/db.py` — an optional `key_ok_despite_error` predicate lets the triage store treat "table not found" as a working key. Never re-inline the key loop in a new package.
