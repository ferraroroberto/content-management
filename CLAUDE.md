# Project Instructions

Canonical instructions for AI coding agents working in this repository. Claude Code reads this file directly as project memory. Other agents (Cursor, Codex, etc.) reach it via the one-line `AGENTS.md` pointer.

## Streamlit conventions
*Apply only if this project uses Streamlit.*

- Call `st.set_page_config(layout="wide", page_title="...")` first, before any other Streamlit call. Guidance, not a guarantee: no lint, hook or test in this repo checks it.
- Use `width="stretch"` (and `width="content"` where appropriate) in new and modified code. **Never** introduce new `use_container_width=True` — it is deprecated. When you touch existing code that uses `use_container_width`, migrate it.
- All mutable state in `st.session_state`. No module-level globals.
- `@st.cache_data` for DataFrames/files; `@st.cache_resource` for DB clients/models.
- Every widget needs a stable, explicit `key=`.
- UI code only in the UI modules (`tools/app/`, `tools/engagement/ui.py`, `tools/engagement/review_app.py`; `tools/app/run_app.py` imports `streamlit.web.cli` only to launch). Data logic stays in the non-UI packages. Keep `streamlit` imports out of non-UI code. Guidance, not a guarantee: no lint rule enforces the boundary.
- User feedback via `st.error()` / `st.warning()` / `st.success()`, not `st.write()`.
- **App layout:** main file (e.g. `app.py`) handles only page config, shared state, sidebar, and tab/radio routing. Each tab/mode lives in its own file exposing a `main(...)` (or `render_*`) function. Default to `st.tabs()`; use a sidebar radio only when asked.

## This repository
Python automation suite spanning social media reporting and content planning,
the weekly newsletter (with Gmail-history triage), comment-engagement
defense, illustration copyright checks (check IP), podcast production, demo
video capture, and a recorder + self-healing scheduler layer — metrics and
pipeline state live in Postgres/Supabase, synced to Notion where relevant.
See `README.md` for setup, layout, and usage.

## This repository is public

Whatever reaches the remote is world-readable and indexed: issues, comments, PR descriptions, commit messages, tracked files and attached screenshots.

- Keep these out of all of them: a cloud project reference, a database hostname, a role name with an environment suffix, any part of a key or token (a prefix too), and any `.env`-style value.
- Name secrets and infrastructure by category ("the database credential", "the service-role key"), with no value.
- Scrub project references, and URLs that contain them, out of a screenshot before attaching or committing it.
- `.gitignore` keeps the machine-local `config.json` and each `.env` (the reporting process one included) untracked; their values stay out of tracked files under any name.
- The global public-repo rule on workplace context (Config & secrets) applies here too.

Guidance, not a guarantee: no check in this repo reads issue or PR text.

## Gate ratchets

`fleet_ratchets.run_ratchets` runs each vendored `scripts/<name>_ratchet.py` whose `.fleet.toml` table enables it; the rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`, and `docs/pipeline/verification-gates.md` lists the stages in run order. Reword or fix a hit rather than baselining it.

- `[static_ratchet]`: `docs/ratchets/code/static-ratchet.md`.
- `[comment_ratchet]`: `docs/ratchets/code/comment-ratchet.md`.
- `[docs_ratchet]`: `docs/ratchets/writing/docs-ratchet.md`.
- `[structure_ratchet]`: `docs/ratchets/code/structure-ratchet.md`. The baselined giants cannot grow, so new code goes in an existing tool package and a new test in its domain's subfolder of `tests/`; a new tool is a package under `tools/` (`docs/layout.md`).
- `[instruction_ratchet]`: `docs/ratchets/writing/instruction-ratchet.md`.
- `[doc_refs_ratchet]`: `docs/ratchets/writing/doc-refs-ratchet.md`.
- `[dead_code_ratchet]`: `docs/ratchets/code/dead-code-ratchet.md`.
- `[conventions_ratchet]`: `docs/ratchets/code/conventions-ratchet.md`. A hub call uses `common/hub_client.py`; only the state rules carry baselined hits.
- `[runtime_write_ratchet]`: `docs/ratchets/safety/runtime-write-ratchet.md`. Runtime output goes under `data/` or the runtime root.
- `[usage_track_ratchet]`: `docs/ratchets/web/usage-track-ratchet.md`.
- `[request_budget_ratchet]`: `docs/ratchets/web/request-budget-ratchet.md`.
- `[port_host_ratchet]`: `docs/ratchets/machine/port-host-ratchet.md`.
- `[clean_tree_ratchet]`: `docs/ratchets/machine/clean-tree-ratchet.md`. Its smoke renders only the control panel's first section.
- `[personal_data_ratchet]`: `docs/ratchets/safety/personal-data-ratchet.md`.
- `[glossary_ratchet]`: `docs/ratchets/writing/glossary-ratchet.md`.
- `[start_here_ratchet]`: `docs/ratchets/writing/start-here-ratchet.md`.
- `[security_ratchet]`: `docs/ratchets/safety/security-ratchet.md`. semgrep, pip-audit and gitleaks are isolated tools on `PATH`.
## Restart the control panel

After a merge that the running panel should serve, run this from the primary checkout:

```powershell
& .\.venv\Scripts\python.exe -m tools.app.restart_panel
```

- **May stop:** only this checkout's panel on :8501, meaning its `tools/app/run_app.py` processes and the `launch_app.bat` console around them. It starts the panel when none is running.
- **Success:** exit 0, after `GET http://127.0.0.1:8501/api/version` answers from a new process with `git_sha` equal to `HEAD`.
- **Exit 3, refused:** a run started from the panel is still active, or something else holds the port. Wait or report it; never stop a process by hand to get past it.
- **Exit 1 or 2:** the restart failed or is not confirmed. Report the output.
- A new kind of panel run is launched as a Python child of the panel, which is what the refusal looks for.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's own internal structure (the pipelines — reporting/planning/newsletter/engagement/check_ip/podcast/demo_video — the shared `common/` layer, the Streamlit control panel, and the external dependencies each talks to). Update it in the same PR as any material structural change (a pipeline split, a module moved, a new external dependency) — same anti-staleness contract as this repo's own `.fleet.toml` `description` field. It is not auto-generated and not covered by any test suite.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`fleet_ratchets.glossary_ratchet`) in the gate fails a new use of a word either lists under _Avoid_.

## UX surface

The static web pages beside the Streamlit app; the design lint judges them.

- design spec applies: yes
- paths:
  - tools/app/data_structure_view/**/*.{html,css,js}
  - tools/recorder/static/**/*.{html,css,js}
- key views:
  - data-structure frame
  - recorder page
