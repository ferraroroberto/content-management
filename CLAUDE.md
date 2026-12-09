# Project Instructions

Canonical instructions for AI coding agents working in this repository. Claude Code reads this file directly as project memory. Other agents (Cursor, Codex, etc.) reach it via the one-line `AGENTS.md` pointer.

## Streamlit conventions
*Apply only if this project uses Streamlit.*

- Call `st.set_page_config(layout="wide", page_title="...")` first, before any other Streamlit call. Guidance, not a guarantee: no lint, hook or test in this repo checks it.
- Use `width="stretch"` (and `width="content"` where appropriate) in new and modified code. **Never** introduce new `use_container_width=True` — it is deprecated. When you touch existing code that uses `use_container_width`, migrate it.
- All mutable state in `st.session_state`. No module-level globals.
- `@st.cache_data` for DataFrames/files; `@st.cache_resource` for DB clients/models.
- Every widget needs a stable, explicit `key=`.
- UI code only in the UI modules (`tools/app/`, `tools/engagement/ui.py`, `tools/engagement/review_app.py`; `run_app.py` imports `streamlit.web.cli` only to launch). Data logic stays in the non-UI packages. Keep `streamlit` imports out of non-UI code. Guidance, not a guarantee: no lint rule enforces the boundary.
- User feedback via `st.error()` / `st.warning()` / `st.success()`, not `st.write()`.
- **App layout:** main file (e.g. `app.py`) handles only page config, shared state, sidebar, and tab/radio routing. Each tab/mode lives in its own file exposing a `main(...)` (or `render_*`) function. Default to `st.tabs()`; use a sidebar radio only when asked.

## This repository
Python automation suite spanning social media reporting and content planning,
the weekly newsletter (with Gmail-history triage), comment-engagement
defense, illustration copyright checks (check IP), podcast production, demo
video capture, and a recorder + self-healing scheduler layer — metrics and
pipeline state live in Postgres/Supabase, synced to Notion where relevant.
See `README.md` for setup, layout, and usage.

Ratchets gate the pre-ship run. [`docs/verification-gates.md`](docs/verification-gates.md) is the one list of them, in run order, with what each checks. Each is `scripts/<name>_ratchet_gate.py` running the vendored `scripts/<name>_ratchet.py` (byte-for-byte from project-scaffolding; re-vendor with `/propagate-vendored <name>_ratchet`, never edit), with a baseline `.<name>-ratchet-baseline.json` (hyphenated name) and a `[<name>_ratchet]` table in `.fleet.toml`. The notes below cover the ones that need guidance beyond that doc. Burn a baseline down with `--update-baseline`; only `--allow-additions` adds. Exit 3 (could not measure, read or parse) is NOT CONFIRMED and fails.

- **Structure:** size caps (1,000-line file, 100-line function, 40-module directory) and the root-folder check against `shape` plus `extra_roots` in `.fleet.toml`. The baselined giants are recorded at their real size, never excluded: they cannot grow, so new code goes in an existing tool package, and a new test in its domain's subfolder of `tests/` (see `docs/layout.md`). A new tool is a package under `tools/` with a line in `docs/layout.md`.
- **Instruction:** lints the instruction files (`CLAUDE.md`, `AGENTS.md`, the skills); reword a hit away rather than baselining it. Rules and caps: `docs/verification-gates.md`.
- **Doc references:** a dangling repo path, `python -m` module or relative link in `README.md`, `CLAUDE.md` or `docs/` fails. Fix the reference or drop it rather than baselining it; a path named on purpose goes in `allow_refs`.
- **Dead code:** a new function, class or method nobody references fails; delete it or call it rather than baselining it. A real entry point the rules miss goes in `entry_decorators` or `allow`.
- **Conventions:** re-vendor with `/propagate-vendored conventions_ratchet` (it carries `conventions_readers` and `conventions_state`). Fails when a file's hits for `no-window`, `logging-not-print`, `no-drive-path`, `subprocess-timeout` (a blocking `subprocess.run`/`call`/`check_*` with no `timeout=`), `state-literal`, `path-sep` (regex-parsed text joined onto a path without normalising its backslashes), `hub-client-id` (a hub call or client with no `X-Client-Id`; use `common/hub_client.py`), `state-set-repeat` or `state-write` (implicit-state-machine suspects) rise above the baseline, or when `.gitignore` leaves `.launcher-tmp/` unignored (`launcher-tmp-ignored`). Only the state rules carry baselined hits. Follow the convention, or keep a reasoned `# <rule>-exempt: <reason>` marker on the call. A new `print` in library code goes through `logging`.
- **Request budget:** re-vendor with `/propagate-vendored request_budget_ratchet,request_timing,poll`. Fails when a file's hits for a rule rise above the baseline: `fixed-rate-poll` and `poll-floor` (browser), `unwatched-loop`, `scan-per-request`, `default-pool`, `timing-middleware`. The baseline is debt to burn down, never raised. A new browser poll uses the vendored `poll` helper; a background loop that must run unviewed is declared in `[[request_budget.loops]]` with its reason.
- **Runtime write:** re-vendor with `/propagate-vendored runtime_write_ratchet,runtime_write_resolve` (the script has a sibling `scripts/runtime_write_resolve.py`). Fails when a file's count of write targets resolving under a code folder rises above the baseline; its `--snapshot`/`--probe` pair brackets the test runs and fails on any file they leave under a code folder. Runtime output goes under `data/` or the runtime root. Exit 3 also covers a new target it cannot resolve.

## Restart the control panel

After a merge that the running panel should serve, run this from the primary checkout:

```powershell
& .\.venv\Scripts\python.exe -m tools.app.restart_panel
```

- **May stop:** only this checkout's panel on :8501, meaning its `run_app.py` processes and the `launch_app.bat` console around them. It starts the panel when none is running.
- **Success:** exit 0, after `GET http://127.0.0.1:8501/api/version` answers from a new process with `git_sha` equal to `HEAD`.
- **Exit 3, refused:** a run started from the panel is still active, or something else holds the port. Wait or report it; never stop a process by hand to get past it.
- **Exit 1 or 2:** the restart failed or is not confirmed. Report the output.
- A new kind of panel run is launched as a Python child of the panel, which is what the refusal looks for.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's own internal structure (the pipelines — reporting/planning/newsletter/engagement/check_ip/podcast/demo_video — the shared `config/` layer, the Streamlit control panel, and the external dependencies each talks to). Update it in the same PR as any material structural change (a pipeline split, a module moved, a new external dependency) — same anti-staleness contract as this repo's own `.fleet.toml` `description` field. It is not auto-generated and not covered by any test suite.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`scripts/glossary_ratchet.py`) in the gate fails a new use of a word either lists under _Avoid_.
