# Quick reference: how Social Media Automation Suite works

One owner's content operation on one Windows PC: a Streamlit control panel over a set of one-shot pipelines (daily numbers, weekly planning, newsletter, engagement, illustration copyright check, podcast, demo videos), plus a recorder for interviews. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| Control panel | `launch_app.bat` | serves the UI and `GET /api/version` |
| Pipeline run | a button in the panel, a `launch_*.bat` or a `*_pipeline.py` | does one job and exits; a run started from the panel is its child process |
| Recorder | `python -m tools.recorder.recorder_server "<episode folder>"` | holds the two-side call and takes the uploads until stopped |
| Newsletter Chrome | the newsletter `bootstrap` step | holds the article tabs the `archive` step reads |
| Platform Chrome | a planning, reporting or engagement run | drives one platform with its own profile |

Nothing here runs on a timer by itself: a daily or weekly schedule is set up outside the repo, for example by calling `launch_reporting.bat auto`.

## Ports

| Port | Serves | Notes |
|---|---|---|
| 8501 | control panel | Streamlit's default. Loopback only (`server.address` in `.streamlit/config.toml`): it has no sign-in, so no other machine reaches it |
| 8470 | recorder | `podcast.recorder.port`, loopback by default |
| 9222 | newsletter Chrome's debug port | `newsletter_archive.chrome_debug_port` |
| 8000 | local LLM hub, a separate project | the `llm_hub_base_url` keys in the config |

## Where state lives

| State | Location | Kept across an update |
|---|---|---|
| Settings | `config/config.json` | yes, never committed |
| Secrets | `.env` | yes, never committed |
| Metrics, engagement and triage records | Supabase / PostgreSQL | yes |
| Editorial calendar and newsletter rows | Notion | yes |
| Copyright check matches | `results/check_ip/` (`check_ip.store_folder`) | yes |
| Run outputs, the trained comment model, triage lessons | `results/` | yes |
| Recorder usage log | `recorder/usage.sqlite3` under the runtime data root (`src/runtime_data.py`) | yes |
| Logs | `logs/` | yes |
| Platform sign-ins | each `user_data_dir` in the config; `tools/newsletter/chrome_user_data/` | yes, never committed |
| Gmail token | `auth/` | yes, never committed |
| Episodes and demo videos | the folders you point those tools at | yes, outside the repo |

## Restart matrix

| You changed | Restart |
|---|---|
| Python under `tools/`, `common/` or `src/` | the panel: `& .\.venv\Scripts\python.exe -m tools.app.restart_panel` |
| `config/config.json` or `.env` | the panel, same command; a new pipeline run reads them fresh |
| `requirements.txt` | install it again, then the panel |
| anything the recorder serves, including its static files | the recorder: stop it and start it again; the links stay valid |
| docs | nothing |

The restart command refuses while a run started from the panel is active ([exit codes](../CLAUDE.md#restart-the-control-panel)). The build the panel serves is on `GET http://127.0.0.1:8501/api/version`: compare its `git_sha` with `git rev-parse --short HEAD` before calling a change live.

## Go deeper

- [layout.md](layout.md): what each folder holds and where code goes.
- [architecture.mmd](architecture.mmd): how the pipelines and outside services connect.
- [README](../README.md#per-folder-readmes): one README per tool, with its commands and gotchas.
- [data-schema.md](pipeline/data-schema.md) and [data-source-selection.md](pipeline/data-source-selection.md): the tables and where each number is read from.
- [self-healing-scheduler.md](pipeline/self-healing-scheduler.md): what happens when a platform changes its page.
- [README, Verification](../README.md#-verification): the Gate to pass before shipping.
