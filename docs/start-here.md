# Start here: install and run Social Media Automation Suite

This page takes the suite from a fresh clone to a running control panel, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. How the app works once it runs: [quick-reference.md](quick-reference.md). Run every command in PowerShell, from the repo folder once step 2 has cloned it.

## 1. Check the prerequisites

You need Windows 10 or 11, `git`, Python 3.11 or newer, and Google Chrome (the platform automation drives the real browser).

```powershell
git --version
py -3 --version
Test-Path "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
```

- **Check:** the first two print a version (Python 3.11 or newer) and the third prints `True`.
- **If it fails:** install the missing tool from its vendor's site, open a new terminal and run the check again. A Chrome installed for one user only lives under `$env:LOCALAPPDATA` and also works.

Some tools need more, only when you use them: Node.js 20 or newer ([demo videos](../tools/demo_video/README.md)), `ffmpeg` (podcast and demo videos) and a local LLM hub on `127.0.0.1:8000` (every step that calls a model).

## 2. Clone and set up

```powershell
git clone https://github.com/ferraroroberto/content-management.git
cd content-management
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- **Check:** `& .\.venv\Scripts\python.exe -m pip check` prints `No broken requirements found.`
- **If it fails:** read the first error from `pip`. One package (the spaCy language model) downloads from GitHub, so the PC must reach `github.com`. Run the install again; it keeps what is already there.

## 3. Configure

Create the two local files from their samples. An existing file is left as it is.

```powershell
if (-not (Test-Path config\config.json)) { Copy-Item config\config_example.json config\config.json }
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

In `config/config.json`, replace the placeholder values for the tools you use: `supabase.url`, the Notion database ids, your handles, the `illustrations_folder` paths, and the `podcast` block for episodes. What each block holds: [config/README.md](../config/README.md).

- **Check:** `& .\.venv\Scripts\python.exe -c "from common.loader import load_full_config; load_full_config(); print('ok')"` prints `ok`. A warning naming unset variables is expected until step 4.
- **If it fails:** the traceback names the line of `config/config.json` that is not valid JSON. Fix it and run the check again.

## 4. Secrets (human)

Open `.env` in an editor and type the values for the tools you use. Never print or commit them. A comment above each name in `.env` says what it is and where to get it.

| Key | Unlocks |
|---|---|
| `NOTION_API_TOKEN` | every Notion step |
| `FLEET_DATABASE_URL`, `FLEET_DATABASE_TOKEN` | the podcast style examples, and the newsletter when `newsletter_archive.source` is `table`, and the calendar when `notion.store` is `both` or `table`; they also need the service's client: `& .\.venv\Scripts\python.exe -m pip install <checkout of the service>` |
| `SUPABASE_KEY` | metrics, engagement and triage records |
| `RAPIDAPI_KEY` | the daily numbers read through RapidAPI |
| `SERPAPI_KEY`, `IMGUR_CLIENT_ID`, `IMGUR_ACCESS_TOKEN` | the illustration copyright check |
| `CLOUDFLARE_TURN_KEY_ID`, `CLOUDFLARE_TURN_API_TOKEN` | the recorder's call relay, for guests on strict networks |
| `RECORDER_TURN_USERNAME`, `RECORDER_TURN_CREDENTIAL` | the same relay on another provider's fixed credential |
| the `db_*_cloud` names (or `db_*_local` for a server on this PC) | the daily upload to PostgreSQL |

- **Check:** run the step 3 check again. Its `names unset variable(s)` warning no longer lists the keys you filled in, and no value is printed. The `db_*` names are not part of that warning: the daily upload reports them when it connects.
- **If it fails:** a key still listed is empty or misspelled in `.env`, which sits in the repo root next to `README.md`.

## 5. Create the database tables (human)

Only for the Engagement and Triage sections. In the Supabase dashboard's SQL editor, run [tools/engagement/db/schema.sql](../tools/engagement/db/schema.sql) and [tools/newsletter/triage/schema.sql](../tools/newsletter/triage/schema.sql). Both are safe to run again.

- **Check:** `& .\.venv\Scripts\python.exe -m tools.newsletter.triage.db ensure-schema` prints `✅ triage_* tables present`. The engagement scrape verifies its own tables when it starts.
- **If it fails:** the message names the SQL file to run. A connection error instead means `supabase.url` or `SUPABASE_KEY` is wrong.

## 6. Start the control panel

```powershell
.\launch_app.bat
```

The console stays open while the panel runs, and the browser opens `http://localhost:8501`. The first Streamlit run on a PC asks for an email in the console: press Enter to leave it empty.

- **Check:** the page shows the row of sections starting with Reporting, and in a second terminal `Invoke-RestMethod http://127.0.0.1:8501/api/version` returns a `git_sha` equal to `git rev-parse --short HEAD`.
- **If it fails:** read the console. `Virtual environment not found` means step 2 did not finish. A `Local URL` with another port means 8501 was taken: use the printed address, or close what holds 8501 and start again. An error inside one section usually means that service's secret from step 4 is missing.

## 7. Sign in to the platforms (human)

Only for the platforms you publish to or read. Each command opens a dedicated Chrome profile, separate from your everyday browser. Sign in inside that window, then press Enter in the console.

```powershell
& .\.venv\Scripts\python.exe -m tools.planning.linkedin.bootstrap_session
& .\.venv\Scripts\python.exe -m tools.planning.instagram.bootstrap_session
& .\.venv\Scripts\python.exe -m tools.planning.twitter.bootstrap_session
& .\.venv\Scripts\python.exe -m tools.planning.threads.bootstrap_session
& .\.venv\Scripts\python.exe -m tools.planning.substack.bootstrap_session
```

The video scheduler reuses these sessions. Newsletter triage also needs a one-time [Gmail consent](../tools/newsletter/README.md#gmail-one-time-setup).

- **Check:** each run ends with `✅ Chrome profile saved` and the profile folder.
- **If it fails:** close any Chrome window still using that profile and run the command again.

## Next

- How the app works behind the screens: [quick-reference.md](quick-reference.md).
- The launchers and pipeline commands: [README](../README.md#the-launchers).

## For an agent

Work the steps in order and run each success check before the next step. Stop and ask the owner at every step marked **human**: step 4 (secrets), step 5 (database tables) and step 7 (platform sign-ins and the Gmail consent). Never invent a secret, never write a value into `.env` the owner has not given, never overwrite an existing `config/config.json` or `.env`, and never delete a file or a browser profile to get past a failed step. The pipelines publish to real accounts: do not run one to test the install.
